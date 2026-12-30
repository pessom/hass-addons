"""Синтезирует сигнал FM-станции с RDS: то, что rtl_fm отдаёт в sdr-core."""

import math
from array import array

RATE = 171_000
OFFSETS = (0x0FC, 0x198, 0x168, 0x1B4)
PI = 0x7201


def _checkword(data: int) -> int:
    value = data << 10
    for bit in range(25, 9, -1):
        if value >> bit & 1:
            value ^= 0x5B9 << (bit - 10)
    return value & 0x3FF


def _bits(groups):
    for group in groups:
        for word, offset in zip(group, OFFSETS):
            block = word << 10 | (_checkword(word) ^ offset)
            yield from (block >> i & 1 for i in range(25, -1, -1))


def _word(data: bytes, at: int) -> int:
    return data[at] << 8 | data[at + 1]


def ps_groups(name: bytes, pty: int = 10):
    name = name.ljust(8)
    return [(PI, pty << 5 | 1 << 3 | i, 0xE0E0, _word(name, i * 2)) for i in range(4)]


def text_groups(text: bytes, pty: int = 10):
    text = text + b"\r" if len(text) < 64 else text
    text = text.ljust(-(-len(text) // 4) * 4)
    return [(PI, 2 << 12 | pty << 5 | i // 4, _word(text, i), _word(text, i + 2)) for i in range(0, len(text), 4)]


def rtplus_groups(tags, pty: int = 10):
    """Объявление RT+ в группе 11A и две метки (тип, начало, длина). 1 - название, 4 - исполнитель."""
    (t1, s1, l1), (t2, s2, l2) = tags
    bits = 1 << 3 | t1 >> 3
    b3 = (t1 & 7) << 13 | s1 << 7 | (l1 - 1) << 1 | t2 >> 5
    b4 = (t2 & 31) << 11 | s2 << 5 | (l2 - 1)
    return [(PI, 3 << 12 | pty << 5 | 11 << 1, 0, 0x4BD7), (PI, 11 << 12 | pty << 5 | bits, b3, b4)]


def modulate(groups) -> bytes:
    """Дифференциальное кодирование, бифаза и модуляция 57 кГц в 16-битный PCM."""
    per_bit = RATE * 2 // 2375  # 144 сэмпла на бит, 1187,5 бит/с
    pulse = [math.sin(2 * math.pi * i / per_bit) for i in range(per_bit)]
    carrier = [math.cos(2 * math.pi * i / 3) for i in range(3)]
    shape = [round(6000 * p * carrier[i % 3]) for i, p in enumerate(pulse)]
    symbols = (array("h", [-x for x in shape]), array("h", shape))
    out, state = array("h"), 0
    for bit in _bits(groups):
        state ^= bit
        out.extend(symbols[state])
    return out.tobytes()
