"""Связывает конфигурацию, расписание и движок."""

from __future__ import annotations

import asyncio
import logging
import time
from collections import deque
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from .config import STARTUP, ConfigError, Job, load_jobs
from .engine import Engine, Station
from .store import Store

log = logging.getLogger(__name__)


class LogBuffer(logging.Handler):
    """Последние записи журнала для показа на странице."""

    def __init__(self, size: int = 500) -> None:
        super().__init__()
        self.records: deque[dict[str, Any]] = deque(maxlen=size)
        self._next = 1

    def emit(self, record: logging.LogRecord) -> None:
        self.records.append(
            {"id": self._next, "ts": record.created, "level": record.levelname, "text": record.getMessage()})
        self._next += 1


class App:
    def __init__(self, engine: Engine, store: Store, jobs_path: Path, history_days: int = 180) -> None:
        self.log_buffer = LogBuffer()
        self.engine, self.store = engine, store
        self.jobs_path, self.history_days = jobs_path, history_days
        self.jobs: dict[str, Job] = {}
        self.config_error: str | None = None

    def reload(self) -> bool:
        """Перечитывает jobs.yaml. При ошибке остаются прежние джобы."""
        try:
            self.jobs = load_jobs(self.jobs_path)
            self.config_error = None
            log.info("загружено джоб: %d", len(self.jobs))
        except ConfigError as e:
            self.config_error = str(e)
            log.error("jobs.yaml: %s", e)
        return self.config_error is None

    def fire(self, now: datetime) -> None:
        for job in self.jobs.values():
            if job.enabled and job.cron and job.cron.matches(now):
                self.engine.submit(job, "schedule")

    async def run_schedule(self) -> None:
        for job in self.jobs.values():
            if job.enabled and job.schedule == STARTUP:
                self.engine.submit(job, "startup")
        self.store.purge(self.history_days)
        minute = datetime.now().replace(second=0, microsecond=0)
        while True:
            now = datetime.now()
            await asyncio.sleep(max(0.05, 60 - now.second - now.microsecond / 1e6))
            current = datetime.now().replace(second=0, microsecond=0)
            if current == minute:
                continue
            # После короткой паузы навёрстываем пропущенные минуты, после долгой - нет.
            missed = minute + timedelta(minutes=1)
            if not timedelta(0) <= current - missed <= timedelta(minutes=5):
                missed = current
            while missed <= current:
                self.fire(missed)
                missed += timedelta(minutes=1)
            if current.date() != minute.date():
                self.store.purge(self.history_days)
            minute = current

    @staticmethod
    def _live(station: Station) -> dict[str, Any]:
        parser = station.parser
        name, text = parser.partial()
        return {
            "khz": station.khz, "quality": station.meter.percent(), "pi": parser.pi,
            "name": parser.ps or name, "program": parser.program, "text": text or parser.ticker,
        }

    def current(self) -> dict[str, Any] | None:
        """Что делает работающая джоба прямо сейчас."""
        run = self.engine.current
        if run is None:
            return None
        result: dict[str, Any] = {
            "job": run.job.name, "detail": run.detail, "started": run.started,
            "step": run.step, "steps": len(run.job.steps), "listening": None,
            "left": None if run.deadline is None else max(0, run.deadline - asyncio.get_running_loop().time()),
        }
        if now := run.listening:
            result["listening"] = {
                "number": now.number, "total": now.total,
                "left": None if now.until is None else max(0, now.until - time.time()),
                "stations": [self._live(station) for station in now.stations],
            }
        return result

    def job_list(self) -> list[dict[str, Any]]:
        now, result = datetime.now(), []
        for job in self.jobs.values():
            run = self.engine.active(job.name)
            upcoming = job.cron.next_after(now) if job.enabled and job.cron else None
            result.append({
                "name": job.name, "schedule": job.schedule, "enabled": job.enabled, "priority": job.priority,
                "duration": job.duration, "next": upcoming.timestamp() if upcoming else None,
                "state": "idle" if run is None else "running" if run is self.engine.current else "queued",
                "detail": run.detail if run else "",
            })
        return result
