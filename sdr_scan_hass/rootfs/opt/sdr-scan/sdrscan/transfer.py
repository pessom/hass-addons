"""Перенос базы между установками аддона.

Загруженная база проверяется сразу, а заменяет текущую при следующем запуске:
открытую базу подменять нельзя.
"""

from __future__ import annotations

import logging
import sqlite3
from contextlib import closing
from pathlib import Path

from .store import Store

log = logging.getLogger(__name__)
_HEADER = b"SQLite format 3\0"


class TransferError(ValueError):
    """Файл не подходит, текст показывается на странице."""


def waiting_path(path: Path) -> Path:
    return path.with_name("import.db")


def previous_path(path: Path) -> Path:
    return path.with_name("previous.db")


def remove(path: Path) -> None:
    for suffix in ("", "-wal", "-shm", "-journal"):
        path.with_name(path.name + suffix).unlink(missing_ok=True)


def export(path: Path, target: Path) -> None:
    """Целостная копия базы, с которой продолжает работать приложение."""
    with closing(sqlite3.connect(path)) as db:
        db.execute("VACUUM INTO ?", (str(target),))


def _columns(db: sqlite3.Connection) -> set[tuple[str, str]]:
    return set(db.execute(
        "SELECT m.name, c.name FROM sqlite_master m JOIN pragma_table_info(m.name) c WHERE m.type='table'"))


def accept(path: Path, uploaded: Path) -> None:
    """Проверяет загруженный файл, дополняет базу прежней версии и оставляет её до перезапуска."""
    with uploaded.open("rb") as file:
        if file.read(len(_HEADER)) != _HEADER:
            raise TransferError("это не база SDR Scan")
    try:
        with closing(sqlite3.connect(uploaded)) as db:
            # В своей базе триггеров и представлений нет, а чужие выполнились бы при записи.
            if db.execute("SELECT 1 FROM sqlite_master WHERE type NOT IN ('table', 'index')").fetchone():
                raise TransferError("это не база SDR Scan")
            if db.execute("PRAGMA quick_check(1)").fetchone()[0] != "ok":
                raise TransferError("файл базы повреждён, скачайте его ещё раз")
            tables = {name for (name,) in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            if not {"runs", "stations", "messages"} <= tables:
                raise TransferError("это не база SDR Scan")
        with closing(Store(uploaded)) as store, closing(Store(":memory:")) as sample:
            if not _columns(sample.db) <= _columns(store.db):
                raise TransferError("эта база не подходит к установленной версии")
    except (sqlite3.Error, UnicodeError) as e:
        raise TransferError(f"базу не удалось прочитать: {e}") from e
    uploaded.replace(waiting_path(path))


def apply(path: Path) -> bool:
    """Подставляет принятую базу. Прежняя остаётся рядом до следующего переноса."""
    waiting = waiting_path(path)
    if not waiting.is_file():
        return False
    if path.is_file():
        try:
            with closing(sqlite3.connect(path)) as db:  # дописывает журнал WAL в сам файл
                db.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        except sqlite3.Error as e:
            log.warning("прежняя база не читается: %s", e)
        path.replace(previous_path(path))
    remove(path)  # журнал прежней базы не должен попасть в новую
    waiting.replace(path)
    log.info("загруженная база подключена, прежняя сохранена в %s", previous_path(path).name)
    return True
