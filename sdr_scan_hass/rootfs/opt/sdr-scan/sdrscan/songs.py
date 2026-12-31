"""Поиск песни в обычном радиотексте, когда станция не размечает её через RT+."""

from __future__ import annotations

import re

_ON_AIR = re.compile(
    r"\s*(?:on\s*air|now(?:\s+(?:playing|on\s*air))?|playing|сейчас(?:\s+(?:в\s+эфире|играет))?|τώρα(?:\s+παίζει)?)"
    r"\s*[:\-–][\s:\-–]*(.+)", re.IGNORECASE)
_NOT_A_SONG = re.compile(r"www\.|@|\.[a-z]{2,}\b|\d[.,]\d|\bsms\b", re.IGNORECASE)
_ADDRESS = re.compile(r"www\.|\.[a-z]{2,}$", re.IGNORECASE)


def _plain(text: str) -> str:
    return "".join(c for c in text.casefold() if c.isalnum())


def song_key(text: str) -> str:
    """Ключ песни: не зависит от регистра, знаков и порядка «исполнитель - название»."""
    parts = sorted(filter(None, map(_plain, re.split(r"\s+[-–]\s+", text))))
    return "|".join(parts) or text.casefold()


def find_song(text: str, station: str | None) -> str | None:
    """Песня из «On air: A - B» или «Название станции | A - B».

    Что из двух частей исполнитель, у разных станций по-разному, поэтому они не различаются.
    """
    if match := _ON_AIR.match(text):
        song = match[1]
    else:
        prefix, bar, song = text.partition("|")
        if not bar or not station or _plain(prefix) != _plain(station):
            return None
    song = " ".join(song.partition("|")[0].split())
    parts = re.split(r"\s[-–]\s", song)
    if len(parts) < 2 or _NOT_A_SONG.search(song) or any(sum(c.isalpha() for c in p) < 2 for p in parts):
        return None
    return song


def find_artist(text: str, title: str) -> str | None:
    """Исполнитель рядом с названием песни: «Радио | Песня - Исполнитель» или «Исполнитель - Песня»."""
    before, found, after = text.partition(title)
    if not found:
        return None
    match = re.match(r"\s+-\s+([^|]+)", after) or re.search(r"(?:^|\|)\s*([^|]+?)\s+-\s+$", before)
    artist = " ".join(match[1].split()) if match else ""
    # Вместо исполнителя там бывает адрес сайта.
    return artist if artist and not _ADDRESS.search(artist) else None
