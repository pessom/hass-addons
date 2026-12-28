"""Минимальный cron: пять полей, списки, диапазоны и шаги. Время местное."""

from __future__ import annotations

from datetime import datetime, timedelta

_FIELDS = (("минуты", 0, 59), ("часы", 0, 23), ("день", 1, 31), ("месяц", 1, 12), ("день недели", 0, 7))


def _parse_field(text: str, name: str, low: int, high: int) -> frozenset[int]:
    values: set[int] = set()
    for part in text.split(","):
        body, slash, step_text = part.partition("/")
        try:
            step = int(step_text) if slash else 1
            if body == "*":
                start, end = low, high
            elif "-" in body:
                start, end = (int(x) for x in body.split("-"))
            else:
                start = int(body)
                end = high if slash else start
        except ValueError:
            raise ValueError(f"cron: не удалось разобрать поле «{name}»: {text!r}") from None
        if step < 1 or not low <= start <= end <= high:
            raise ValueError(f"cron: поле «{name}» вне диапазона {low}-{high}: {text!r}")
        values.update(range(start, end + 1, step))
    return frozenset(values)


class Cron:
    def __init__(self, expression: str) -> None:
        parts = expression.split()
        if len(parts) != 5:
            raise ValueError(f"cron: нужно пять полей, получено {len(parts)}: {expression!r}")
        self.expression = expression
        self.minutes, self.hours, self.days, self.months, weekdays = (
            _parse_field(p, *f) for p, f in zip(parts, _FIELDS)
        )
        self.weekdays = frozenset(d % 7 for d in weekdays)  # и 0, и 7 означают воскресенье
        # Как в обычном cron: если заданы и день, и день недели, достаточно любого.
        self._either_day = not parts[2].startswith("*") and not parts[4].startswith("*")

    def _day_matches(self, t: datetime) -> bool:
        if t.month not in self.months:
            return False
        by_day = t.day in self.days
        by_weekday = t.isoweekday() % 7 in self.weekdays
        return (by_day or by_weekday) if self._either_day else (by_day and by_weekday)

    def matches(self, t: datetime) -> bool:
        return t.minute in self.minutes and t.hour in self.hours and self._day_matches(t)

    def next_after(self, t: datetime) -> datetime | None:
        """Ближайший запуск строго после t или None, если его нет в ближайшие 5 лет."""
        start = t.replace(second=0, microsecond=0) + timedelta(minutes=1)
        day = start.replace(hour=0, minute=0)
        for _ in range(366 * 5):
            if self._day_matches(day):
                for hour in sorted(self.hours):
                    for minute in sorted(self.minutes):
                        candidate = day.replace(hour=hour, minute=minute)
                        if candidate >= start:
                            return candidate
            day += timedelta(days=1)
        return None
