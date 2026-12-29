"""Бегущая строка: длинный текст, который станция прокручивает через 8 символов названия.

Бывает двух видов: по словам («ACTIVE», «107,4») и по буквам, когда каждый кадр
сдвинут относительно прежнего. Строка считается собранной, когда пошла по кругу
или когда прокрутка дошла до конца без потерь.
"""

from __future__ import annotations

from collections import Counter, deque

SIZE = 8
MAX_SHIFT = 4  # при большем сдвиге общей части мало, и совпадение может быть случайным
MIN_SHIFTS = 4  # столько сдвигов подряд отличают прокрутку от смены слов
SAMPLE = 16  # по повтору такого куска видно, что строка пошла по кругу
MIN_LENGTH = 12
MAX_WORDS = 32
SHORT_HOLD = 40  # если слова в среднем держатся меньше проходов, это бегущая строка, а не смена названия
HOLD = 5  # столько проходов подряд держится настоящее название, а не кадр прокрутки


def _clean(data: bytes) -> bytes:
    return b" ".join(data.split())


def _rotation(cycle: bytes) -> bytes:
    """Одинаковый вид кольца, с какого бы места ни начался приём."""
    text = _clean(cycle)
    if cycle[:1].isspace() or cycle[-1:].isspace():
        text += b" "
    return min(text[i:] + text[:i] for i in range(len(text)))


def _from_start(cycle: bytes) -> bytes:
    """Начинает кольцо после самого длинного промежутка: обычно он стоит между повторами."""
    doubled, best, at, run = cycle * 2, 0, 0, 0
    for i, byte in enumerate(doubled):
        if byte == 0x20:
            run += 1
        else:
            if run > best and i >= run:
                best, at = run, i % len(cycle)
            run = 0
    return _clean(cycle[at:] + cycle[:at])


class Ticker:
    def __init__(self, names: dict[bytes, int] | None = None) -> None:
        # Сколько проходов показано каждое название, вместе с прошлыми запусками.
        self.passes: Counter[bytes] = Counter(names or {})
        self.known: set[bytes | tuple[bytes, ...]] = set()
        self.scrolling, self.changing = False, len(self.passes) >= 3
        self._previous: bytes | None = None
        self._shown, self._changes, self._settled = 0, 0, False
        self._complete: deque[bool] = deque(maxlen=40)  # какие проходы приняты целиком
        self.interrupt()

    def interrupt(self) -> None:
        """Приём прервался: продолжать прежнюю строку нельзя."""
        self._words: deque[bytes] = deque(maxlen=3 * MAX_WORDS)
        self._parts: list[int] | None = None
        self._start(None, clean=False)

    @property
    def dynamic(self) -> bool:
        return self.scrolling or self.changing

    @property
    def reliable(self) -> bool:
        """При больших потерях в строке может не хватать слова, хотя сами символы верны."""
        return sum(self._complete) >= 0.65 * len(self._complete)

    @property
    def shifting(self) -> bool:
        return self.scrolling or self._shifts > 0

    # --- прокрутка по буквам ---

    def _start(self, frame: bytes | None, clean: bool) -> None:
        self._line = bytearray(frame or b"")  # проверенная часть строки
        self._tail = b""  # последние символы: их ещё не подтвердил следующий кадр
        self._last, self._pending = frame, None
        self._shifts, self.hold = 0, 1
        self._clean, self._lost, self._emitted = clean, False, False
        self._skip = 0

    def segment(self, index: int, word: int | None) -> list[bytes]:
        """Два символа названия. Возвращает строки, собранные к этому моменту."""
        if index == 0 and word is not None:
            if self._parts:
                self._lost = True
                self._complete.append(False)
            self._parts = [word]
        elif self._parts is not None and word is not None and index == len(self._parts):
            self._parts.append(word)
        else:
            if self._parts:
                self._complete.append(False)
            self._parts, self._lost = None, True
            return []
        if len(self._parts) < SIZE // 2:
            return []
        frame = b"".join(w.to_bytes(2, "big") for w in self._parts)
        self._parts = None
        self._complete.append(True)
        return self._frame(frame)

    @staticmethod
    def _shift(old: bytes, new: bytes, loose: int = 0) -> int:
        """На сколько символов new сдвинут относительно old; loose символов в конце old ненадёжны."""
        for shift in range(1, MAX_SHIFT + 1 - loose):
            if old[shift:SIZE - loose] == new[:SIZE - shift - loose]:
                return shift
        return 0

    def _frame(self, frame: bytes) -> list[bytes]:
        if self._last is None:
            self._start(frame, clean=False)
            return []
        if frame == self._last:
            self._line += self._tail
            self._tail, self._pending = b"", None
            self.hold += 1
            return []
        shift = self._shift(self._last, frame) or (
            self._shift(self._last, frame, len(self._tail)) if self._tail else 0)
        if shift:
            if not self._shifts and self.hold < 2 and self._last[:shift].strip():
                self._clean = False  # начало строки показано лишь однажды, ошибку в нём не заметить
            end = SIZE - shift
            self._line += frame[end - len(self._tail):end]
            self._tail, self._last, self._pending = frame[end:], frame, None
            self._shifts += 1
            self.hold, self._lost = 1, False
            if self._shifts >= MIN_SHIFTS:
                self.scrolling = True
            return self._cycle(shift)
        if self._pending is None:
            self._pending = frame  # возможно, ошибка приёма: ждём следующий кадр
            return []
        pending = self._pending
        if frame != pending and not self._shift(pending, frame):
            self._pending = frame
            return []
        result, clean = self._finish(), not self._lost
        self._start(pending, clean)
        return result + self._frame(frame)

    def _cycle(self, shift: int) -> list[bytes]:
        line, self._skip = self._line, self._skip - shift
        del line[:-1024]
        sample = bytes(line[-SAMPLE:])
        if self._shifts < MIN_SHIFTS or self._skip > 0 or len(set(sample) - {0x20}) < 5:
            return []
        at = line.rfind(sample, 0, len(line) - MIN_LENGTH)
        if at < 0:
            return []
        cycle = bytes(line[at + SAMPLE:])
        self._emitted, self._skip = True, len(cycle)
        return self._new(_rotation(cycle), _from_start(cycle))

    def _finish(self) -> list[bytes]:
        """Прокрутка сменилась другим текстом. Отрывки, где были потери, не нужны."""
        text = _clean(bytes(self._line))
        whole = self._clean and not self._lost and not self._emitted and not self._tail.strip()
        if not whole or self._shifts < MIN_SHIFTS or len(text) < MIN_LENGTH:
            return []
        return self._new(text, text)

    def _new(self, key: bytes | tuple[bytes, ...], text: bytes) -> list[bytes]:
        if key in self.known:
            return []
        if len(self.known) > 1000:
            self.known.clear()
        if self.reliable:
            self.known.add(key)
        return [text]

    # --- смена слов ---

    def name(self, name: bytes, hint: bytes = b"") -> list[bytes]:
        """Подтверждённое название. Возвращает строку, если названия пошли по кругу.

        hint - радиотекст станции: он часто начинается с её названия.
        """
        self.passes[name] += 1
        self._shown += 1
        if name != self._previous:
            # Счёт не сбрасывается, когда приём прерывался, например на время подбора усиления.
            self._previous, self._changes = name, self._changes + 1
            if self._changes >= 2 and self._shown < SHORT_HOLD * self._changes:
                self.changing = True
        if len(self.passes) > 500:
            self.passes = Counter(dict(self.passes.most_common(100)))
        words = self._words
        if words and words[-1] == name:
            return []
        words.append(name)
        history = list(words)
        for size in range(2, MAX_WORDS + 1):
            # Пропущенное слово легко принять за короткий круг, поэтому ему нужен третий повтор
            # и в нём должны быть все слова, которые недавно встречались не раз.
            times = 3 if size < 8 else 2
            if len(history) < size * times:
                break
            circle = history[-size:]
            if history[-size * times:] == circle * times:
                recent = Counter(history[-2 * size * times:])
                if any(count > 1 and word not in circle for word, count in recent.items()):
                    break
                if self._repeats_inside(circle):
                    break
                turns = [tuple(circle[i:] + circle[:i]) for i in range(size)]
                first = max(turns, key=lambda turn: self._weight(turn[0], hint))
                return self._new(min(turns), _clean(b"".join(word.ljust(SIZE) for word in first)))
        return []

    def _repeats_inside(self, circle: list[bytes]) -> bool:
        """Несколько коротких кругов с пропущенным словом выглядят как один длинный."""
        size, line = len(circle), tuple(circle * 2)
        for start in range(size):
            for part in range(2, size):
                piece = line[start:start + part]
                if 2 * part <= size and piece == line[start + part:start + 2 * part]:
                    return True
                if min(piece[i:] + piece[:i] for i in range(part)) in self.known:
                    return True
        return False

    def _weight(self, name: bytes, hint: bytes) -> float:
        """Постоянное название показывают чаще остальных, обычно заглавными буквами и без цифр."""
        weight = self.passes[name] * (0.5 if any(0x30 <= byte <= 0x39 for byte in name) else 1.0)
        return weight * (1.5 if name.isupper() else 1) * (2 if hint.lstrip().startswith(name.strip()) else 1)

    def station_name(self, current: bytes | None, hint: bytes = b"") -> bytes | None:
        """Самое частое название; прежнее сохраняется, пока новое не стало заметно чаще."""
        if not self.passes:
            return None
        best = max(self.passes, key=lambda name: self._weight(name, hint))
        # До того как бегущая строка замечена, названием считалось последнее слово.
        settled, self._settled = self._settled, True
        if settled and current in self.passes and self._weight(best, hint) <= 1.5 * self._weight(current, hint):
            return current
        return best
