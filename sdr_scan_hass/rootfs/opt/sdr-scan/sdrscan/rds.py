"""Превращает поток JSON от redsea в события: текст, трек, трафик, тип программы.

redsea декодирует текст по таблице RDS, но часть станций передаёт кириллицу в
cp1251, а греческий в cp1253. Поэтому байты собираются ещё и из сырых групп, и при необходимости
текст перекодируется.
"""

from __future__ import annotations

import math
import time
from collections import deque
from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class Event:
    kind: str  # text | track | name | traffic | program
    text: str
    artist: str | None = None
    title: str | None = None
    raw: str | None = None  # исходные байты в hex


# Частота букв в процентах: по ней русский текст в cp1251 отличается от греческого в cp1253.
_FREQUENCY = {
    "cp1251": dict(zip(
        "оеаинтсрвлкмдпуяыьгзбчйхжшюцщэфъё",
        (11, 8.5, 8, 7.4, 6.7, 6.3, 5.5, 4.7, 4.5, 4.4, 3.5, 3.2, 3, 2.8, 2.6, 2, 1.9, 1.7, 1.7, 1.6, 1.6, 1.4, 1.2,
         1, 0.9, 0.7, 0.6, 0.5, 0.4, 0.3, 0.3, 0.05, 0.05))),
    "cp1253": dict(zip(
        "αοιετνσςηυρκπμλωγδχθφβξζψάέήίόύώϊϋΐΰ",
        (10, 8, 7, 7, 8, 6.5, 5, 4, 4, 3.5, 4.2, 4, 4, 3.3, 3, 1.5, 1.8, 1.7, 1.2, 1.3, 0.8, 0.7, 0.4, 0.35, 0.15,
         2, 2, 1.3, 3, 2.2, 1, 0.8, 0.05, 0.02, 0.02, 0.01))),
}
_CODECS = tuple(_FREQUENCY)
CHARSETS = ("auto", "rds", *_CODECS)


def _score(data: bytes, codec: str) -> float:
    text, frequency = data.decode(codec, "replace"), _FREQUENCY[codec]
    score, previous = 0.0, " "
    for byte, char in zip(data, text):
        if byte >= 0x80:
            score += math.log(frequency.get(char.lower(), 0.005))
            # Заглавная сразу после строчной - признак неверной кодировки.
            if char.isupper() and previous.islower():
                score -= 3
        previous = char
    return score


def detect_codec(data: bytes) -> str | None:
    """Русский и греческий почти целиком состоят из старших байтов.

    В западных текстах по таблице RDS такие байты единичны, для них вернётся None.
    """
    high = sum(b >= 0x80 for b in data)
    letters = sum(b >= 0xC0 or b in b"\xa2\xa8\xb8\xb9\xba\xbc\xbe\xbf" for b in data)
    latin = sum(chr(b).isascii() and chr(b).isalpha() for b in data)
    if letters < 3 or letters < 0.9 * high or letters <= latin:
        return None
    return max(_CODECS, key=lambda codec: _score(data, codec))


class Meter:
    """Качество приёма: доля принятых блоков RDS за последние секунды.

    Потерянные блоки и потеря синхронизации, когда redsea молчит, снижают её одинаково.
    """

    BLOCKS_PER_SECOND = 1187.5 / 26
    WINDOW, WARMUP = 15.0, 1.5

    def __init__(self) -> None:
        self.started = time.monotonic()
        self._received: deque[tuple[float, int]] = deque()

    def feed(self, group: dict[str, Any]) -> None:
        blocks = str(group.get("raw_data") or "").split()
        self._received.append((time.monotonic(), sum("-" not in b for b in blocks)))

    def percent(self) -> int | None:
        """None, пока прошло слишком мало времени для оценки."""
        now = time.monotonic()
        while self._received and now - self._received[0][0] > self.WINDOW:
            self._received.popleft()
        span = min(now - self.started - self.WARMUP, self.WINDOW)
        if span < 1:
            return None
        return min(100, round(100 * sum(n for _, n in self._received) / (span * self.BLOCKS_PER_SECOND)))


class _Buffer:
    """Собирает строку из сегментов, помня, какие байты действительно приняты."""

    def __init__(self, size: int) -> None:
        self.cells: list[int | None] = [None] * size

    def put(self, position: int, word: int | None) -> None:
        if word is not None and position + 1 < len(self.cells):
            self.cells[position] = word >> 8
            self.cells[position + 1] = word & 0xFF

    def clear(self) -> None:
        self.cells = [None] * len(self.cells)

    def content(self) -> bytes | None:
        """Байты до терминатора 0x0D; None, если внутри есть пропуски."""
        result = bytearray()
        for cell in self.cells:
            if cell == 0x0D:
                break
            if cell is None:
                # Хвост может быть не передан вовсе, а дыра в середине - это потеря.
                if any(c is not None for c in self.cells[len(result):]):
                    return None
                break
            result.append(cell)
        return bytes(result).rstrip(b" \x00") or None

    def partial(self, codec: str | None) -> str:
        """То, что уже принято; недостающие символы показаны точками."""
        cells = self.cells[:self.cells.index(0x0D)] if 0x0D in self.cells else self.cells
        chars = []
        for cell in cells:
            char = "·" if cell is None else bytes([cell]).decode(codec or "ascii", "replace")
            chars.append(char if char.isprintable() else " ")
        text = "".join(chars).rstrip("· ")
        return text + "·" * (len(cells) - len(text)) if text and len(cells) <= 8 else text

    def known(self) -> bytes:
        return bytes(c for c in self.cells if c is not None)


class RdsParser:
    def __init__(self, charset: str = "auto") -> None:
        self.charset = charset
        self.pi: str | None = None
        self.ps: str | None = None
        self.program: str | None = None
        self.traffic = False
        self._station_codec: str | None = None
        self.restart()

    def restart(self) -> None:
        """Вызывается при повторной настройке на станцию: недособранное неактуально."""
        self._rt, self._ps, self._ab = _Buffer(64), _Buffer(8), None
        self._rt_plain = self._rt_fixed = ""

    def _collect_raw(self, raw: str) -> None:
        blocks = [None if "-" in b else int(b, 16) for b in raw.split()]
        if len(blocks) != 4 or blocks[1] is None:
            return
        _, b2, b3, b4 = blocks
        group, version_b = b2 >> 12, bool(b2 & 0x0800)
        if group == 0:
            self._ps.put((b2 & 3) * 2, b4)
        elif group == 2:
            ab = b2 & 0x10
            if self._ab is not None and ab != self._ab:
                self._rt.clear()
            self._ab = ab
            if version_b:
                self._rt.put((b2 & 15) * 2, b4)
            else:
                self._rt.put((b2 & 15) * 4, b3)
                self._rt.put((b2 & 15) * 4 + 2, b4)

    def _codec(self, data: bytes) -> str | None:
        if self.charset != "auto":
            return self.charset if self.charset in _CODECS else None
        codec = detect_codec(data)
        if codec is None:
            return None
        # Длинный текст определяется надёжно, а короткое название - по нему же.
        if sum(b >= 0x80 for b in data) >= 10:
            self._station_codec = codec
        return self._station_codec or codec

    def _decode(self, text: str, data: bytes | None) -> str:
        if data and (codec := self._codec(data)):
            text = data.decode(codec, errors="replace")
        return "".join(c if c.isprintable() else " " for c in text).rstrip()

    def partial(self) -> tuple[str, str]:
        """Название и текст, собранные к этому моменту, возможно, не полностью."""
        codec = self._codec(self._ps.known() + self._rt.known())
        return self._ps.partial(codec), self._rt.partial(codec)

    def _tag(self, data: str) -> str:
        """Метка RT+ приходит в кодировке RDS: берём то же место из исправленного текста."""
        if self._rt_fixed != self._rt_plain and len(self._rt_fixed) == len(self._rt_plain):
            at = self._rt_plain.find(data)
            if at >= 0:
                return self._rt_fixed[at:at + len(data)].strip()
        return data.strip()

    def feed(self, group: dict[str, Any]) -> list[Event]:
        events: list[Event] = []
        pi = group.get("pi")
        if pi and pi != self.pi:
            self.pi = pi
        if isinstance(group.get("raw_data"), str):
            self._collect_raw(group["raw_data"])

        if group.get("ps"):
            ps = self._decode(group["ps"], self._ps.content()).strip()
            if ps and ps != self.ps:
                self.ps = ps
                events.append(Event("name", ps))
        if group.get("prog_type") and group["prog_type"] != self.program:
            self.program = group["prog_type"]
            events.append(Event("program", self.program))
        if "ta" in group and bool(group["ta"]) != self.traffic:
            self.traffic = bool(group["ta"])
            if self.traffic:
                events.append(Event("traffic", "Дорожное объявление"))
        if group.get("radiotext"):
            data = self._rt.content()
            self._rt_plain = group["radiotext"].rstrip()
            self._rt_fixed = self._decode(self._rt_plain, data)
            if self._rt_fixed.strip():
                events.append(Event("text", self._rt_fixed.strip(), raw=data.hex() if data else None))
        plus = group.get("radiotext_plus")
        if isinstance(plus, dict) and plus.get("item_running"):
            tags = {t.get("content-type"): self._tag(t.get("data") or "") for t in plus.get("tags", [])}
            artist, title = tags.get("item.artist") or None, tags.get("item.title") or None
            if artist or title:
                text = " - ".join(x for x in (artist, title) if x)
                events.append(Event("track", text, artist, title))
        return events
