"""История в SQLite. Запросы короткие, поэтому выполняются прямо в цикле событий."""

from __future__ import annotations

import sqlite3
import time
from pathlib import Path
from typing import Any

from .rds import Event
from .songs import song_key

KNOWN_DAYS, RECHECK_DAYS, SILENT_LIMIT = 30, 7, 3
PLAY_GAP = 600.0  # та же песня после такого перерыва - новое проигрывание
SONG_ORDER = {
    "recent": "last DESC", "plays": "plays DESC, last DESC", "artist": "fold(COALESCE(g.artist, g.text)), fold(g.title)",
    "title": "fold(COALESCE(g.title, g.text))", "first": "first DESC",
}

_SCHEMA = """
CREATE TABLE IF NOT EXISTS runs (
    id INTEGER PRIMARY KEY, job TEXT NOT NULL, origin TEXT NOT NULL, status TEXT NOT NULL,
    queued REAL NOT NULL, started REAL, finished REAL, error TEXT);
CREATE TABLE IF NOT EXISTS stations (
    khz INTEGER PRIMARY KEY, pi TEXT, name TEXT, program TEXT, level REAL,
    first_seen REAL NOT NULL, last_seen REAL NOT NULL, in_last_scan INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS messages (
    id INTEGER PRIMARY KEY, ts REAL NOT NULL, run_id INTEGER, khz INTEGER NOT NULL,
    kind TEXT NOT NULL, text TEXT NOT NULL, artist TEXT, title TEXT, raw TEXT);
CREATE TABLE IF NOT EXISTS names (
    khz INTEGER NOT NULL, name BLOB NOT NULL, shown INTEGER NOT NULL, PRIMARY KEY (khz, name)) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS gains (stations TEXT PRIMARY KEY, gain TEXT NOT NULL, ts REAL NOT NULL);
CREATE TABLE IF NOT EXISTS songs (
    id INTEGER PRIMARY KEY, key TEXT NOT NULL UNIQUE, text TEXT NOT NULL, artist TEXT, title TEXT);
CREATE TABLE IF NOT EXISTS plays (
    id INTEGER PRIMARY KEY, song_id INTEGER NOT NULL, khz INTEGER NOT NULL, started REAL NOT NULL, heard REAL NOT NULL);
CREATE INDEX IF NOT EXISTS plays_song ON plays (song_id);
CREATE INDEX IF NOT EXISTS plays_heard ON plays (heard);
CREATE INDEX IF NOT EXISTS messages_khz ON messages (khz, id);
CREATE INDEX IF NOT EXISTS messages_ts ON messages (ts);
"""


class Store:
    def __init__(self, path: Path | str) -> None:
        self.path = Path(path)
        self.db = sqlite3.connect(path, isolation_level=None)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.create_function("fold", 1, lambda text: (text or "").casefold(), deterministic=True)
        had_songs = self._all("SELECT 1 FROM sqlite_master WHERE name='plays'")
        self.db.executescript(_SCHEMA)
        self._upgrade()
        if not had_songs:
            self._import_songs()
        # Запуски, оборванные остановкой приложения.
        self.db.execute(
            "UPDATE runs SET status='interrupted', finished=? WHERE status IN ('queued','running')",
            (time.time(),),
        )

    def _upgrade(self) -> None:
        """Добавляет столбцы, которых не было в базах прежних версий."""
        def add(table: str, column: str, kind: str) -> bool:
            if column in {r["name"] for r in self.db.execute(f"PRAGMA table_info({table})")}:
                return False
            self.db.execute(f"ALTER TABLE {table} ADD COLUMN {column} {kind}")
            return True

        add("stations", "quality", "INTEGER")
        add("stations", "partial_text", "TEXT")
        add("stations", "silent", "INTEGER NOT NULL DEFAULT 0")  # обходов подряд без RDS
        add("stations", "checked", "REAL")
        if add("stations", "rds_seen", "REAL"):
            self.db.execute("UPDATE stations SET rds_seen=last_seen WHERE pi IS NOT NULL")
        add("messages", "confirmed", "INTEGER NOT NULL DEFAULT 0")
        if add("stations", "partial_name", "TEXT"):
            # Раньше названия принимались с первого раза, поэтому ждут подтверждения.
            self.db.execute("UPDATE stations SET partial_name=name, name=NULL")

    def _import_songs(self) -> None:
        """Переносит песни из истории прежних версий."""
        with self.db:
            self.db.execute("BEGIN")
            for r in self._all("SELECT * FROM messages WHERE kind='track' AND confirmed=1 ORDER BY ts"):
                self.add_play(r["khz"], Event("track", r["text"], r["artist"], r["title"]), r["ts"])

    def close(self) -> None:
        self.db.close()

    def _all(self, sql: str, args: tuple | list = ()) -> list[dict[str, Any]]:
        return [dict(r) for r in self.db.execute(sql, args)]

    def add_run(self, job: str, origin: str) -> int:
        cursor = self.db.execute(
            "INSERT INTO runs (job, origin, status, queued) VALUES (?,?,'queued',?)", (job, origin, time.time())
        )
        return int(cursor.lastrowid or 0)

    def update_run(self, run_id: int, status: str, error: str | None = None) -> None:
        now = time.time()
        if status == "running":
            self.db.execute("UPDATE runs SET status=?, started=COALESCE(started,?) WHERE id=?", (status, now, run_id))
        elif status == "queued":
            self.db.execute("UPDATE runs SET status=? WHERE id=?", (status, run_id))
        else:
            self.db.execute("UPDATE runs SET status=?, finished=?, error=? WHERE id=?", (status, now, error, run_id))

    def save_scan(self, start_khz: int, end_khz: int, found: list[tuple[int, float]]) -> None:
        """Обновляет отметку «есть в эфире» только внутри просканированного участка."""
        now = time.time()
        with self.db:
            self.db.execute("BEGIN")
            self.db.execute("UPDATE stations SET in_last_scan=0 WHERE khz BETWEEN ? AND ?", (start_khz, end_khz))
            self.db.executemany(
                "INSERT INTO stations (khz, level, first_seen, last_seen, in_last_scan) VALUES (?,?,?,?,1) "
                "ON CONFLICT(khz) DO UPDATE SET level=excluded.level, last_seen=excluded.last_seen, in_last_scan=1",
                [(khz, level, now, now) for khz, level in found],
            )

    def saved_stations(self) -> list[int]:
        return [r["khz"] for r in self._all("SELECT khz FROM stations WHERE in_last_scan=1 ORDER BY khz")]

    def update_station(self, khz: int, pi: str | None, name: str | None, program: str | None) -> None:
        now = time.time()
        self.db.execute(
            "INSERT INTO stations (khz, pi, name, program, first_seen, last_seen, rds_seen) VALUES (?,?,?,?,?,?,?) "
            "ON CONFLICT(khz) DO UPDATE SET pi=COALESCE(excluded.pi,pi), name=COALESCE(excluded.name,name), "
            "program=COALESCE(excluded.program,program), last_seen=excluded.last_seen, "
            "rds_seen=excluded.rds_seen, silent=0",
            (khz, pi, name, program, now, now, now),
        )

    def mark_silent(self, khz: int) -> None:
        self.db.execute("UPDATE stations SET silent=silent+1, checked=? WHERE khz=?", (time.time(), khz))

    def known_stations(self) -> set[int]:
        """Станции, от которых недавно приходил RDS, даже если сканирование их не нашло."""
        return {r["khz"] for r in self._all(
            "SELECT khz FROM stations WHERE rds_seen>?", (time.time() - KNOWN_DAYS * 86400,))}

    def empty_stations(self) -> set[int]:
        """Частоты, где несколько обходов подряд не было RDS. Раз в неделю они проверяются снова."""
        now = time.time()
        return {r["khz"] for r in self._all(
            "SELECT khz FROM stations WHERE silent>=? AND checked>? AND COALESCE(rds_seen,0)<=?",
            (SILENT_LIMIT, now - RECHECK_DAYS * 86400, now - KNOWN_DAYS * 86400))}

    def update_quality(self, khz: int, quality: int) -> None:
        self.db.execute("UPDATE stations SET quality=? WHERE khz=?", (quality, khz))

    def update_partial(self, khz: int, name: str | None, text: str | None) -> None:
        """Обрывки, принятые вместо полных названия и текста."""
        self.db.execute("UPDATE stations SET partial_name=?, partial_text=? WHERE khz=?", (name, text, khz))

    def names(self, khz: int) -> dict[bytes, int]:
        return {r["name"]: r["shown"] for r in self._all("SELECT name, shown FROM names WHERE khz=?", (khz,))}

    def save_names(self, khz: int, names: dict[bytes, int]) -> None:
        # Давние показы постепенно теряют вес, иначе новое название не победило бы никогда.
        fade = max(1.0, sum(names.values()) / 2000)
        with self.db:
            self.db.execute("BEGIN")
            self.db.execute("DELETE FROM names WHERE khz=?", (khz,))
            self.db.executemany("INSERT INTO names VALUES (?,?,?)", [
                (khz, name, round(shown / fade)) for name, shown in names.items() if shown >= fade])

    def _similar_gains(self, window: list[int]) -> list[dict[str, Any]]:
        """Подборы для окон, где не меньше половины станций общие: сканирование находит их не одинаково."""
        def similar(row: dict[str, Any]) -> bool:
            known = {int(khz) for khz in row["stations"].split(",")}
            return 2 * len(known & set(window)) >= len(known | set(window))
        return [row for row in self._all("SELECT * FROM gains ORDER BY ts DESC") if similar(row)]

    def best_gain(self, window: list[int], max_age: float) -> str | None:
        return next((r["gain"] for r in self._similar_gains(window) if time.time() - r["ts"] < max_age), None)

    def save_gain(self, window: list[int], gain: str) -> None:
        for row in self._similar_gains(window):
            self.db.execute("DELETE FROM gains WHERE stations=?", (row["stations"],))
        self.db.execute("INSERT INTO gains VALUES (?,?,?)", (",".join(map(str, window)), gain, time.time()))

    def add_message(self, run_id: int, khz: int, event: Event) -> None:
        self.db.execute(
            "INSERT INTO messages (ts, run_id, khz, kind, text, artist, title, raw, confirmed) VALUES (?,?,?,?,?,?,?,?,?)",
            (time.time(), run_id, khz, event.kind, event.text, event.artist, event.title, event.raw, event.confirmed),
        )

    def add_play(self, khz: int, event: Event, now: float | None = None) -> None:
        """Отмечает, что песня звучит. Одно проигрывание может отмечаться много раз."""
        now = time.time() if now is None else now
        # Одну программу станция может передавать на нескольких частотах
        recent = self._all(
            "SELECT p.id, p.song_id, g.key, g.text, g.artist, g.title FROM plays p JOIN songs g ON g.id=p.song_id "
            "WHERE p.heard>? AND (p.khz=? OR p.khz IN (SELECT khz FROM stations WHERE pi="
            "(SELECT pi FROM stations WHERE khz=?))) ORDER BY p.heard DESC", (now - PLAY_GAP, khz, khz))
        key = song_key(event.text)
        play = next((p for p in recent if p["key"] == key), None)
        if play is None and event.title:
            # Исполнитель иногда приходит позже названия
            same = [p for p in recent if p["title"] and song_key(p["title"]) == song_key(event.title)]
            if event.artist is None:
                play = next(iter(same), None)
            elif play := next((p for p in same if p["artist"] is None), None):
                song = self._add_song(key, event)
                self.db.execute("UPDATE plays SET song_id=? WHERE id=?", (song, play["id"]))
                self.db.execute(
                    "DELETE FROM songs WHERE id=? AND id NOT IN (SELECT song_id FROM plays)", (play["song_id"],))
        if play:
            self.db.execute("UPDATE plays SET heard=? WHERE id=?", (now, play["id"]))
            if play["key"] == key and event.artist and not play["artist"]:
                self._add_song(key, event)
            return
        self.db.execute("INSERT INTO plays (song_id, khz, started, heard) VALUES (?,?,?,?)",
                        (self._add_song(key, event), khz, now, now))

    def _add_song(self, key: str, event: Event) -> int:
        """Добавляет песню или уточняет исполнителя у известной."""
        self.db.execute(
            "INSERT INTO songs (key, text, artist, title) VALUES (?,?,?,?) ON CONFLICT(key) DO UPDATE SET "
            "text=excluded.text, artist=excluded.artist, title=excluded.title "
            "WHERE songs.artist IS NULL AND excluded.artist IS NOT NULL",
            (key, event.text, event.artist, event.title))
        return int(self._all("SELECT id FROM songs WHERE key=?", (key,))[0]["id"])

    def songs(
        self, search: str = "", khz: int | None = None, order: str = "recent", limit: int = -1,
        days: int | None = None,
    ) -> list[dict[str, Any]]:
        """Песни и число проигрываний, при заданном days - только за последние дни."""
        where, args = ["1=1"], []
        for word in search.casefold().split():
            where.append("instr(fold(g.text), ?)")
            args.append(word)
        if khz is not None:
            where.append("p.khz=?")
            args.append(khz)
        if days is not None:
            where.append("p.started>?")
            args.append(time.time() - days * 86400)
        rows = self._all(
            "SELECT g.id, g.text, g.artist, g.title, COUNT(*) AS plays, "
            "(SELECT MIN(started) FROM plays WHERE song_id=g.id) AS first, "
            "MAX(p.started) AS last, GROUP_CONCAT(DISTINCT p.khz) AS khz "
            f"FROM plays p JOIN songs g ON g.id=p.song_id WHERE {' AND '.join(where)} "
            f"GROUP BY g.id ORDER BY {SONG_ORDER[order]}, g.id LIMIT ?", [*args, limit])
        for row in rows:
            row["khz"] = sorted(map(int, row["khz"].split(",")))
        return rows

    def song_plays(self, song: int, limit: int = 200) -> list[dict[str, Any]]:
        return self._all("SELECT khz, started FROM plays WHERE song_id=? ORDER BY started DESC LIMIT ?", (song, limit))

    def song_stations(self) -> list[dict[str, Any]]:
        return self._all("SELECT DISTINCT p.khz, s.name FROM plays p LEFT JOIN stations s ON s.khz=p.khz ORDER BY p.khz")

    def stations(self) -> list[dict[str, Any]]:
        return self._all(
            "SELECT s.*, (SELECT text FROM messages m WHERE m.khz=s.khz AND m.kind IN ('text','track','ticker') "
            "AND m.confirmed=1 ORDER BY m.kind='ticker', m.id DESC LIMIT 1) AS last_text FROM stations s ORDER BY khz"
        )

    def messages(
        self, khz: int | None = None, kinds: list[str] | None = None, before: int | None = None, limit: int = 100
    ) -> list[dict[str, Any]]:
        where, args = ["1=1"], []
        if khz is not None:
            where.append("m.khz=?")
            args.append(khz)
        if kinds:
            where.append(f"m.kind IN ({','.join('?' * len(kinds))})")
            args += kinds
        if before is not None:
            where.append("m.id<?")
            args.append(before)
        return self._all(
            "SELECT m.*, s.name AS station FROM messages m LEFT JOIN stations s ON s.khz=m.khz "
            f"WHERE {' AND '.join(where)} ORDER BY m.id DESC LIMIT ?",
            [*args, limit],
        )

    def runs(self, limit: int = 50) -> list[dict[str, Any]]:
        return self._all("SELECT * FROM runs ORDER BY id DESC LIMIT ?", (limit,))

    def purge(self, days: int) -> None:
        """Удаляет старую историю. Песни хранятся бессрочно."""
        border = time.time() - days * 86400
        self.db.execute("DELETE FROM messages WHERE ts<?", (border,))
        self.db.execute("DELETE FROM runs WHERE finished<?", (border,))
