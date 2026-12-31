"""Раскладывает станции по окнам, которые приёмник захватывает целиком."""

from __future__ import annotations

from collections.abc import Sequence

SPAN_KHZ = 2000  # станции одного окна укладываются в такую полосу
MAX_STATIONS = 12  # ограничивает нагрузку на процессор
DC_GAP_KHZ = 250  # в центре окна у приёмника бывает помеха


def plan_windows(stations: Sequence[int]) -> list[list[int]]:
    windows: list[list[int]] = []
    for khz in sorted(set(stations)):
        if windows and khz - windows[-1][0] <= SPAN_KHZ and len(windows[-1]) < MAX_STATIONS:
            windows[-1].append(khz)
        else:
            windows.append([khz])
    return windows


def choose_center(window: Sequence[int]) -> int:
    """Центр окна: подальше от станций, но так, чтобы все они остались в полосе."""
    low, high = max(window) - SPAN_KHZ // 2, min(window) + SPAN_KHZ // 2
    middle = (min(window) + max(window)) / 2
    return max(
        range(low, high + 1, 10),
        key=lambda c: (min(DC_GAP_KHZ, *(abs(c - khz) for khz in window)), -abs(c - middle)),
    )
