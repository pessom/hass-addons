from datetime import datetime
from pathlib import Path

import pytest

from sdrscan.config import ConfigError, load_jobs, parse_duration, parse_jobs
from sdrscan.cron import Cron
from sdrscan import rds
from sdrscan.rds import Meter, RdsParser, detect_codec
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
    ("[{watch: {mode: parallel}}]", ""),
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


def test_parser_reports_only_changes_and_running_items():
    p = RdsParser()
    first = p.feed({"pi": "0x7201", "ps": "ROCK FM", "prog_type": "News", "ta": True})
    assert [e.kind for e in first] == ["name", "program", "traffic"]
    assert p.feed({"pi": "0x7201", "ps": "ROCK FM", "prog_type": "News", "ta": True}) == []
    tags = [{"content-type": "item.title", "data": "Song"}]
    assert p.feed({"radiotext_plus": {"item_running": False, "tags": tags}}) == []
    assert p.feed({"radiotext_plus": {"item_running": True, "tags": tags}})[0].title == "Song"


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


def test_western_text_is_left_to_redsea():
    for data in (b"ANT1 RADIO 102,7", b"Beyonc\x82 - Halo", b"\xc1\xc2", b""):
        assert detect_codec(data) is None


def test_short_name_follows_the_language_of_the_text():
    p = RdsParser()
    text = "Καλημέρα Κύπρος!".encode("cp1253")
    for i in range(0, 16, 4):
        p.feed({"raw_data": f"7201 {0x2140 + i // 4:04X} {text[i:i + 2].hex()} {text[i + 2:i + 4].hex()}"})
    event, = p.feed({"radiotext": "?" * 16})
    assert event.text == "Καλημέρα Κύπρος!"
    name = "ΑΡΤ".encode("cp1253").ljust(8)  # сам по себе неоднозначен
    for i in range(4):
        p.feed({"raw_data": f"7201 {0x0408 + i:04X} E0E0 {name[i * 2:i * 2 + 2].hex()}"})
    assert p.feed({"ps": "???     "})[0].text == "ΑΡΤ"


def test_fixed_charset():
    for charset, expected in (("cp1253", "Ράδιο"), ("cp1251", "СЬдйп"), ("rds", "?????")):
        p = RdsParser(charset)
        data = "Ράδιο".encode("cp1253") + b"\r  "
        for i in range(0, 8, 4):
            p.feed({"raw_data": f"7201 {0x2140 + i // 4:04X} {data[i:i + 2].hex()} {data[i + 2:i + 4].hex()}"})
        assert p.feed({"radiotext": "?????"})[0].text == expected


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


def test_lost_block_leaves_text_as_is():
    p = RdsParser()
    p.feed({"raw_data": "7201 2140 CFF0 ----"})
    p.feed({"raw_data": "7201 2141 E8E2 E5F2"})
    event, = p.feed({"raw_data": "7201 2142 0D20 2020", "radiotext": "x"})
    assert event.text == "x" and event.raw is None
