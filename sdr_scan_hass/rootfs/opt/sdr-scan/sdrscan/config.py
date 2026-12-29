"""Чтение и проверка jobs.yaml. Частоты внутри приложения хранятся в целых кГц."""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

from .cron import Cron
from .rds import CHARSETS

MIN_KHZ, MAX_KHZ = 64_000, 108_500
STARTUP = "@startup"


class ConfigError(ValueError):
    pass


@dataclass(frozen=True)
class ScanStep:
    start_khz: int = 87_500
    end_khz: int = 108_000
    step_khz: int = 100
    threshold_db: float = 8.0
    integrate: float = 5.0
    gain: str | None = None  # None: усиление из настроек аддона


@dataclass(frozen=True)
class RdsStep:
    stations: str | tuple[int, ...] = "found"
    dwell: float = 30.0
    skip_silent: float = 10.0
    charset: str = "auto"
    gain: str | None = None


@dataclass(frozen=True)
class WatchStep:
    stations: str | tuple[int, ...] = "saved"
    dwell: float = 20.0
    charset: str = "auto"
    gain: str | None = None
    parallel: bool = False  # True: все станции обязаны поместиться в одно окно


@dataclass(frozen=True)
class RecordStep:
    stations: tuple[int, ...]
    duration: float = 60.0
    gain: str | None = None


Step = ScanStep | RdsStep | WatchStep | RecordStep


@dataclass(frozen=True)
class Job:
    name: str
    steps: tuple[Step, ...]
    schedule: str | None = None
    cron: Cron | None = None
    duration: float | None = None
    priority: int = 0
    save: str = "change"
    enabled: bool = True


_UNITS = {"s": 1, "m": 60, "h": 3600, "d": 86400}


def parse_duration(value: Any) -> float:
    """30, "30s", "5m", "1h30m" -> секунды."""
    if isinstance(value, bool):
        raise ConfigError(f"неверная длительность: {value!r}")
    if isinstance(value, (int, float)):
        seconds = float(value)
    else:
        text = str(value).replace(" ", "")
        if not re.fullmatch(r"(\d+(\.\d+)?[smhd])+", text):
            raise ConfigError(f"неверная длительность: {value!r}, пример: 30s, 5m, 1h30m")
        seconds = sum(float(n) * _UNITS[u] for n, _, u in re.findall(r"(\d+(\.\d+)?)([smhd])", text))
    if not 0 < seconds < float("inf"):
        raise ConfigError(f"длительность должна быть больше нуля: {value!r}")
    return seconds


def parse_mhz(value: Any) -> int:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ConfigError(f"частота должна быть числом в МГц: {value!r}")
    if not MIN_KHZ <= value * 1000 <= MAX_KHZ:
        raise ConfigError(f"частота {value} МГц вне FM-диапазона {MIN_KHZ / 1000}-{MAX_KHZ / 1000}")
    return round(value * 1000)


def _mapping(raw: Any, allowed: set[str], where: str) -> dict[str, Any]:
    raw = {} if raw is None else raw
    if not isinstance(raw, dict):
        raise ConfigError(f"{where}: ожидались параметры вида «ключ: значение»")
    unknown = {str(k) for k in raw} - allowed
    if unknown:
        raise ConfigError(f"{where}: неизвестные параметры: {', '.join(sorted(unknown))}")
    return raw


def _number(raw: dict[str, Any], key: str, default: float, low: float, high: float) -> float:
    value = raw.get(key, default)
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not low <= value <= high:
        raise ConfigError(f"{key}: нужно число от {low} до {high}, получено {value!r}")
    return value


def _stations(value: Any, allowed: tuple[str, ...]) -> str | tuple[int, ...]:
    if isinstance(value, str) and value in allowed:
        return value
    if isinstance(value, list) and value:
        return tuple(dict.fromkeys(parse_mhz(v) for v in value))
    raise ConfigError(f"stations: нужен список частот или одно из: {', '.join(allowed)}")


def _charset(value: Any) -> str:
    if value not in CHARSETS:
        raise ConfigError(f"charset: допустимо {', '.join(CHARSETS)}, получено {value!r}")
    return value


def _gain(raw: dict[str, Any], modes: tuple[str, ...] = ("auto", "best", "tune")) -> str | None:
    """best: подобранное для окна усиление, tune: подобрать заново."""
    value = raw.get("gain")
    if value is None or value in modes:
        return value
    return f"{_number(raw, 'gain', 0, 0, 50):g}"


def _parse_step(raw: Any) -> Step:
    if isinstance(raw, str):
        raw = {raw: None}
    if not isinstance(raw, dict) or len(raw) != 1:
        raise ConfigError("шаг должен иметь вид «- scan: {...}», «- rds: {...}», «- watch: {...}» или «- record: {...}»")
    kind, params = next(iter(raw.items()))
    if kind == "scan":
        p = _mapping(params, {"from", "to", "step_khz", "threshold_db", "integrate", "gain"}, "scan")
        start, end = parse_mhz(p.get("from", 87.5)), parse_mhz(p.get("to", 108.0))
        if start >= end:
            raise ConfigError("scan: from должно быть меньше to")
        integrate = parse_duration(p.get("integrate", 5))
        if integrate > 300:
            raise ConfigError("scan: integrate не больше 5m")
        return ScanStep(
            start, end,
            step_khz=int(_number(p, "step_khz", 100, 50, 200)),
            threshold_db=float(_number(p, "threshold_db", 8, 1, 60)),
            integrate=integrate,
            gain=_gain(p, ("auto",)),
        )
    if kind == "rds":
        p = _mapping(params, {"stations", "dwell", "skip_silent", "charset", "gain"}, "rds")
        return RdsStep(
            _stations(p.get("stations", "found"), ("found", "saved")),
            parse_duration(p.get("dwell", 30)),
            parse_duration(p.get("skip_silent", 10)),
            _charset(p.get("charset", "auto")),
            _gain(p),
        )
    if kind == "watch":
        p = _mapping(params, {"stations", "mode", "dwell", "charset", "gain"}, "watch")
        mode = p.get("mode", "rotate")
        if mode not in ("rotate", "parallel"):
            raise ConfigError(f"watch: mode может быть rotate или parallel, получено {mode!r}")
        return WatchStep(
            _stations(p.get("stations", "saved"), ("found", "saved")),
            parse_duration(p.get("dwell", 20)),
            _charset(p.get("charset", "auto")),
            _gain(p),
            mode == "parallel",
        )
    if kind == "record":
        p = _mapping(params, {"stations", "duration", "gain"}, "record")
        if not isinstance(p.get("stations"), list):
            raise ConfigError("record: stations - нужен список частот")
        duration = parse_duration(p.get("duration", 60))
        if duration > 300:
            raise ConfigError("record: duration не больше 5m, запись занимает 20 МБ в минуту на станцию")
        return RecordStep(_stations(p["stations"], ()), duration, _gain(p))
    raise ConfigError(f"неизвестный шаг: {kind!r}")


def _parse_job(raw: Any) -> Job:
    allowed = {"name", "schedule", "duration", "priority", "save", "enabled", "steps"}
    p = _mapping(raw, allowed, "джоба")
    name = p.get("name")
    if not isinstance(name, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", name):
        raise ConfigError(f"name: нужны латинские буквы, цифры, «_» или «-», получено {name!r}")
    steps_raw = p.get("steps")
    if not isinstance(steps_raw, list) or not steps_raw:
        raise ConfigError("steps: нужен хотя бы один шаг")
    steps = tuple(_parse_step(s) for s in steps_raw)
    seen_scan = False
    for i, step in enumerate(steps):
        if isinstance(step, ScanStep):
            seen_scan = True
        elif step.stations == "found" and not seen_scan:
            raise ConfigError("stations: found требует шага scan раньше в этой же джобе")
        if isinstance(step, WatchStep) and i != len(steps) - 1:
            raise ConfigError("watch должен быть последним шагом: он работает до конца джобы")
    schedule, cron = p.get("schedule"), None
    if schedule is not None and schedule != STARTUP:
        try:
            cron = Cron(str(schedule))
        except ValueError as e:
            raise ConfigError(str(e)) from None
    save = p.get("save", "change")
    if save not in ("change", "all", "none"):
        raise ConfigError(f"save: допустимо change, all или none, получено {save!r}")
    priority, enabled = p.get("priority", 0), p.get("enabled", True)
    if isinstance(priority, bool) or not isinstance(priority, int):
        raise ConfigError(f"priority: нужно целое число, получено {priority!r}")
    if not isinstance(enabled, bool):
        raise ConfigError(f"enabled: нужно true или false, получено {enabled!r}")
    duration = parse_duration(p["duration"]) if p.get("duration") is not None else None
    return Job(name, steps, schedule, cron, duration, priority, save, enabled)


def parse_jobs(text: str) -> dict[str, Job]:
    try:
        raw = yaml.safe_load(text)
    except yaml.YAMLError as e:
        raise ConfigError(f"ошибка YAML: {e}") from None
    top = _mapping(raw, {"jobs"}, "jobs.yaml")
    items = top.get("jobs") or []
    if not isinstance(items, list):
        raise ConfigError("jobs: нужен список")
    jobs: dict[str, Job] = {}
    for number, item in enumerate(items, 1):
        label = item.get("name", f"№{number}") if isinstance(item, dict) else f"№{number}"
        try:
            job = _parse_job(item)
        except ConfigError as e:
            raise ConfigError(f"джоба {label}: {e}") from None
        if job.name in jobs:
            raise ConfigError(f"джоба {job.name}: имя повторяется")
        jobs[job.name] = job
    return jobs


def load_jobs(path: Path) -> dict[str, Job]:
    try:
        return parse_jobs(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError) as e:
        raise ConfigError(f"не удалось прочитать {path}: {e}") from None
