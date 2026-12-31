import asyncio
import logging
import re
import sqlite3
import wave
from contextlib import suppress

import pytest
from aiohttp.test_utils import TestClient, TestServer

from sdrscan import transfer
from sdrscan.app import App
from sdrscan.config import parse_jobs
from sdrscan.engine import Engine
from sdrscan.rds import Event
from sdrscan.receiver import ReceiverError, ReceiverStalled, SimulatedReceiver
from sdrscan.store import Store
from sdrscan.web import create_web

JOBS = """
jobs:
  - {name: survey, priority: 5, steps: [{scan: {}}, {rds: {dwell: 0.1s, skip_silent: 0.05s}}]}
  - {name: watch, steps: [{watch: {stations: [101.2, 91.2], dwell: 0.05s}}]}
  - {name: short, duration: 0.1s, steps: [{watch: {stations: [101.2]}}]}
  - {name: other, steps: [{watch: {stations: [101.2]}}]}
  - {name: nosave, save: none, steps: [{scan: {}}, {rds: {dwell: 0.05s}}]}
  - {name: gains, steps: [{rds: {stations: [91.2], dwell: 0.05s, gain: 10}}, {rds: {stations: [91.2], dwell: 0.05s}}]}
  - {name: best, steps: [{rds: {stations: [101.2, 102.0], dwell: 0.05s, gain: best}}]}
  - {name: tune, steps: [{rds: {stations: [101.2, 102.0], dwell: 0.05s, gain: tune}}]}
  - {name: record, steps: [{record: {stations: [101.2, 102.0], duration: 0.5s, gain: 30}}]}
  - {name: parallel, steps: [{watch: {stations: [101.2, 102.0, 103.0], mode: parallel}}]}
  - {name: too_wide, steps: [{watch: {stations: [91.2, 101.2], mode: parallel}}]}
  - {name: saved, steps: [{rds: {stations: saved, dwell: 0.05s}}]}
"""


class Radio(SimulatedReceiver):
    """Проверяет, что приёмник никогда не используется дважды одновременно."""

    def __init__(self):
        super().__init__(delay=0.005)
        self.busy, self.visited, self.fail, self.gains = False, [], 0, []
        self.error, self.resets = ReceiverError("нет приёмника"), 0
        self.shares = {}  # усиление: какую долю пакетов принимать

    async def recover(self):
        assert not self.busy, "сброс во время приёма"
        self.resets += 1
        return True

    async def rds(self, window, gain=None):
        assert not self.busy, "приёмник занят"
        self.busy = True
        self.gains.append(gain)
        try:
            self.visited += window
            if self.fail:
                self.fail -= 1
                raise self.error
            received = 0.0
            async for group in super().rds(window, gain):
                received += self.shares.get(gain, 1.0)
                if received >= 1:
                    received -= 1
                    yield group
        finally:
            await asyncio.sleep(0.005)
            self.busy = False


def scenario(body):
    async def main():
        radio, store = Radio(), Store(":memory:")
        engine = Engine(radio, store)
        engine.retry_delay = 0.01
        worker = asyncio.create_task(engine.run_forever())
        try:
            await body(engine, store, radio, parse_jobs(JOBS))
            assert not worker.done()
        finally:
            worker.cancel()
            with suppress(asyncio.CancelledError):
                await worker
        assert not radio.busy
        store.close()

    asyncio.run(asyncio.wait_for(main(), 20))


async def until(condition):
    async with asyncio.timeout(5):
        while not condition():
            await asyncio.sleep(0.005)


def statuses(store):
    return {r["job"]: r["status"] for r in store.runs()}


def test_survey_finds_stations_and_songs():
    async def body(engine, store, radio, jobs):
        engine.submit(jobs["survey"], "manual")
        await until(lambda: statuses(store)["survey"] == "done")
        assert [s["khz"] for s in store.stations()] == [91_200, 101_200, 104_500] == radio.visited
        assert store.stations()[0]["name"] == "ROCK FM"
        tracks = store.messages(kinds=["track"])
        assert {t["khz"] for t in tracks} == {91_200, 101_200} and tracks[0]["artist"]
        assert {s["text"] for s in store.songs()} == {t["text"] for t in tracks}
        assert all(s["plays"] == 1 for s in store.songs())
        texts = [(m["khz"], m["text"]) for m in store.messages(kinds=["text"])]
        assert len(texts) == len(set(texts))  # save: change не пишет повторы
    scenario(body)


def test_priority_preempts_and_resumes():
    async def body(engine, store, radio, jobs):
        engine.submit(jobs["watch"], "manual")
        await until(lambda: len(set(radio.visited)) == 2)
        assert engine.submit(jobs["watch"], "manual") is None
        engine.submit(jobs["other"], "manual")
        engine.submit(jobs["survey"], "manual")
        await until(lambda: statuses(store)["survey"] == "done")
        await until(lambda: statuses(store)["watch"] == "running")  # равная other ждёт
        assert statuses(store)["other"] == "queued"
        assert engine.stop("other") and engine.stop("watch") and not engine.stop("short")
        await until(lambda: engine.current is None)
        assert statuses(store) == {"watch": "stopped", "other": "stopped", "survey": "done"}
    scenario(body)


def test_duration_ends_job_normally():
    async def body(engine, store, radio, jobs):
        engine.submit(jobs["short"], "manual")
        await until(lambda: statuses(store)["short"] == "done")
        assert radio.visited == [101_200]
    scenario(body)


def test_failures():
    async def body(engine, store, radio, jobs):
        engine.submit(jobs["saved"], "manual")
        await until(lambda: statuses(store)["saved"] == "failed")
        assert "список станций пуст" in store.runs()[0]["error"]
        radio.fail = 3  # временный сбой переживается
        engine.submit(jobs["watch"], "manual")
        await until(lambda: store.messages())
        engine.stop("watch")
        await until(lambda: engine.current is None)
        assert radio.resets == 0
        radio.fail = 100
        engine.submit(jobs["gains"], "manual")  # разовая джоба не повторяется
        await until(lambda: store.runs()[0]["status"] == "failed")
        assert store.runs()[0]["error"] == "нет приёмника" and radio.fail == 99
    scenario(body)


def test_watch_survives_a_long_failure(monkeypatch, caplog):
    monkeypatch.setattr("sdrscan.engine.RETRY_MAX_SECONDS", 0.02)
    caplog.set_level(logging.INFO, "sdrscan")

    async def body(engine, store, radio, jobs):
        radio.fail, radio.error = 30, ReceiverStalled("нет данных")
        engine.submit(jobs["watch"], "manual")
        await until(lambda: radio.resets == 3)
        assert "выньте его из USB" in engine.current.detail
        await until(lambda: "приём восстановлен" in caplog.messages and store.messages())
        assert radio.resets == 30 and statuses(store)["watch"] == "running"
        assert sum(m.startswith("сбой приёмника") for m in caplog.messages) == 8  # 1-6, 12 и 24
        engine.stop("watch")
        await until(lambda: engine.current is None)
        radio.fail = 100
        engine.submit(jobs["watch"], "manual")
        await until(lambda: radio.resets == 35)
        engine.stop("watch")  # остановить можно и во время сбоя
        await until(lambda: engine.current is None)
        assert store.runs()[0]["status"] == "stopped"
        radio.fail, resets = 1, radio.resets
        engine.submit(jobs["gains"], "manual")
        await until(lambda: store.runs()[0]["status"] == "failed")
        assert radio.resets == resets + 1
    scenario(body)


def test_parallel_watch():
    async def body(engine, store, radio, jobs):
        engine.submit(jobs["parallel"], "manual")
        await until(lambda: engine.current and engine.current.listening and store.messages(kinds=["track"]))
        assert [s.khz for s in engine.current.listening.stations] == [101_200, 102_000, 103_000]
        assert radio.visited == [101_200, 102_000, 103_000]  # одно окно без переключений
        engine.stop("parallel")
        engine.submit(jobs["too_wide"], "manual")
        await until(lambda: statuses(store).get("too_wide") == "failed")
        assert "не помещаются" in store.runs()[0]["error"]
    scenario(body)


def test_gain_is_passed_to_the_receiver():
    async def body(engine, store, radio, jobs):
        engine.submit(jobs["gains"], "manual")
        await until(lambda: statuses(store)["gains"] == "done")
        assert radio.gains == ["10", None]
        assert store.stations()[0]["partial_name"] == "ROCK FM"
    scenario(body)


def test_best_gain_is_measured_once():
    async def body(engine, store, radio, jobs):
        engine.trial_seconds = 0.15
        radio.shares = {"20": 0.05, "30": 0.5, "40": 0.2, "35": 1.0}

        async def run(name):
            radio.gains.clear()
            engine.submit(jobs[name], "manual")
            await until(lambda: engine.current)
            await until(lambda: engine.current is None)
            assert store.runs()[0]["status"] == "done"
            return radio.gains
        assert await run("best") == ["30", "20", "40", "35", "35"]
        assert await run("best") == ["35"]
        radio.shares = {"20": 1.0, "30": 0.3, "40": 0.05, "25": 0.5, "15": 0.4}
        assert await run("tune") == ["30", "20", "40", "25", "15", "20"]
        assert await run("best") == ["20"]
        radio.shares = {"20": 0, "30": 0.15, "35": 0.25, "40": 0.4, "45": 0.65, "49": 1.0}
        assert await run("tune") == ["30", "20", "40", "35", "45", "49", "49"]
        radio.shares = {"20": 0, "30": 0, "40": 0}  # RDS нет нигде: без лишней пробы
        assert await run("tune") == ["30", "20", "40", "30"]
        radio.gain = "best"  # из настроек аддона
        radio.shares = {"20": 0.05, "30": 1.0, "40": 0.3, "35": 0.6}
        assert await run("gains") == ["10", "30", "20", "40", "35", "30"]
    scenario(body)


def test_scan_gain():
    async def body(engine, store, radio, jobs):
        used, spectrum = [], radio.spectrum

        async def spy(start, end, integrate, gain=None):
            used.append(gain)
            return await spectrum(start, end, integrate, gain)
        radio.spectrum = spy
        for radio.gain in ("auto", "best"):
            engine.trial_seconds = 0.02
            engine.submit(jobs["survey"], "manual")
            await until(lambda: engine.current)
            await until(lambda: engine.current is None)
        assert used == [None, "30"]
    scenario(body)


def test_survey_uses_known_stations_and_skips_empty_ones():
    async def body(engine, store, radio, jobs):
        store.update_station(97_600, "0x2276", "POLITIS", None)  # сканирование её не найдёт
        store.save_scan(87_500, 108_000, [(91_200, 9.0), (93_300, 9.0)])
        for _ in range(3):
            store.mark_silent(93_300)
        engine.submit(jobs["saved"], "manual")
        await until(lambda: statuses(store).get("saved") == "done")
        assert sorted(radio.visited) == [91_200, 97_600]
        radio.visited.clear()
        engine.submit(jobs["survey"], "manual")
        await until(lambda: statuses(store).get("survey") == "done")
        assert sorted(radio.visited) == [91_200, 97_600, 101_200, 104_500]
        assert next(x for x in store.stations() if x["khz"] == 97_600)["silent"] == 2
    scenario(body)


def test_record(tmp_path):
    async def body(engine, store, radio, jobs):
        engine.submit(jobs["record"], "manual")
        await until(lambda: statuses(store).get("record") == "failed")  # папка не задана
        engine.records = tmp_path / "records"
        engine.submit(jobs["record"], "manual")
        await until(lambda: store.runs()[0]["status"] == "done")
        file, = engine.records.iterdir()
        with wave.open(str(file)) as recorded:
            assert recorded.getparams()[:4] == (2, 2, 171_000, 85_500)
        radio.delay = 1
        engine.submit(jobs["record"], "manual")
        await until(lambda: list(engine.records.glob("*.part")))
        engine.stop("record")
        await until(lambda: engine.current is None)
        assert list(engine.records.iterdir()) == [file]  # недописанный файл удалён

        app = App(engine, store, tmp_path / "none")
        async with TestClient(TestServer(create_web(app))) as c:
            assert await (await c.get("/api/records")).json() == [{"name": file.name, "size": file.stat().st_size}]
            answer = await c.get(f"/api/records/{file.name}")
            assert await answer.read() == file.read_bytes() and "attachment" in answer.headers["Content-Disposition"]
            for bad in ("1.wav", "..%2Fnone", "1..%2F..%2Fx.wav"):
                assert (await c.get(f"/api/records/{bad}")).status == 404
    scenario(body)


def test_save_none_writes_nothing():
    async def body(engine, store, radio, jobs):
        engine.submit(jobs["nosave"], "manual")
        await until(lambda: statuses(store)["nosave"] == "done")
        assert radio.visited and not store.stations() and not store.messages() and not store.songs()
    scenario(body)


def test_partial_scan_keeps_other_stations():
    store = Store(":memory:")
    store.save_scan(87_500, 108_000, [(91_200, 20.0), (101_200, 20.0)])
    store.save_scan(87_500, 95_000, [(92_000, 20.0)])
    assert store.saved_stations() == [92_000, 101_200]


def test_restart_marks_unfinished_runs(tmp_path):
    store = Store(tmp_path / "db")
    store.add_run("a", "manual")
    store.close()
    assert Store(tmp_path / "db").runs()[0]["status"] == "interrupted"


def test_old_database_is_upgraded(tmp_path):
    db = sqlite3.connect(tmp_path / "db")
    db.execute("CREATE TABLE stations (khz INTEGER PRIMARY KEY, pi TEXT, name TEXT, program TEXT, level REAL, "
               "first_seen REAL NOT NULL, last_seen REAL NOT NULL, in_last_scan INTEGER NOT NULL DEFAULT 0)")
    db.execute("INSERT INTO stations VALUES (88500, '0x1', 'A', 'Pop', 19.8, 1, 1, 1)")
    db.execute("CREATE TABLE messages (id INTEGER PRIMARY KEY, ts REAL NOT NULL, run_id INTEGER, khz INTEGER NOT NULL, "
               "kind TEXT NOT NULL, text TEXT NOT NULL, artist TEXT, title TEXT, raw TEXT)")
    db.execute("INSERT INTO messages (ts, khz, kind, text) VALUES (1, 88500, 'text', 'The')")
    db.commit()
    db.close()
    for _ in range(2):
        store = Store(tmp_path / "db")
        store.update_quality(88_500, 42)
        assert store.stations()[0]["quality"] == 42 and store.saved_stations() == [88_500]
        station, message = store.stations()[0], store.messages()[0]
        assert (station["name"], station["partial_name"], station["last_text"]) == (None, "A", None)
        assert message["confirmed"] == 0
        store.close()


def test_songs_are_imported_from_the_history_once(tmp_path):
    store = Store(tmp_path / "db")
    store.db.executemany(
        "INSERT INTO messages (ts, khz, kind, text, artist, title, confirmed) VALUES (?, 88500, ?, 'B - C', 'B', 'C', ?)",
        [(3, "track", 1), (300, "track", 1), (5000, "track", 1), (9000, "track", 0), (9000, "text", 1)])
    store.db.executescript("DROP TABLE songs; DROP TABLE plays")  # как в базе 0.3.0-ha3
    store.close()
    for _ in range(2):
        store = Store(tmp_path / "db")
        assert [(s["text"], s["plays"], s["first"], s["last"]) for s in store.songs()] == [("B - C", 2, 3, 5000)]
        store.close()


def test_database_moves_to_another_installation(tmp_path):
    header = {"X-Requested-With": "sdr-scan"}
    folders = [tmp_path / "old", tmp_path / "new"]
    for folder, song in zip(folders, ("A - B", "C - D")):
        folder.mkdir()
        store = Store(folder / "sdr-scan.db")
        store.add_play(88_500, Event("track", song))
        store.close()

    def titles(path):
        store = Store(path)
        try:
            return [s["text"] for s in store.songs()]
        finally:
            store.close()

    async def main():
        old, new = (Store(folder / "sdr-scan.db") for folder in folders)
        def client(store):
            return TestClient(TestServer(create_web(App(Engine(SimulatedReceiver(0.01), store), store, tmp_path / "none"))))
        async with client(old) as a, client(new) as b:
            old.add_play(88_500, Event("track", "E - F"))  # ещё в журнале WAL
            answer = await a.get("/api/database")
            assert "attachment" in answer.headers["Content-Disposition"]
            data = await answer.read()
            foreign = tmp_path / "foreign.db"
            other = sqlite3.connect(foreign)
            other.executescript("CREATE TABLE runs (x); CREATE TABLE stations (x); CREATE TABLE messages (x)")
            other.close()
            trigger = tmp_path / "trigger.db"
            trigger.write_bytes(data)
            other = sqlite3.connect(trigger)
            other.executescript("CREATE TRIGGER t AFTER INSERT ON plays BEGIN DELETE FROM songs; END")
            other.close()
            for bad in (b"", b"text", data[:5000], foreign.read_bytes(), trigger.read_bytes()):
                assert (await b.post("/api/database", data=bad, headers=header)).status == 422
            assert not (await (await b.get("/api/status")).json())["import_waiting"]
            assert (await b.post("/api/database", data=data)).status == 403
            assert (await b.post("/api/database", data=data, headers=header)).status == 200
            assert (await (await b.get("/api/status")).json())["import_waiting"]
            assert [s["text"] for s in new.songs()] == ["C - D"]  # до перезапуска всё по-прежнему
        old.close()
        new.close()
    asyncio.run(main())

    path = folders[1] / "sdr-scan.db"
    assert sorted(f.name for f in folders[1].iterdir()) == ["import.db", "sdr-scan.db"]
    assert transfer.apply(path) and not transfer.apply(path)
    assert sorted(titles(path)) == ["A - B", "E - F"]
    assert titles(transfer.previous_path(path)) == ["C - D"]


def test_current_activity_and_log(tmp_path):
    async def body(engine, store, radio, jobs):
        app = App(engine, store, tmp_path / "none")
        logger = logging.getLogger("sdrscan")
        logger.setLevel(logging.INFO)
        logger.addHandler(app.log_buffer)
        try:
            assert app.current() is None
            engine.submit(jobs["watch"], "manual")
            await until(lambda: (c := app.current()) and c["listening"] and c["listening"]["stations"][0]["pi"])
            now = app.current()
            assert (now["job"], now["step"], now["steps"], now["listening"]["total"]) == ("watch", 1, 1, 2)
            assert now["listening"]["left"] <= 0.05 and now["listening"]["stations"][0]["quality"] is None
            await until(lambda: any("песня" in r["text"] for r in app.log_buffer.records))
            engine.stop("watch")
            await until(lambda: engine.current is None)
            assert app.current() is None
            ids = [r["id"] for r in app.log_buffer.records]
            assert ids == sorted(set(ids))
        finally:
            logger.removeHandler(app.log_buffer)
    scenario(body)


def test_web(tmp_path):
    path = tmp_path / "jobs.yaml"
    path.write_text(JOBS)
    header = {"X-Requested-With": "sdr-scan"}

    async def main():
        store = Store(":memory:")
        app = App(Engine(SimulatedReceiver(0.01), store), store, path)
        app.reload()
        async with TestClient(TestServer(create_web(app))) as c:
            page = await c.get("/")
            assert page.status == 200 and "script-src 'self'" in page.headers["Content-Security-Policy"]
            links = re.findall(r'"(static/[^"]+)"', await page.text())
            assert len(links) == 2 and all(re.search(r"\?v=[0-9a-f]{12}$", link) for link in links)
            for link in links:
                assert (await c.get(f"/{link}")).status == 200
            assert (await c.get("/api/log")).status == 200
            assert (await c.post("/api/jobs/survey/start")).status == 403
            assert (await c.post("/api/jobs/survey/start", headers=header)).status == 200
            assert (await c.post("/api/jobs/survey/start", headers=header)).status == 409
            assert (await c.post("/api/jobs/none/start", headers=header)).status == 404
            assert (await (await c.get("/api/status")).json())["jobs"][0]["state"] == "queued"
            assert (await c.post("/api/jobs/survey/stop", headers=header)).status == 200
            store.add_play(101_200, Event("track", "=1+1; - Утро", "=1+1;", "Утро"))
            store.add_play(91_200, Event("track", "A - B"))
            answer = await (await c.get("/api/songs?limit=1&order=artist")).json()
            assert [s["text"] for s in answer["songs"]] == ["=1+1; - Утро"] and answer["more"]
            assert [s["khz"] for s in answer["stations"]] == [91_200, 101_200]
            plays = await (await c.get(f"/api/songs/{answer['songs'][0]['id']}/plays")).json()
            assert [p["khz"] for p in plays] == [101_200]
            assert len((await (await c.get("/api/songs?days=7")).json())["songs"]) == 2
            assert (await c.get("/api/songs/x/plays")).status == 404 and (await c.get("/api/songs?days=0")).status == 400
            table = await c.get("/api/songs.csv?q=утро&days=1")
            assert "attachment" in table.headers["Content-Disposition"]
            head, row = (await table.read()).decode("utf-8-sig").splitlines()
            assert head.startswith("Исполнитель;Название") and row.startswith("\"'=1+1;\";Утро;101.2;1;20")
            assert (await c.get("/api/songs?order=x")).status == 400 == (await c.get("/api/songs.csv?khz=x")).status
            for query in ("limit=0", "limit=x", "khz=-1", "kinds=bad", "before=" + "9" * 30):
                assert (await c.get(f"/api/messages?{query}")).status == 400, query
            path.write_text("jobs: [")
            assert (await c.post("/api/reload", headers=header)).status == 422
            assert len(app.jobs) == 12  # прежние джобы сохранились
        async with TestClient(TestServer(create_web(app, frozenset({"172.30.32.2"})))) as c:
            assert (await c.get("/api/status")).status == 403

    asyncio.run(main())
