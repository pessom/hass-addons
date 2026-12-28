"""Разбор вывода rtl_power и поиск FM-станций в спектре."""

from __future__ import annotations

import math
from statistics import median

Spectrum = list[tuple[float, float]]  # (частота в кГц, мощность в дБ)


def parse_rtl_power(text: str) -> Spectrum:
    """Строки вида: дата, время, Гц_от, Гц_до, шаг, число_сэмплов, дБ, дБ, ..."""
    points: Spectrum = []
    for line in text.splitlines():
        cells = [c.strip() for c in line.split(",")]
        if len(cells) < 7:
            continue
        try:
            low, step = float(cells[2]), float(cells[4])
            values = [float(c) for c in cells[6:] if c]
        except ValueError:
            continue
        points += [((low + i * step) / 1000, v) for i, v in enumerate(values) if math.isfinite(v)]
    points.sort()
    return points


def find_stations(
    spectrum: Spectrum, start_khz: int, end_khz: int, step_khz: int = 100, threshold_db: float = 8.0
) -> list[tuple[int, float]]:
    """Возвращает (кГц, дБ над шумом) для локальных максимумов на сетке частот."""
    levels: dict[int, float] = {}
    for khz in range(start_khz, end_khz + 1, step_khz):
        # Медиана по ширине канала не реагирует на узкие помехи и выбросы.
        near = [db for f, db in spectrum if abs(f - khz) <= 60]
        if near:
            levels[khz] = median(near)
    if not levels:
        return []
    ordered = sorted(levels.values())
    noise = ordered[len(ordered) // 5]
    found = []
    for khz, level in levels.items():
        if level - noise < threshold_db:
            continue
        neighbours = [(levels[k], -k) for k in levels if k != khz and abs(k - khz) <= 150]
        if all((level, -khz) > n for n in neighbours):
            found.append((khz, round(level - noise, 1)))
    return found
