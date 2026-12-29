"""Превращает поток групп от sdr-core или redsea в события: текст, трек, трафик, тип программы.

При слабом сигнале исправление ошибок иногда даёт неверные данные, а redsea
повторяет однажды принятое название с каждым пакетом. Поэтому тексты собираются
здесь из сырых групп, и символ считается верным, когда дважды подряд пришёл
одинаковым. Кроме таблицы RDS поддерживаются cp1251 и cp1253: так часть станций
передаёт кириллицу и греческий.
"""

from __future__ import annotations

import math
import time
from collections import deque
from dataclasses import dataclass
from typing import Any

from .songs import find_artist, find_song
from .ticker import HOLD, Ticker


@dataclass(frozen=True)
class Event:
    kind: str  # text | track | ticker | name | traffic | program
    text: str
    artist: str | None = None
    title: str | None = None
    raw: str | None = None  # исходные байты в hex
    confirmed: bool = True  # False: возможны ошибки или пропуски


# Таблица символов RDS (IEC 62106), коды 0x80-0xFF. Нижняя половина почти совпадает с ASCII.
_RDS_HIGH = (
    'áàéèíìóòúùÑÇŞβ¡Ĳâäêëîïôöûüñçşǧıĳ'
    'ªα©‰Ǧěňőπ€£$←↑→↓º¹²³±İńűµ¿÷°¼½¾§'
    'ÁÀÉÈÍÌÓÒÚÙŘČŠŽÐĿÂÄÊËÎÏÔÖÛÜřčšžđŀ'
    'ÃÅÆŒŷÝÕØÞŊŔĆŚŹŦðãåæœŵýõøþŋŕćśźŧ '
)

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
SONG_DELAY = 60  # столько пакетов ждём разметку RT+: она точнее, чем разбор текста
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

    Потерянные блоки и потеря синхронизации, когда декодер молчит, снижают её одинаково.
    """

    BLOCKS_PER_SECOND = 1187.5 / 26
    WINDOW, WARMUP = 15.0, 1.5

    def __init__(self) -> None:
        self.started = time.monotonic()
        self._received: deque[tuple[float, int]] = deque()

    def feed(self, group: dict[str, Any]) -> None:
        blocks = str(group.get("raw_data") or "").split()
        self._received.append((time.monotonic(), sum("-" not in b for b in blocks)))

    def blocks(self) -> int:
        """Сколько блоков принято за последние секунды."""
        return sum(n for _, n in self._received)

    def percent(self) -> int | None:
        """None, пока прошло слишком мало времени для оценки."""
        now = time.monotonic()
        while self._received and now - self._received[0][0] > self.WINDOW:
            self._received.popleft()
        span = min(now - self.started - self.WARMUP, self.WINDOW)
        if span < 1:
            return None
        return min(100, round(100 * self.blocks() / (span * self.BLOCKS_PER_SECOND)))


def decode_bytes(data: bytes, codec: str | None) -> str:
    text = data.decode(codec, "replace") if codec else "".join(chr(b) if b < 0x80 else _RDS_HIGH[b - 0x80] for b in data)
    return "".join(c if c.isprintable() else " " for c in text)


class _Repeated:
    """Пропускает значение, только когда оно пришло подряд нужное число раз."""

    def __init__(self, times: int) -> None:
        self.times, self.value, self.count = times, None, 0

    def __call__(self, value: Any) -> bool:
        self.count = self.count + 1 if value == self.value else 1
        self.value = value
        return self.count >= self.times


class _Buffer:
    """Собирает строку из сегментов и отличает подтверждённые символы от принятых однажды."""

    # Столько раз сегменты должны пройти по кругу, чтобы хвост без терминатора считался пустым.
    CYCLES = 4

    def __init__(self, size: int, whole: bool = False) -> None:
        # whole: смена любого символа означает новую строку, и подтверждать нужно её всю.
        # Иначе у станций, меняющих название на ходу, склеиваются куски разных названий.
        self.size, self.whole = size, whole
        self.clear()

    def clear(self) -> None:
        self.latest: list[int | None] = [None] * self.size
        self.confirmed: list[int | None] = [None] * self.size
        self.seen: list[int | None] = [None] * self.size  # в каком проходе символ принят последний раз
        self.position, self.cycles = -1, 0

    def put(self, position: int, word: int | None) -> None:
        if position < self.position or (self.whole and position == self.position):
            self.cycles += 1
        self.position = position
        if word is None or position + 1 >= self.size:
            return
        cells = ((position, word >> 8), (position + 1, word & 0xFF))
        if self.whole and any(self.latest[index] not in (None, byte) for index, byte in cells):
            self.confirmed, self.seen = [None] * self.size, [None] * self.size
        for index, byte in cells:
            if self.latest[index] == byte and (self.seen[index] is not None or not self.whole):
                self.confirmed[index] = byte
            self.latest[index], self.seen[index] = byte, self.cycles

    def content(self, confirmed: bool = True) -> bytes | None:
        """Строка целиком или None, если она ещё не собрана или как раз меняется."""
        if self.whole and any(cycle is None or self.cycles - cycle > 1 for cycle in self.seen):
            return None  # часть символов могла остаться от прежней строки
        cells = self.confirmed if confirmed else self.latest
        result = bytearray()
        for index, cell in enumerate(cells):
            if cell is None:
                tail_is_empty = self.size > 8 and self.cycles >= self.CYCLES and not any(
                    c is not None for c in self.latest[index:])
                if tail_is_empty:
                    break
                return None
            if cell != self.latest[index]:
                return None
            if cell == 0x0D:
                break
            result.append(cell)
        return bytes(result).rstrip(b" \x00") or None

    def known(self) -> bytes:
        return bytes(c for c in self.latest if c is not None)

    def partial(self, codec: str | None) -> str:
        """То, что уже принято; недостающие символы показаны точками."""
        cells = self.latest[:self.latest.index(0x0D)] if 0x0D in self.latest else self.latest
        text = "".join("·" if c is None else decode_bytes(bytes([c]), codec) for c in cells)
        if not text.strip("· "):
            return ""
        # У названия длина известна, поэтому недостающий конец тоже виден.
        return text.rstrip() if self.size <= 8 else text.rstrip("· ")


class RdsParser:
    def __init__(self, charset: str = "auto", names: dict[bytes, int] | None = None) -> None:
        self.charset = charset
        self.pi: str | None = None
        self.ps: str | None = None
        self.program: str | None = None
        self.traffic = False
        self.ticker: str | None = None  # последняя собранная бегущая строка
        self._ticker = Ticker(names)
        self._name: bytes | None = None
        self._lines: list[bytes] = []
        self._tagged = False  # станция размечает песни сама
        self._station_codec: str | None = None
        self.restart()

    def restart(self) -> None:
        """Вызывается при повторной настройке на станцию: недособранное неактуально."""
        self._rt, self._ps = _Buffer(64), _Buffer(8, whole=True)
        self._ticker.interrupt()
        self._ab: int | None = None
        self._held: list[tuple[int, int | None]] = []
        self._text: bytes | None = None
        self._song: str | None = None
        self._song_wait = 0
        self._redsea_text = ""
        self._same_pi, self._same_program, self._same_traffic = _Repeated(3), _Repeated(3), _Repeated(3)

    def _collect(self, raw: str) -> None:
        blocks = [None if "-" in b else int(b, 16) for b in raw.split()]
        if len(blocks) != 4 or blocks[1] is None:
            return
        _, b2, b3, b4 = blocks
        group, version_b, segment = b2 >> 12, bool(b2 & 0x0800), b2 & 15
        if group == 0:
            self._ps.put((b2 & 3) * 2, b4)
            self._lines += self._ticker.segment(b2 & 3, b4)
            if b2 & 3 == 3:
                self._update_name()
        elif group == 2:
            words = [(segment * 2, b4)] if version_b else [(segment * 4, b3), (segment * 4 + 2, b4)]
            ab = b2 & 0x10
            if self._ab is None:
                self._ab = ab
            if ab == self._ab:
                self._held = []
            else:
                # Флаг сообщает о новом тексте, но мог и исказиться: ждём второго такого пакета.
                self._held += words
                if len({position for position, _ in self._held}) <= len(words):
                    return
                self._rt.clear()
                self._ab, words, self._held = ab, self._held, []
            for position, word in words:
                self._rt.put(position, word)

    def _update_name(self) -> None:
        """Выбирает постоянное название среди всего, что станция показывает на его месте."""
        ticker, name = self._ticker, self._ps.content()
        if name and ticker.hold < HOLD and ticker.shifting:
            name = None  # кадр прокрутки
        if name and not any(c.isalnum() for c in self._decode(name)):
            name = None  # «********» и подобные разделители
        hint = self._text or b""
        if name:
            self._lines += ticker.name(name, hint)
        if ticker.scrolling and self._name and ticker.passes[self._name] < HOLD:
            del ticker.passes[self._name]  # принято до того, как прокрутка стала заметна
            self._name, self.ps = None, ""
        if name or ticker.scrolling:
            self._name = ticker.station_name(self._name, hint) if ticker.dynamic else name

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

    def _decode(self, data: bytes) -> str:
        return decode_bytes(data, self._codec(data))

    def partial(self) -> tuple[str, str]:
        """Название и текст, собранные к этому моменту, возможно, не полностью."""
        codec = self._codec(self._ps.known() + self._rt.known())
        # При бегущей строке обрывок названия - случайный её кусок.
        name = "" if self._ticker.dynamic else self._ps.partial(codec)
        return name, self._rt.partial(codec)

    @property
    def names(self) -> dict[bytes, int]:
        """Показанные названия и сколько раз они встретились."""
        return dict(self._ticker.passes.most_common(30))

    @property
    def text(self) -> str:
        """Последний подтверждённый текст."""
        return self._decode(self._text).strip() if self._text else ""

    def unconfirmed_text(self) -> Event | None:
        """Текст, который дошёл целиком, но подтвердить его повтором не удалось."""
        data = None if self._text else self._rt.content(confirmed=False)
        text = self._decode(data).strip() if data else ""
        return Event("text", text, raw=data.hex(), confirmed=False) if data and text else None

    def finish(self) -> list[Event]:
        """Песня, для которой разметка так и не пришла."""
        song, self._song = self._song, None
        return [Event("track", song)] if song and not self._tagged else []

    def _marked(self, start: int, length: int) -> str | None:
        """Часть текста, на которую указывает метка RT+."""
        if not self._text or self._rt.content() != self._text:
            return None  # текст как раз меняется, метка может относиться к другому
        text, end = self._decode(self._text), start + length
        cuts_word = any(0 < at < len(text) and text[at - 1].isalnum() and text[at].isalnum() for at in (start, end))
        return None if cuts_word or end > len(text) else text[start:end].strip() or None

    def _tag(self, tag: dict[str, Any]) -> str | None:
        if "start" in tag:
            return self._marked(tag["start"], tag["length"])
        return self._find(tag["data"]) if tag.get("data") else None

    def _find(self, data: str) -> str | None:
        """Метка RT+ указывает место в тексте. Берём это место из подтверждённого текста."""
        if not self._text:
            return None
        plain, fixed, source = decode_bytes(self._text, None), self._decode(self._text), self._redsea_text
        at = source.find(data)
        same = sum(a == b for a, b in zip(plain, source))
        if at < 0 or len(source) != len(plain) or same < 0.8 * len(plain):
            return None  # у redsea ещё прежний или уже следующий текст
        return fixed[at:at + len(data)].strip() or None

    def feed(self, group: dict[str, Any]) -> list[Event]:
        events: list[Event] = []
        if group.get("pi") and self._same_pi(group["pi"]):
            self.pi = group["pi"]
        if isinstance(group.get("raw_data"), str):
            self._collect(group["raw_data"])

        if self._name:
            ps = self._decode(self._name).strip()
            if ps and ps != self.ps:
                self.ps = ps
                events.append(Event("name", ps))
        for line in self._lines:
            if text := self._decode(line).strip():
                self.ticker = text
                events.append(Event("ticker", text, raw=line.hex(), confirmed=self._ticker.reliable))
        self._lines = []
        program = group.get("prog_type")
        if program and self._same_program(program) and program != self.program:
            self.program = program
            events.append(Event("program", program))
        if "ta" in group and self._same_traffic(bool(group["ta"])) and bool(group["ta"]) != self.traffic:
            self.traffic = bool(group["ta"])
            if self.traffic:
                events.append(Event("traffic", "Дорожное объявление"))
        if group.get("radiotext"):
            self._redsea_text = group["radiotext"].rstrip()
        data = self._rt.content()
        # Повтор прежнего текста тоже событие: его отбросит или запишет настройка save.
        if data and (data != self._text or group.get("radiotext") or group.get("text_again")):
            self._text = data
            if text := self._decode(data).strip():
                events.append(Event("text", text, raw=data.hex()))
                if not self._tagged and not self._song and (song := find_song(text, self.ps)):
                    self._song, self._song_wait = song, SONG_DELAY
        plus = group.get("radiotext_plus")
        if isinstance(plus, dict) and plus.get("item_running"):
            tags = {t.get("content-type"): self._tag(t) for t in plus.get("tags", [])}
            artist, title = tags.get("item.artist"), tags.get("item.title")
            if title and not artist:
                artist = find_artist(self.text, title)
            if artist or title:
                text = " - ".join(x for x in (artist, title) if x)
                events.append(Event("track", text, artist, title))
                self._tagged = True
        if self._song:
            self._song_wait -= 1
            if self._tagged or self._song_wait <= 0:
                events += self.finish()
        return events
