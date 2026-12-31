import random
import time
from datetime import datetime
from pathlib import Path

import pytest
import rds_signal

from sdrscan.config import ConfigError, load_jobs, parse_duration, parse_jobs
from sdrscan.cron import Cron
from sdrscan import rds
from sdrscan.groups import GroupDecoder
from sdrscan.rds import Event, Meter, RdsParser, decode_bytes, detect_codec
from sdrscan.receiver import raw_groups
from sdrscan.songs import find_artist, find_song, song_key
from sdrscan.store import Store
from sdrscan.windows import SPAN_KHZ, choose_center, plan_windows
from sdrscan.spectrum import find_stations, parse_rtl_power

ROOT = Path(__file__).parents[2]


def job(steps, extra=""):
    return parse_jobs(f"jobs:\n  - name: a\n    {extra}\n    steps: {steps}")["a"]


def test_example_is_valid():
    jobs = load_jobs(ROOT / "sdr_scan_hass/rootfs/etc/sdr-scan/jobs.yaml")
    assert jobs["fm_survey"].cron and not jobs["watch_favorites"].enabled
    assert jobs["watch_favorites"].steps[0].stations == (101_200, 103_700)


@pytest.mark.parametrize("value, seconds", [("30s", 30), ("1h30m", 5400), (5, 5), ("1.5m", 90)])
def test_duration(value, seconds):
    assert parse_duration(value) == seconds


@pytest.mark.parametrize("value", ["", "abc", 0, "10", True, "-5s", float("nan")])
def test_bad_duration(value):
    with pytest.raises(ConfigError):
        parse_duration(value)


@pytest.mark.parametrize("steps, extra", [
    ("[{rds: {stations: found}}]", ""),
    ("[{scan: {from: 108, to: 87.5}}]", ""),
    ("[{scan: {from: 433.9}}]", ""),
    ("[{watch: {stations: [101.2]}}, scan]", ""),
    ("[{watch: {mode: random}}]", ""),
    ("[{scan: {speed: 1}}]", ""),
    ("[jump]", ""),
    ("[]", ""),
    ("[scan]", "schedule: '99 * * * *'"),
    ("[scan]", "save: maybe"),
    ("[scan]", "priority: high"),
])
def test_bad_jobs(steps, extra):
    with pytest.raises(ConfigError, match="джоба a"):
        job(steps, extra)


def test_empty_and_duplicate_jobs():
    assert parse_jobs("") == {} == parse_jobs("jobs:")
    with pytest.raises(ConfigError, match="повторяется"):
        parse_jobs("jobs: [{name: a, steps: [scan]}, {name: a, steps: [scan]}]")
    with pytest.raises(ConfigError):
        parse_jobs("jobs: [")


@pytest.mark.parametrize("expression, now, expected", [
    ("0 8 * * *", datetime(2026, 12, 28, 8, 0), datetime(2026, 12, 29, 8, 0)),
    ("*/15 * * * *", datetime(2026, 12, 28, 8, 1, 30), datetime(2026, 12, 28, 8, 15)),
    ("30 9 * * 1-5", datetime(2027, 1, 1, 10, 0), datetime(2027, 1, 4, 9, 30)),
    ("0 0 29 2 *", datetime(2026, 1, 1), datetime(2028, 2, 29)),
    ("0 0 * * 7", datetime(2026, 12, 28), datetime(2027, 1, 3)),
    ("0 0 30 2 *", datetime(2026, 1, 1), None),
    ("0 0 1 * 1", datetime(2026, 12, 29), datetime(2027, 1, 1)),
])
def test_cron(expression, now, expected):
    cron = Cron(expression)
    assert cron.next_after(now) == expected
    assert expected is None or cron.matches(expected)


@pytest.mark.parametrize("expression", ["* * * *", "60 * * * *", "a * * * *", "*/0 * * * *", "5-1 * * * *"])
def test_bad_cron(expression):
    with pytest.raises(ValueError):
        Cron(expression)


def test_rtl_power_and_stations():
    def level(khz):
        for station, db in ((87_500, 20), (100_000, 35), (100_300, 22), (108_000, 15)):
            if abs(khz - station) <= 80:
                return -40 + db
        return -5 if khz == 95_000 else -40 + (khz // 25 % 3) * 0.5  # узкая помеха на 95,0

    lines = []
    for low in range(87_300, 108_200, 1000):
        values = ", ".join(str(level(low + i * 25)) for i in range(41))
        lines.append(f"2026-12-28, 08:00:00, {low * 1000}, {(low + 1000) * 1000}, 25000.00, 80, {values}")
    spectrum = parse_rtl_power("\n".join([*lines, "мусор", "a, b, c, d, e, f, g", "d, t, 1, 2, 3, 4, nan"]))
    assert [f for f, _ in find_stations(spectrum, 87_500, 108_000)] == [87_500, 100_000, 100_300, 108_000]
    assert find_stations([], 87_500, 108_000) == []


def test_flat_spectrum_has_no_stations():
    assert find_stations([(f, -40.0) for f in range(87_000, 108_500, 25)], 87_500, 108_000) == []


def send(parser, name="", text="", times=1, codec="cp1251", ab=0, **extra):
    """Передаёт название и текст, как станция: times раз подряд."""
    events = []
    for _ in range(times):
        for raw in raw_groups("7201", name, text, codec):
            kind = raw[5]
            if (kind == "0" and name) or (kind == "2" and text):
                if ab and kind == "2":
                    raw = f"{raw[:5]}{int(raw[5:9], 16) | 0x10:04X}{raw[9:]}"
                events += parser.feed({"pi": "0x7201", "raw_data": raw, **extra})
    return events


def test_text_needs_confirmation():
    p = RdsParser()
    assert send(p, "ROCK FM", "Nova - First Light") == []
    assert p.partial() == ("ROCK FM", "Nova - First Light") and p.unconfirmed_text().confirmed is False
    assert [(e.kind, e.text, e.confirmed) for e in send(p, "ROCK FM", "Nova - First Light")] == [
        ("name", "ROCK FM", True), ("text", "Nova - First Light", True)]
    assert p.pi == "0x7201" and p.unconfirmed_text() is None
    assert send(p, "ROCK FM", "Nova - First Light", 3) == []


@pytest.mark.parametrize("ab", [0, 1])
def test_new_text_never_mixes_with_the_old_one(ab):
    p = RdsParser()
    send(p, text="Nova - First Light", times=2)
    assert [e.text for e in send(p, text="Delta - Long Road", times=3, ab=ab)] == ["Delta - Long Road"]


def test_program_and_traffic_need_three_repeats():
    p = RdsParser()
    p.feed({"prog_type": "News", "ta": False})
    assert p.feed({"prog_type": "Jazz music", "ta": True}) == []
    assert p.feed({"prog_type": "News", "ta": True}) == []
    assert p.feed({"prog_type": "News", "ta": False}) == []
    assert [e.text for e in p.feed({"prog_type": "News", "ta": False})] == ["News"]
    for _ in range(2):
        assert p.feed({"ta": True}) == []
    assert [e.kind for e in p.feed({"ta": True})] == ["traffic"]


def test_noise_never_gives_wrong_data():
    rnd, p, events = random.Random(7), RdsParser(), []
    for _ in range(400):
        for raw in raw_groups("7201", "MIX FM", "102.3 - mixfmradio.com"):
            blocks = raw.split()
            for i in range(1, 4):
                if rnd.random() < 0.12:
                    blocks[i] = rnd.choice(["----", f"{rnd.randrange(65536):04X}"])
            events += p.feed({"pi": "0x7201", "raw_data": " ".join(blocks)})
    assert {(e.kind, e.text) for e in events} == {("name", "MIX FM"), ("text", "102.3 - mixfmradio.com")}


def test_text_without_terminator():
    p, events = RdsParser(), []
    for _ in range(6):
        for i, part in enumerate(("4142 4344", "4546 4748")):
            events += p.feed({"raw_data": f"7201 214{i} {part}"})
    assert [e.text for e in events] == ["ABCDEFGH"]


def test_tags_are_taken_from_the_confirmed_text():
    p = RdsParser()
    tags = [{"content-type": "item.artist", "start": 0, "length": 4},
            {"content-type": "item.title", "start": 7, "length": 11}]
    group = {"text_again": True, "radiotext_plus": {"item_running": True, "tags": tags}}
    assert p.feed(group) == []
    send(p, text="Nova - First Light", times=2)
    track = p.feed(group)[-1]
    assert (track.kind, track.artist, track.title) == ("track", "Nova", "First Light")
    group["radiotext_plus"]["item_running"] = False
    assert all(e.kind != "track" for e in p.feed(group))
    group["radiotext_plus"]["item_running"] = True
    assert any(e.kind == "track" for e in p.feed(group))
    send(p, text="Something else now")  # следующий текст ещё не подтверждён
    assert all(e.kind != "track" for e in p.feed(group))


def show(parser, frames, passes=1, loss=0.0, rnd=None):
    """Показывает кадры на месте названия и возвращает события названия и бегущей строки."""
    events = []
    for frame in frames:
        for _ in range(passes):
            for raw in raw_groups("2074", frame, "")[:4]:
                if not loss or rnd.random() >= loss:
                    events += parser.feed({"pi": "0x2074", "raw_data": raw})
    return [(e.kind if e.confirmed else "unsure", e.text) for e in events if e.kind in ("name", "ticker")]


def scroll(text, step=1):
    return [text[i:i + 8] for i in range(0, len(text) - 7, step)]


def test_changing_name_is_never_mixed():
    names, texts = ["ACTIVE", "107,4", "102,5"], 0
    for seed in range(20):
        parser = RdsParser()
        events = show(parser, names * 30, 5, 0.1 if seed % 2 else 0.25, random.Random(seed))
        assert {text for kind, text in events if kind == "name"} <= set(names)
        tickers = [text for kind, text in events if kind == "ticker"]
        assert set(tickers) <= {"ACTIVE 107,4 102,5"} and len(tickers) <= 1
        texts += len(tickers) if seed % 2 else 0
        assert parser.ps == "ACTIVE" and parser.partial()[0] == ""
    assert texts == 10  # при умеренных потерях строка собирается всегда


def test_long_ticker_by_words():
    parser, words = RdsParser(), ["MIX FM", "Flower", "In A", "Hurrican", "e", "MIX FM", "Justice"]
    events = show(parser, words * 3, 3)
    assert [t for k, t in events if k == "ticker"] == ["MIX FM Flower In A Hurricane MIX FM Justice"]
    assert parser.ps == "MIX FM"


@pytest.mark.parametrize("step", [1, 2, 3])
@pytest.mark.parametrize("passes", [1, 2])
def test_ticker_by_letters(step, passes):
    parser, text = RdsParser(), "KISS FM 88.5 - Artist - Long Song Name"
    frames = scroll((text + "      ") * 6, step)
    events = show(parser, frames, passes)
    assert [t for k, t in events if k == "ticker"] == [text]
    assert not parser.ps and sum(k == "name" for k, _ in events) <= 1


def test_ticker_changes_and_station_name_is_kept():
    parser = RdsParser()
    show(parser, ["SUPER FM"], 8)
    first, second = "SUPER FM now First Artist - One", "SUPER FM now Another - Second Song"
    events = []
    for text in (first, second):
        for _ in range(2):  # строка показана целиком и сменяется названием
            events += show(parser, scroll(text + "        "))
            events += show(parser, ["SUPER FM"], 8)
    assert [t for k, t in events if k == "ticker"] == [first, second]
    assert parser.ps == "SUPER FM"


def test_ticker_survives_errors():
    """Потери и искажённые символы не должны давать неверный текст."""
    text, found = "KISS FM 88.5 - Artist - Long Song Name", 0
    for seed in range(30):
        rnd, parser = random.Random(seed), RdsParser()
        frames = scroll((text + "    ") * 12)
        for index in rnd.sample(range(len(frames)), 12):
            at = rnd.randrange(8)
            frames[index] = frames[index][:at] + rnd.choice("#%@") + frames[index][at + 1:]
        texts = [t for k, t in show(parser, frames, 1, 0.03, rnd) if k == "ticker"]
        assert all("#" not in t and "%" not in t and "@" not in t for t in texts)
        found += text in texts
    assert found >= 20


def test_station_name_among_words():
    """Как на 96.4: слова показаны поровну, а приём прерывался на подбор усиления."""
    parser = RdsParser()
    show(parser, ["96.40MHz", "VIBER", "ZENITHFM"], 6)
    parser.restart()
    show(parser, ["ZENITHFM", "oles oi", "poleis"], 6)
    parser.restart()
    show(parser, ["oles oi", "epiti-", "-xies"], 6)
    assert parser.ps == "ZENITHFM"


def test_words_start_as_in_the_radio_text():
    parser = RdsParser()
    for raw in raw_groups("2074", "", "MONTE CARLO")[4:] * 2:
        parser.feed({"pi": "0x2074", "raw_data": raw})
    events = show(parser, ["CARLO", "MONTE"] * 4, 4)
    assert [t for k, t in events if k == "ticker"] == ["MONTE CARLO"] and parser.ps == "MONTE"


def test_names_are_remembered_between_runs():
    store = Store(":memory:")
    for words in (["ZENITHFM", "oles oi"], ["ZENITHFM", "poleis"], ["-NDRA", "-NATSA"], ["SHMADI"]):
        parser = RdsParser(names=store.names(96_400))
        show(parser, words, 6)
        store.save_names(96_400, parser.names)
        assert parser.ps == "ZENITHFM"
    store.save_names(96_400, {b"A": 9000, b"B": 1000, b"C": 1})
    assert store.names(96_400) == {b"A": 1800, b"B": 200} and store.names(96_100) == {}


def test_two_words_do_not_replace_the_name():
    """Как на 96.1: ALPHA и radio по очереди."""
    parser = RdsParser()
    show(parser, ["ALPHA", "radio"], 6)
    assert parser.ps == "ALPHA"


@pytest.mark.parametrize("text, title, artist", [
    ("Mix FM | Bass Persuades  - Miley Cyrus", "Bass Persuades", "Miley Cyrus"),
    ("Mix FM | Song - Justice + SZA | 102.3", "Song", "Justice + SZA"),
    ("Mix FM | Miley Cyrus - Bass Persuades", "Bass Persuades", "Miley Cyrus"),
    ("Miley Cyrus - Bass Persuades", "Bass Persuades", "Miley Cyrus"),
    ("Bass Persuades - mixfmradio.com", "Bass Persuades", None),
    ("Now: Bass Persuades", "Bass Persuades", None),
    ("Another text", "Bass Persuades", None),
])
def test_artist_from_text(text, title, artist):
    assert find_artist(text, title) == artist


def test_track_with_title_only():
    parser, text = RdsParser(), "Mix FM | Bass Persuades  - Miley Cyrus"
    send(parser, "MIX FM", text, 3)
    group = {"radiotext_plus": {
        "item_running": True, "tags": [{"content-type": "item.title", "start": 9, "length": 14}]}}
    event = next(e for e in parser.feed(group) if e.kind == "track")
    assert (event.text, event.artist, event.title) == (
        "Miley Cyrus - Bass Persuades", "Miley Cyrus", "Bass Persuades")


@pytest.mark.parametrize("text, song", [
    ("On air:-SKWXOSE ME - NINO", "SKWXOSE ME - NINO"),
    ("Now playing: Hurts  - Wonderful Life", "Hurts - Wonderful Life"),
    ("Сейчас в эфире: Анна - Утро", "Анна - Утро"),
    ("Mix FM | Homewrecker - Sombr", "Homewrecker - Sombr"),
    ("Mix FM | Homewrecker - Sombr | 102.3", "Homewrecker - Sombr"),
    ("Other | Homewrecker - Sombr", None),
    ("The Island's No.1 Hit Music Station - mixfmradio.com", None),
    ("The Island's No.1 Hit Music Station | 102.3", None),
    ("Mix FM | The Island - mixfmradio.com", None),
    ("Mix FM | 102.3 - Limassol", None),
    ("ACTIVE 107,4 - 102,5 - 93,2 - 87,7", None),
    ("On air: Morning Show", None),
    ("ANT1 RADIO 102,7 & 103,7 www.soundis.com.cy", None),
])
def test_song_in_text(text, song):
    assert find_song(text, "MIX FM") == song


def test_song_waits_for_tags():
    text, plus = "Mix FM | Homewrecker - Sombr", {"item_running": True, "tags": [
        {"content-type": "item.title", "start": 9, "length": 11}]}
    songs = lambda events: [(e.text, e.artist) for e in events if e.kind == "track"]
    untagged = RdsParser()
    assert songs(send(untagged, "MIX FM", text, 3)) == []
    assert songs(send(untagged, "MIX FM", text, 8)) == [("Homewrecker - Sombr", None)]
    short = RdsParser()
    send(short, "MIX FM", text, 3)
    assert songs(short.finish()) == [("Homewrecker - Sombr", None)] and short.finish() == []
    tagged = RdsParser()
    events = send(tagged, "MIX FM", text, 3) + tagged.feed({"radiotext_plus": plus})
    events += send(tagged, "MIX FM", text, 20) + tagged.finish()
    assert songs(events) == [("Sombr - Homewrecker", "Sombr")]


def track(artist, title):
    return Event("track", f"{artist} - {title}" if artist else title, artist, title)


def test_song_key():
    assert song_key("Sombr - Homewrecker") == song_key("HOMEWRECKER – sombr!") != song_key("Sombr - Other")
    assert song_key("Анна - Утро") == song_key("УТРО - анна") and song_key("???") == "???"


def test_plays_are_counted():
    store = Store(":memory:")
    for khz, pi in ((102_300, "0x1023"), (90_800, "0x1023"), (88_500, "0x2289")):
        store.update_station(khz, pi, f"S{khz}", None)
    song, other = track("Sombr", "Homewrecker"), track("Анна", "Утро")
    for now in (1000, 1500, 2000):  # звучит долго: перерывы меньше 10 минут
        store.add_play(102_300, song, now)
    store.add_play(90_800, song, 2100)  # та же программа на другой частоте
    store.add_play(88_500, song, 2100)
    store.add_play(102_300, other, 2200)
    store.add_play(102_300, song, 9000)
    first, second = store.songs()
    assert (first["artist"], first["plays"], first["first"], first["last"], first["khz"]) == (
        "Sombr", 3, 1000, 9000, [88_500, 102_300])
    assert second["title"] == "Утро"
    assert [s["title"] for s in store.songs("УТР анн")] == ["Утро"] and store.songs("нет") == []
    assert [s["plays"] for s in store.songs(khz=88_500)] == [1]
    assert [s["artist"] for s in store.songs(order="artist")] == ["Sombr", "Анна"]
    assert len(store.songs(limit=1)) == 1 and [s["khz"] for s in store.song_stations()] == [88_500, 102_300]
    store.purge(1)
    assert len(store.songs()) == 2 and store.songs(days=1) == []
    now = time.time()
    store.add_play(102_300, song, now - 3 * 86400)
    store.add_play(102_300, song, now - 100)
    assert [[s["plays"] for s in store.songs(days=d)] for d in (1, 7)] == [[1], [2]]
    recent, = store.songs(days=7)
    assert recent["first"] == 1000  # впервые - за всё время
    assert [round(now - p["started"]) for p in store.song_plays(recent["id"])][:2] == [100, 3 * 86400]
    assert len(store.song_plays(recent["id"])) == 5 and len(store.song_plays(recent["id"], 2)) == 2


def test_artist_may_come_later():
    store, title = Store(":memory:"), track(None, "Homewrecker")
    for now, event in ((0, title), (30, track("Sombr", "Homewrecker")), (60, title), (90, Event("track", "Homewrecker - Sombr"))):
        store.add_play(102_300, event, 1000 + now)
    song, = store.songs()
    assert (song["artist"], song["title"], song["plays"]) == ("Sombr", "Homewrecker", 1)
    store.add_play(88_500, Event("track", "Утро - Анна"), 1000)
    store.add_play(88_500, track("Анна", "Утро"), 1030)
    assert [(s["artist"], s["plays"]) for s in store.songs("утро")] == [("Анна", 1)]


def test_known_and_empty_stations(monkeypatch):
    store, now = Store(":memory:"), [1e9]
    monkeypatch.setattr("sdrscan.store.time.time", lambda: now[0])
    store.save_scan(87_500, 108_000, [(88_500, 20.0), (90_500, 10.0)])
    store.update_station(88_500, "0x2289", None, None)
    for _ in range(3):
        assert store.empty_stations() == set()
        store.mark_silent(88_500)
        store.mark_silent(90_500)
    assert store.empty_stations() == {90_500} and store.known_stations() == {88_500}
    now[0] += 8 * 86400
    assert store.empty_stations() == set()  # пора проверить снова
    now[0] += 30 * 86400
    store.mark_silent(88_500)
    assert store.known_stations() == set() and store.empty_stations() == {88_500}
    store.update_station(88_500, "0x2289", None, None)
    assert store.known_stations() == {88_500} and store.empty_stations() == set()


def test_record_step():
    step = job("[{record: {stations: [88.5, 102.3], gain: tune}}]").steps[0]
    assert (step.stations, step.duration, step.gain) == ((88_500, 102_300), 60, "tune")
    for bad in ("{}", "{stations: saved}", "{stations: [88.5], duration: 6m}", "{stations: []}"):
        with pytest.raises(ConfigError):
            job(f"[{{record: {bad}}}]")


def raw_group(raw):
    return {"raw_data": raw}


def test_group_fields():
    decode = GroupDecoder()
    assert decode(raw_group("7201 0558 E0E0 524F"))["prog_type"] == "Pop music" and decode(raw_group("7201 0558 E0E0 524F"))["ta"]
    assert not decode(raw_group("7201 0548 E0E0 524F"))["ta"]
    assert "prog_type" not in decode(raw_group("7201 ---- E0E0 524F"))
    assert "ta" not in decode(raw_group("7201 2540 E0E0 524F"))


def test_rtplus_marks_the_song():
    text = "Mix FM | Homewrecker - Sombr"
    decode, parser, events = GroupDecoder(), RdsParser(), []

    def feed(groups):
        for group in groups:
            events.extend(parser.feed(decode(raw_group(" ".join(f"{b:04X}" for b in group)))))
    tags = rds_signal.rtplus_groups([(1, 9, 11), (4, 23, 5)])
    feed(2 * (rds_signal.ps_groups(b"MIX FM") + rds_signal.text_groups(text.encode()) + tags) + 2 * tags[1:])
    tracks = {(e.artist, e.title) for e in events if e.kind == "track"}
    assert tracks == {("Sombr", "Homewrecker")}
    events.clear()
    feed(4 * rds_signal.rtplus_groups([(1, 11, 9), (4, 23, 5)])[1:])  # метка режет слово: она от другого текста
    assert not any(e.title == "mewrecker" for e in events if e.kind == "track")


def test_separator_is_not_a_name():
    parser = RdsParser()
    assert show(parser, ["********"], 5) == [] and parser.ps is None
    assert show(parser, ["STUDIO"], 5) == [("name", "STUDIO")]


def test_static_name_is_not_a_ticker():
    parser = RdsParser()
    assert show(parser, ["ROCK FM"], 200) == [("name", "ROCK FM")]
    assert show(parser, ["NEWS FM"], 200) == [("name", "NEWS FM")]


def test_best_gain_is_remembered_for_similar_windows(monkeypatch):
    store = Store(":memory:")
    store.save_gain([102_300, 102_500, 103_400, 103_700], "30")
    assert store.best_gain([102_300, 102_500, 102_900, 103_400, 103_700], 100) == "30"
    assert store.best_gain([103_700], 100) is None
    store.save_gain([102_300, 102_500, 103_400], "25")  # заменяет похожее окно
    assert store.best_gain([102_300, 102_500, 103_400, 103_700], 100) == "25"
    assert store.best_gain([102_300, 102_500, 103_400], 0) is None


def test_windows_cover_every_station_once():
    rnd = random.Random(3)
    for _ in range(300):
        stations = rnd.sample(range(87_500, 108_001, 100), rnd.randint(1, 60))
        windows = plan_windows(stations)
        assert sorted(stations) == [khz for window in windows for khz in window]
        for window in windows:
            center = choose_center(window)
            assert len(window) <= 12 and all(abs(khz - center) <= SPAN_KHZ // 2 for khz in window)


def test_window_center_avoids_stations():
    assert plan_windows([103_700, 102_300, 102_500, 103_400, 95_000]) == [[95_000], [102_300, 102_500, 103_400, 103_700]]
    for window in ([103_700], [102_300, 102_500, 103_400, 103_700], [96_100, 96_400, 97_600]):
        assert min(abs(khz - choose_center(window)) for khz in window) >= 250


def test_watch_mode():
    assert job("[{watch: {mode: parallel}}]").steps[0].parallel
    assert not job("[{watch: {}}]").steps[0].parallel


@pytest.mark.parametrize("mode", ["best", "tune"])
def test_measured_gain_option(mode):
    assert job(f"[{{rds: {{stations: [101.2], gain: {mode}}}}}]").steps[0].gain == mode
    with pytest.raises(ConfigError):
        job(f"[{{scan: {{gain: {mode}}}}}]")


def test_gain_option():
    assert job("[{rds: {stations: [101.2], gain: 20}}]").steps[0].gain == "20"
    assert job("[{scan: {gain: 19.7}}]").steps[0].gain == "19.7"
    assert job("[{watch: {gain: auto}}]").steps[0].gain == "auto"
    assert job("[scan]").steps[0].gain is None
    for bad in ("-1", "99", "high"):
        with pytest.raises(ConfigError):
            job(f"[{{scan: {{gain: {bad}}}}}]")


@pytest.mark.parametrize("codec, text", [
    *(("cp1251", t) for t in (
        "Анна", "Утро", "РАДИО 7", "Дорога домой", "НОВОСТИ", "Кино - Группа крови", "АЛЛА ПУГАЧЕВА", "Европа Плюс",
        "Ёлка - Прованс", "Русское Радио", "Сплин - Выхода нет", "Земфира - Искала", "Погода на завтра: дождь")),
    *(("cp1253", t) for t in (
        "Ράδιο", "ΡΑΔΙΟ", "Ειδήσεις", "ΝΕΑ ΤΗΣ ΗΜΕΡΑΣ", "Καλημέρα Κύπρος", "ΚΥΠΡΟΣ", "Γιώργος Νταλάρας",
        "Άννα Βίσση - Δώδεκα", "ΕΛΛΗΝΙΚΗ ΜΟΥΣΙΚΗ", "Χάρις Αλεξίου", "Μουσική για όλους", "Ο καιρός σήμερα")),
])
def test_detects_language(codec, text):
    assert detect_codec(text.encode(codec)) == codec


def test_western_text_uses_the_rds_table():
    for data in (b"ANT1 RADIO 102,7", b"Beyonc\x82 - Halo", b"\xc1\xc2", b""):
        assert detect_codec(data) is None


def test_short_name_follows_the_language_of_the_text():
    p = RdsParser()
    assert send(p, text="Καλημέρα Κύπρος!", times=2, codec="cp1253")[0].text == "Καλημέρα Κύπρος!"
    assert send(p, name="ΑΡΤ", times=2, codec="cp1253")[0].text == "ΑΡΤ"


def test_fixed_charset():
    data = "Ράδιο".encode("cp1253")
    for charset, expected in (("cp1253", "Ράδιο"), ("cp1251", data.decode("cp1251")), ("rds", decode_bytes(data, None))):
        assert send(RdsParser(charset), text="Ράδιο", times=2, codec="cp1253")[0].text == expected
    assert send(RdsParser(), text="Beyonc\x82", times=2, codec="latin-1")[0].text == "Beyoncé"


def test_partial_name_and_text():
    p = RdsParser()
    assert p.partial() == ("", "")
    p.feed({"raw_data": "7201 0408 E0E0 524F"})
    p.feed({"raw_data": "7201 040B E0E0 464D"})
    p.feed({"raw_data": "7201 2140 4E6F ----"})
    p.feed({"raw_data": "7201 2141 2D20 460D"})
    assert p.partial() == ("RO····FM", "No··- F")
    p.restart()
    p.feed({"raw_data": "7201 0408 E0E0 D0C0"})
    p.feed({"raw_data": "7201 0409 E0E0 C4C8"})
    assert p.partial() == ("РАДИ····", "")


def test_meter(monkeypatch):
    now = [100.0]
    monkeypatch.setattr(rds.time, "monotonic", lambda: now[0])
    m = Meter()
    assert m.percent() is None
    for _ in range(int(20 * 11.42)):  # полный поток, половина блоков потеряна
        now[0] += 1 / 11.42
        m.feed({"raw_data": "7201 0408 ---- ----"})
    assert 48 <= m.percent() <= 52
    now[0] += 7.5  # синхронизация потеряна
    assert 23 <= m.percent() <= 27
    now[0] += 20
    assert m.percent() == 0
