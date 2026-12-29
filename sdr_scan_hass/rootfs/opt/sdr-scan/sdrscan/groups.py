"""Разбор групп от sdr-core: тип программы, дорожные объявления и разметка песен RT+.

Поля называются так же, как у redsea, поэтому дальше источник не важен.
"""

from __future__ import annotations

from typing import Any

PROGRAMS = (
    "No PTY", "News", "Current affairs", "Information", "Sport", "Education", "Drama", "Culture",
    "Science", "Varied", "Pop music", "Rock music", "Easy listening", "Light classical", "Serious classical",
    "Other music", "Weather", "Finance", "Children's programmes", "Social affairs", "Religion", "Phone-in", "Travel",
    "Leisure", "Jazz music", "Country music", "National music", "Oldies music", "Folk music", "Documentary",
    "Alarm test", "Alarm",
)
RT_PLUS = 0x4BD7
TAGS = {1: "item.title", 4: "item.artist"}


class GroupDecoder:
    def __init__(self) -> None:
        self._plus: int | None = None  # тип группы, в которой станция передаёт RT+
        self._offered: int | None = None
        self._last: tuple[int, int, int] | None = None

    def __call__(self, group: dict[str, Any]) -> dict[str, Any]:
        blocks = [None if "-" in block else int(block, 16) for block in group["raw_data"].split()]
        if len(blocks) != 4 or blocks[1] is None:
            return group
        _, b2, b3, b4 = blocks
        kind = b2 >> 11
        group["prog_type"] = PROGRAMS[b2 >> 5 & 31]
        if kind >> 1 == 0:
            group["ta"] = bool(b2 & 16)
        elif kind >> 1 == 2:
            group["text_again"] = b2 & 15 == 0
        elif kind == 6 and b4 == RT_PLUS:  # 3A: где искать RT+
            # Одиночный пакет мог исказиться
            if self._offered == b2 & 31:
                self._plus = self._offered
            self._offered = b2 & 31
        elif kind == self._plus and b3 is not None and b4 is not None:
            current = (b2 & 31, b3, b4)
            if current == self._last:
                group["radiotext_plus"] = self._tags(*current)
            self._last = current
        return group

    @staticmethod
    def _tags(b2: int, b3: int, b4: int) -> dict[str, Any]:
        tags = [((b2 & 7) << 3 | b3 >> 13, b3 >> 7 & 63, (b3 >> 1 & 63) + 1),
                ((b3 & 1) << 5 | b4 >> 11, b4 >> 5 & 63, (b4 & 31) + 1)]
        return {"item_running": bool(b2 & 8), "tags": [
            {"content-type": TAGS[kind], "start": start, "length": length} for kind, start, length in tags if kind in TAGS]}
