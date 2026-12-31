"""Очередь джоб с приоритетами и выполнение шагов. Приёмник один, значит и джоба одна."""

from __future__ import annotations

import asyncio
import logging
import shutil
import time
import wave
from collections.abc import Sequence
from contextlib import aclosing
from dataclasses import dataclass, field
from pathlib import Path

from .config import Job, RdsStep, RecordStep, ScanStep, WatchStep
from .rds import Event, Meter, RdsParser
from .receiver import MPX_RATE, Receiver, ReceiverError, ReceiverStalled
from .songs import find_song
from .spectrum import find_stations
from .store import Store

log = logging.getLogger(__name__)

REPEAT_SECONDS = 600.0  # тот же текст позже этого срока считается новым появлением
RETRY_MAX_SECONDS = 300.0
QUALITY_SAVE_SECONDS = 10.0
PLAY_SAVE_SECONDS = 30.0  # как часто отмечать, что песня ещё звучит
GAIN_MAX_AGE = 7 * 86400.0  # через неделю усиление подбирается заново
SCAN_GAIN = "30"  # для сканирования при gain: best; на автоусилении приёмник перегружается
GAIN_MIN_BLOCKS = 10  # меньше бывает и от шума
KINDS = {"text": "текст", "track": "песня", "ticker": "бегущая строка", "name": "название", "traffic": "трафик", "program": "тип программы"}


def _gain_note(gain: str | None) -> str:
    return "" if gain is None else ", усиление авто" if gain == "auto" else f", усиление {gain} дБ"


def _window_name(window: Sequence[int]) -> str:
    if len(window) == 1:
        return f"{window[0] / 1000:.1f} МГц"
    return f"{window[0] / 1000:.1f}-{window[-1] / 1000:.1f} МГц, станций: {len(window)}"


def _failure_note(error: ReceiverError, failures: int) -> str:
    if not isinstance(error, ReceiverStalled):
        return str(error)
    # Первый раз сброс ещё может помочь
    return "приёмник завис" if failures == 1 else "приёмник завис, выньте его из USB и вставьте обратно"


class JobError(RuntimeError):
    pass


class Station:
    """Приём одной станции: разбор RDS и качество."""

    def __init__(self, khz: int, charset: str, names: dict[bytes, int] | None = None) -> None:
        self.khz, self.parser, self.meter = khz, RdsParser(charset, names), Meter()
        self.saved: tuple[str | None, ...] = ()

    def restart(self) -> None:
        self.parser.restart()
        self.meter = Meter()


@dataclass
class Listening:
    """Что принимается сейчас, для показа на странице."""

    stations: list[Station]
    number: int
    total: int
    until: float | None  # время Unix; None - слушаем без ограничения


@dataclass(eq=False)
class Run:
    id: int
    job: Job
    origin: str
    detail: str = ""
    deadline: float | None = None  # по часам цикла событий; отсчёт от первого старта
    task: asyncio.Task[None] | None = None
    cancel_reason: str | None = None  # stopped | preempted | interrupted
    found: list[int] = field(default_factory=list)
    scanned: list[tuple[int, int]] = field(default_factory=list)  # просканированные участки
    started: float | None = None
    step: int = 0
    listening: Listening | None = None

    def cancel(self, reason: str) -> None:
        # Повторная отмена могла бы прервать освобождение приёмника.
        if self.cancel_reason is None:
            self.cancel_reason = reason
            if self.task:
                self.task.cancel()
        elif self.cancel_reason == "preempted":
            self.cancel_reason = reason


class Recorder:
    """Решает, какие события попадут в историю."""

    def __init__(self, store: Store, run: Run) -> None:
        self.store, self.run = store, run
        self.seen: dict[tuple[int, str, str], float] = {}
        self.playing: dict[int, tuple[str, float]] = {}  # станция: песня и когда она отмечена

    def record(self, khz: int, event: Event) -> None:
        mode = self.run.job.save
        now, key = time.monotonic(), (khz, event.kind, event.text)
        if event.kind == "track" and event.confirmed and mode != "none":
            song, noted = self.playing.get(khz, ("", 0.0))
            if song != event.text or now - noted >= PLAY_SAVE_SECONDS:
                self.playing[khz] = event.text, now
                self.store.add_play(khz, event)
        last = self.seen.get(key)
        self.seen[key] = now
        if len(self.seen) > 5000:
            self.seen = {k: t for k, t in self.seen.items() if now - t < REPEAT_SECONDS}
        # Программа и трафик приходят только при смене, их повтор всегда осмыслен.
        repeats = event.kind in ("text", "track", "ticker", "name")
        if mode != "all" and repeats and last is not None and now - last < REPEAT_SECONDS:
            return
        log.info(
            "%.1f МГц, %s%s: %s", khz / 1000, KINDS[event.kind], "" if event.confirmed else " (не подтверждён)", event.text
        )
        if mode != "none":
            self.store.add_message(self.run.id, khz, event)


class Engine:
    def __init__(self, receiver: Receiver, store: Store, records: Path | None = None) -> None:
        self.receiver, self.store, self.records = receiver, store, records
        self.queue: list[Run] = []
        self.current: Run | None = None
        self.retry_delay = 10.0
        self.trial_seconds = 8.0
        self._wake = asyncio.Event()

    def active(self, name: str) -> Run | None:
        return next((r for r in [self.current, *self.queue] if r and r.job.name == name), None)

    def submit(self, job: Job, origin: str) -> Run | None:
        """Ставит джобу в очередь. Если она уже там или работает, возвращает None."""
        if self.active(job.name):
            log.info("джоба %s уже в очереди или работает, запуск пропущен", job.name)
            return None
        run = Run(self.store.add_run(job.name, origin), job, origin)
        self.queue.append(run)
        if self.current and job.priority > self.current.job.priority:
            log.info("джоба %s прерывает %s", job.name, self.current.job.name)
            self.current.cancel("preempted")
        self._wake.set()
        return run

    def stop(self, name: str) -> bool:
        run = self.active(name)
        if run is None:
            return False
        if run in self.queue:
            self.queue.remove(run)
            self.store.update_run(run.id, "stopped")
        else:
            run.cancel("stopped")
        return True

    async def run_forever(self) -> None:
        try:
            while True:
                while not self.queue:
                    self._wake.clear()
                    await self._wake.wait()
                run = max(self.queue, key=lambda r: (r.job.priority, -r.id))
                self.queue.remove(run)
                await self._run(run)
        finally:
            if self.current and self.current.task:
                self.current.cancel("interrupted")
                await asyncio.gather(self.current.task, return_exceptions=True)

    async def _run(self, run: Run) -> None:
        loop = asyncio.get_running_loop()
        if run.deadline is None and run.job.duration:
            run.deadline = loop.time() + run.job.duration
        elif run.deadline is not None and loop.time() >= run.deadline:
            self.store.update_run(run.id, "done")
            return
        run.cancel_reason, run.found, run.scanned, run.detail, run.started = None, [], [], "", time.time()
        self.store.update_run(run.id, "running")
        log.info("джоба %s: старт (%s)", run.job.name, run.origin)
        self.current = run
        run.task = asyncio.create_task(self._execute(run))
        await asyncio.wait({run.task})
        self.current = None

        status, error = "done", None
        if run.task.cancelled():
            status = run.cancel_reason or "interrupted"
        elif exception := run.task.exception():
            status, error = "failed", str(exception) or type(exception).__name__
            expected = isinstance(exception, (JobError, ReceiverError))
            log.error("джоба %s: %s", run.job.name, error, exc_info=None if expected else exception)
            if isinstance(exception, ReceiverStalled):
                await self.receiver.recover()  # чтобы следующая джоба могла работать
        run.task, run.detail, run.listening = None, "", None
        if status == "preempted":
            # Вернётся в очередь и начнётся заново, срок duration при этом не продлевается.
            self.queue.append(run)
            status = "queued"
        self.store.update_run(run.id, status, error)
        log.info("джоба %s: %s", run.job.name, status)

    async def _execute(self, run: Run) -> None:
        recorder = Recorder(self.store, run)
        try:
            async with asyncio.timeout_at(run.deadline) as limit:
                for run.step, step in enumerate(run.job.steps, 1):
                    if isinstance(step, ScanStep):
                        await self._scan(run, step)
                    elif isinstance(step, RdsStep):
                        await self._survey(run, step, recorder)
                    elif isinstance(step, RecordStep):
                        await self._record(run, step, recorder)
                    else:
                        await self._watch(run, step, recorder)
        except TimeoutError:
            if not limit.expired():
                raise
            # Истёк duration - это штатное завершение.

    def _resolve(self, run: Run, stations: str | tuple[int, ...]) -> list[int]:
        if not isinstance(stations, str):
            return list(stations)
        known = self.store.known_stations()
        if stations == "found":
            scan = set(run.found)
            known = {khz for khz in known if any(start <= khz <= end for start, end in run.scanned)}
        else:
            scan = set(self.store.saved_stations())
        if not scan | known:
            raise JobError("список станций пуст: сканирование ничего не нашло или ещё не выполнялось")
        if missed := sorted(known - scan):
            log.info("добавлены известные станции: %s", ", ".join(f"{khz / 1000:.1f}" for khz in missed))
        empty = (scan & self.store.empty_stations()) - known
        if empty and scan | known != empty:
            log.info("пропущены частоты, где давно нет RDS: %d", len(empty))
            scan -= empty
        return sorted(scan | known)

    async def _scan(self, run: Run, step: ScanStep) -> None:
        gain = step.gain or (SCAN_GAIN if self.receiver.gain == "best" else None)
        run.detail = f"сканирование {step.start_khz / 1000:.1f}-{step.end_khz / 1000:.1f} МГц{_gain_note(gain)}"
        log.info("джоба %s: %s", run.job.name, run.detail)
        spectrum = await self.receiver.spectrum(step.start_khz, step.end_khz, step.integrate, gain)
        found = find_stations(spectrum, step.start_khz, step.end_khz, step.step_khz, step.threshold_db)
        run.found = [khz for khz, _ in found]
        run.scanned.append((step.start_khz, step.end_khz))
        log.info("найдено станций: %d (%s)", len(found), ", ".join(f"{khz / 1000:.1f}" for khz in run.found))
        if run.job.save != "none":
            self.store.save_scan(step.start_khz, step.end_khz, found)

    async def _listen(
        self, run: Run, stations: list[Station], recorder: Recorder, gain: str | None, number: int, total: int,
        dwell: float | None, skip_silent: float | None = None,
    ) -> None:
        """Слушает станции окна dwell секунд. Если RDS нет ни у одной, уходит через skip_silent."""
        for station in stations:
            station.restart()
        run.listening = Listening(stations, number, total, time.time() + dwell if dwell else None)
        try:
            await self._receive(run, stations, recorder, gain, dwell, skip_silent)
            for station in stations:
                for event in station.parser.finish():
                    recorder.record(station.khz, event)
        finally:
            run.listening = None
            self._save_quality(run, stations)

    async def _choose_gain(
        self, run: Run, stations: list[Station], recorder: Recorder, gain: str | None, number: int, total: int
    ) -> str | None:
        """Для best и tune возвращает усиление, при котором станции окна вместе принимаются лучше всего."""
        mode = gain or self.receiver.gain
        if mode not in ("best", "tune"):
            return gain
        window = [station.khz for station in stations]
        if mode == "best" and (known := self.store.best_gain(window, GAIN_MAX_AGE)):
            return known
        name, blocks = _window_name(window), {}

        async def attempt(value: int) -> None:
            run.detail = f"подбор усиления {name} ({number}/{total}): {value} дБ"
            await self._listen(run, stations, recorder, str(value), number, total, self.trial_seconds)
            blocks[value] = sum(station.meter.blocks() for station in stations)

        # При равенстве побеждает первое, поэтому начинаем с середины.
        for value in (30, 20, 40):
            await attempt(value)
        if max(blocks.values()) >= GAIN_MIN_BLOCKS:
            best = max(blocks, key=blocks.__getitem__)
            neighbour = max((v for v in blocks if abs(v - best) == 10), key=blocks.__getitem__)
            await attempt((best + neighbour) // 2)
            best = max(blocks, key=blocks.__getitem__)
            # Лучшее значение на краю: продолжаем в ту же сторону, пока становится лучше.
            for value in {20: (15, 10), 40: (45, 49)}.get(best, ()):
                await attempt(value)
                if blocks[value] <= blocks[best]:
                    break
                best = value
        else:
            best = 30
        log.info("%s: выбрано усиление %d дБ, принято блоков RDS: %s", name, best, ", ".join(
            f"{value} дБ - {count}" for value, count in sorted(blocks.items())))
        self.store.save_gain(window, str(best))
        return str(best)

    def _save_quality(self, run: Run, stations: list[Station]) -> None:
        if run.job.save == "none":
            return
        for station in stations:
            if (quality := station.meter.percent()) is not None:
                self.store.update_quality(station.khz, quality)
            if station.parser.pi:
                name, text = station.parser.partial()
                self.store.update_partial(station.khz, name or None, text or None)
                self.store.save_names(station.khz, station.parser.names)

    async def _receive(
        self, run: Run, stations: list[Station], recorder: Recorder, gain: str | None,
        dwell: float | None, skip_silent: float | None,
    ) -> None:
        loop = asyncio.get_running_loop()
        by_khz = {station.khz: station for station in stations}
        end = loop.time() + dwell if dwell else None
        silent_end = loop.time() + skip_silent if skip_silent else None
        next_save = loop.time() + QUALITY_SAVE_SECONDS
        async with aclosing(self.receiver.rds(list(by_khz), gain)) as groups:
            while True:
                limits = [t for t in (end, silent_end) if t is not None]
                try:
                    async with asyncio.timeout_at(min(limits, default=None)) as limit:
                        khz, group = await anext(groups)
                except TimeoutError:
                    if not limit.expired():
                        raise
                    return
                silent_end = None
                station = by_khz[khz]
                station.meter.feed(group)
                if loop.time() >= next_save:
                    next_save = loop.time() + QUALITY_SAVE_SECONDS
                    self._save_quality(run, stations)
                parser = station.parser
                for event in parser.feed(group):
                    recorder.record(khz, event)
                state = (parser.pi, parser.ps, parser.program)
                if parser.pi and state != station.saved and run.job.save != "none":
                    station.saved = state
                    self.store.update_station(khz, *state)
                if end is not None and loop.time() >= end:
                    return

    async def _survey(self, run: Run, step: RdsStep, recorder: Recorder) -> None:
        windows = self.receiver.windows(self._resolve(run, step.stations))
        for number, window in enumerate(windows, 1):
            stations = [Station(khz, step.charset, self.store.names(khz)) for khz in window]
            gain = await self._choose_gain(run, stations, recorder, step.gain, number, len(windows))
            run.detail = f"RDS {_window_name(window)} ({number}/{len(windows)}){_gain_note(gain)}"
            log.info("%s: слушаю", run.detail)
            await self._listen(run, stations, recorder, gain, number, len(windows), step.dwell, step.skip_silent)
            silent = [s for s in stations if s.parser.pi is None]
            for station in stations:
                if station not in silent:
                    self._report(station, recorder)
                elif run.job.save != "none":
                    self.store.mark_silent(station.khz)
            if silent:
                log.info("RDS не обнаружен: %s", ", ".join(
                    f"{s.khz / 1000:.1f}" + (f" (качество {q}%)" if (q := s.meter.percent()) else "") for s in silent))

    @staticmethod
    def _report(station: Station, recorder: Recorder) -> None:
        parser, quality = station.parser, station.meter.percent()
        if event := parser.unconfirmed_text():
            recorder.record(station.khz, event)
            if song := find_song(event.text, parser.ps):
                recorder.record(station.khz, Event("track", song, confirmed=False))
        name, text = parser.partial()
        log.info(
            "%.1f МГц: качество RDS %s%%, код %s, название: %s, текст: %s",
            station.khz / 1000, "?" if quality is None else quality, parser.pi,
            parser.ps or (f"{name} (неточно)" if name else "нет"),
            parser.text or (f"{text} (неточно)" if text else "нет"),
        )

    async def _record(self, run: Run, step: RecordStep, recorder: Recorder) -> None:
        """Пишет демодулированный сигнал станций окна в WAV, по каналу на станцию."""
        if self.records is None:
            raise JobError("record: папка для записей не задана")
        self.records.mkdir(parents=True, exist_ok=True)
        windows = self.receiver.windows(step.stations)
        for number, window in enumerate(windows, 1):
            stations = [Station(khz, "auto") for khz in window]
            gain = await self._choose_gain(run, stations, recorder, step.gain, number, len(windows))
            run.detail = f"запись {_window_name(window)} ({number}/{len(windows)}){_gain_note(gain)}"
            log.info("%s", run.detail)
            left = round(step.duration * MPX_RATE) * 2 * len(window)
            if shutil.disk_usage(self.records).free < left + 500_000_000:
                raise JobError("record: на диске мало места")
            name = "_".join([time.strftime("%Y%m%d-%H%M%S"), *(f"{khz / 1000:g}" for khz in window)])
            path, part = self.records / f"{name}.wav", self.records / f"{name}.part"
            try:
                with part.open("wb") as raw, wave.open(raw, "wb") as output:
                    output.setnchannels(len(window))
                    output.setsampwidth(2)
                    output.setframerate(MPX_RATE)
                    async with aclosing(self.receiver.samples(window, gain)) as chunks:
                        async for chunk in chunks:
                            output.writeframesraw(chunk[:left])
                            left -= len(chunk)
                            if left <= 0:
                                break
                part.rename(path)
            finally:
                part.unlink(missing_ok=True)
            log.info("записан файл %s, %.0f МБ", path.name, path.stat().st_size / 1e6)

    async def _watch(self, run: Run, step: WatchStep, recorder: Recorder) -> None:
        windows = self.receiver.windows(self._resolve(run, step.stations))
        if step.parallel and len(windows) > 1:
            raise JobError(
                f"mode: parallel - станции не помещаются в одно окно, нужно {len(windows)}: "
                "оставьте станции в пределах 2 МГц или используйте mode: rotate"
            )
        groups = [[Station(khz, step.charset, self.store.names(khz)) for khz in window] for window in windows]
        dwell = step.dwell if len(windows) > 1 else None  # одно окно слушаем непрерывно
        loop = asyncio.get_running_loop()
        failures, gains = 0, {}
        log.info("слежение, окон: %d (%s)", len(windows), "; ".join(
            ", ".join(f"{khz / 1000:.1f}" for khz in window) for window in windows))
        while True:
            for number, stations in enumerate(groups, 1):
                started = loop.time()
                try:
                    if number not in gains:
                        gains[number] = await self._choose_gain(run, stations, recorder, step.gain, number, len(windows))
                    gain = gains[number]
                    run.detail = f"слежение {_window_name(windows[number - 1])}{_gain_note(gain)}"
                    await self._listen(run, stations, recorder, gain, number, len(windows), dwell)
                    if failures:
                        log.info("приём восстановлен")
                    failures = 0
                except ReceiverError as e:
                    # Долгая успешная работа перед сбоем обнуляет счётчик.
                    failures = 1 if loop.time() - started > 60 else failures + 1
                    delay = min(self.retry_delay * 2 ** min(failures - 1, 10), RETRY_MAX_SECONDS)
                    note = _failure_note(e, failures)
                    run.detail = f"сбой: {note}. Повтор через {delay:.0f} с"
                    # При долгом сбое не вытесняем из журнала всё остальное: примерно раз в час
                    if failures <= 6 or failures % 12 == 0:
                        log.warning("сбой приёмника (%d), повтор через %.0f с: %s", failures, delay, e)
                        if note != str(e):
                            log.warning("%s", note)
                    if isinstance(e, ReceiverStalled):
                        await self.receiver.recover()
                    await asyncio.sleep(delay)
