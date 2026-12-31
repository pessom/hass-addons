"""Доступ к приёмнику через rtl_power, rtl_fm и sdr-core, а также его имитация."""

from __future__ import annotations

import asyncio
import json
import logging
import os
import random
import re
from collections import deque
from collections.abc import AsyncIterator, Sequence
from contextlib import suppress
from typing import Any, Protocol

from .groups import GroupDecoder
from .spectrum import Spectrum, parse_rtl_power
from .usb import reset_dongle
from .windows import choose_center, plan_windows

log = logging.getLogger(__name__)

WIDE_RATE = 2_394_000  # частота захвата для sdr-core
MPX_RATE = 171_000
SAMPLE_RATE = "171k"  # MPX_RATE для rtl_fm
STALL_SECONDS = 8.0
_CAUSE = re.compile(r"no supported|fail|error|busy|denied|unable", re.IGNORECASE)


class ReceiverError(RuntimeError):
    pass


class ReceiverStalled(ReceiverError):
    """Приёмник открылся, но не присылает данные."""


class Receiver(Protocol):
    gain: str  # усиление из настроек аддона

    async def spectrum(self, start_khz: int, end_khz: int, integrate: float, gain: str | None = None) -> Spectrum: ...

    def windows(self, stations: Sequence[int]) -> list[list[int]]:
        """Группы станций, которые можно принимать одновременно."""
        ...

    def rds(self, window: Sequence[int], gain: str | None = None) -> AsyncIterator[tuple[int, dict[str, Any]]]:
        """Пакеты RDS вместе с частотой станции."""
        ...

    def samples(self, window: Sequence[int], gain: str | None = None) -> AsyncIterator[bytes]:
        """Демодулированный сигнал станций вперемежку: s16le, 171 кГц."""
        ...

    async def recover(self) -> bool:
        """Пробует оживить зависший приёмник. Вызывается, когда он никем не занят."""
        ...


class _Process:
    """Дочерний процесс, который гарантированно завершается и помнит конец stderr."""

    def __init__(self, process: asyncio.subprocess.Process, name: str) -> None:
        self.process, self.name = process, name
        self.tail: deque[str] = deque(maxlen=40)
        self._stderr = asyncio.create_task(self._read_stderr())

    @classmethod
    async def start(
        cls, *args: str, stdin: int = asyncio.subprocess.DEVNULL, stdout: int = asyncio.subprocess.PIPE
    ) -> _Process:
        log.debug("запуск: %s", " ".join(args))
        try:
            process = await asyncio.create_subprocess_exec(
                *args, stdin=stdin, stdout=stdout, stderr=asyncio.subprocess.PIPE
            )
        except OSError as e:
            raise ReceiverError(f"не удалось запустить {args[0]}: {e}") from None
        return cls(process, args[0])

    async def _read_stderr(self) -> None:
        assert self.process.stderr
        while chunk := await self.process.stderr.read(4096):
            self.tail.extend(s.strip() for s in chunk.decode(errors="replace").splitlines() if s.strip())

    async def failure(self, reason: str, kind: type[ReceiverError] = ReceiverError) -> ReceiverError:
        with suppress(asyncio.TimeoutError):
            await asyncio.wait_for(asyncio.shield(self._stderr), 0.5)
        # Причина бывает в начале вывода, а после неё идёт обычная техническая сводка.
        lines = [line for line in self.tail if _CAUSE.search(line)] or list(self.tail)
        return kind(f"{self.name}: {reason}. {' | '.join(lines[-4:])}".strip())

    async def _finish(self) -> None:
        """Ждёт завершения. asyncio сообщает о нём, только когда прочитан весь вывод."""
        if self.process.stdout:
            while await self.process.stdout.read(65536):
                pass
        await self.process.wait()

    async def stop(self) -> None:
        try:
            if self.process.returncode is None:
                with suppress(ProcessLookupError):
                    self.process.terminate()
                try:
                    await asyncio.wait_for(self._finish(), 3)
                except asyncio.TimeoutError:
                    log.warning("%s не завершился сам, останавливаю принудительно", self.name)
        finally:
            if self.process.returncode is None:
                with suppress(ProcessLookupError):
                    self.process.kill()
                await self._finish()
            self._stderr.cancel()
            # Канал с недочитанными данными сам не закроется, и дескрипторы копились бы.
            self.process._transport.close()  # type: ignore[attr-defined]


class RtlReceiver:
    """Приём по одной станции через rtl_fm."""

    def __init__(self, device: str = "0", gain: str = "auto", ppm: int = 0) -> None:
        self.device, self.gain, self.ppm = device, gain, ppm

    def _tuner(self, gain: str | None) -> list[str]:
        gain = gain or self.gain
        return [
            "-d", self.device,
            # best и tune подбирает движок, а для сканирования они означают auto
            *(["-g", gain] if gain not in ("auto", "best", "tune") else []),
            *(["-p", str(self.ppm)] if self.ppm else []),
        ]

    async def recover(self) -> bool:
        return await asyncio.to_thread(reset_dongle, self.device)

    async def spectrum(self, start_khz: int, end_khz: int, integrate: float, gain: str | None = None) -> Spectrum:
        # Запас по краям, чтобы крайние станции попали в спектр целиком.
        band = f"{(start_khz - 200) * 1000}:{(end_khz + 200) * 1000}:25000"
        process = await _Process.start(
            "rtl_power", "-f", band, "-i", str(max(1, round(integrate))), "-1", "-c", "20%", *self._tuner(gain), "-"
        )
        try:
            assert process.process.stdout
            try:
                output = await asyncio.wait_for(process.process.stdout.read(), integrate + 60)
            except asyncio.TimeoutError:
                raise await process.failure("сканирование зависло", ReceiverStalled) from None
            code = await process.process.wait()
            points = parse_rtl_power(output.decode(errors="replace"))
            if code or not points:
                raise await process.failure(f"нет данных спектра, код {code}")
            return points
        finally:
            await process.stop()

    @staticmethod
    async def _read(source: _Process, tuner: _Process) -> bytes:
        """Очередные сэмплы. Если приёмник выдернуть, программы драйвера не завершаются,
        а замолкают, поэтому следим за потоком сами."""
        assert source.process.stdout
        try:
            chunk = await asyncio.wait_for(source.process.stdout.read(65536), STALL_SECONDS)
        except asyncio.TimeoutError:
            raise await tuner.failure("нет данных от приёмника", ReceiverStalled) from None
        if not chunk:
            raise await (tuner if tuner.tail or source is tuner else source).failure("неожиданно завершился")
        return chunk

    async def _pump(self, source: _Process, target: _Process, tuner: _Process) -> None:
        """Передаёт сэмплы в декодер. Завершается только ошибкой."""
        assert target.process.stdin
        while True:
            chunk = await self._read(source, tuner)
            try:
                target.process.stdin.write(chunk)
                await target.process.stdin.drain()
            except (BrokenPipeError, ConnectionResetError):
                raise await target.failure("неожиданно завершился") from None

    def windows(self, stations: Sequence[int]) -> list[list[int]]:
        return [[khz] for khz in stations]

    async def _start_tuner(
        self, window: Sequence[int], gain: str | None, started: list[_Process]
    ) -> tuple[_Process, _Process]:
        """Запускает приём. Возвращает источник MPX и программу, работающую с приёмником."""
        tuner = await _Process.start(
            "rtl_fm", "-M", "fm", "-l", "0", "-A", "std", "-s", SAMPLE_RATE, "-F", "9",
            "-f", str(window[0] * 1000), *self._tuner(gain), "-",
        )
        started.append(tuner)
        return tuner, tuner

    async def rds(self, window: Sequence[int], gain: str | None = None) -> AsyncIterator[tuple[int, dict[str, Any]]]:
        started: list[_Process] = []
        tasks: list[asyncio.Task[Any]] = []
        try:
            parsers = {khz: GroupDecoder() for khz in window}
            decoder = await _Process.start("sdr-core", f"--rds={len(window)}", stdin=asyncio.subprocess.PIPE)
            started.append(decoder)
            source, tuner = await self._start_tuner(window, gain, started)
            pump = asyncio.create_task(self._pump(source, decoder, tuner))
            tasks.append(pump)
            assert decoder.process.stdout
            while True:
                line = asyncio.create_task(decoder.process.stdout.readline())
                tasks[1:] = [line]
                await asyncio.wait({line, pump}, return_when=asyncio.FIRST_COMPLETED)
                if pump.done():
                    pump.result()
                data = line.result() if line.done() else b""
                if not data:
                    raise await decoder.failure("неожиданно завершился")
                try:
                    group = json.loads(data)
                    khz = window[group["channel"]]
                    group = parsers[khz](group)
                except (ValueError, AttributeError, LookupError, TypeError):
                    continue
                yield khz, group
        finally:
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            # Сначала тюнер: следующий запуск возможен, только когда он отпустит USB.
            for process in reversed(started):
                await process.stop()

    async def samples(self, window: Sequence[int], gain: str | None = None) -> AsyncIterator[bytes]:
        started: list[_Process] = []
        try:
            source, tuner = await self._start_tuner(window, gain, started)
            while True:
                yield await self._read(source, tuner)
        finally:
            for process in reversed(started):
                await process.stop()


class WidebandReceiver(RtlReceiver):
    """Одновременный приём всех станций окна: rtl_sdr захватывает полосу, sdr-core её разделяет."""

    def windows(self, stations: Sequence[int]) -> list[list[int]]:
        return plan_windows(stations)

    async def _start_tuner(
        self, window: Sequence[int], gain: str | None, started: list[_Process]
    ) -> tuple[_Process, _Process]:
        center = choose_center(window)
        offsets = ",".join(str((khz - center) * 1000) for khz in window)
        # Полный поток идёт между программами напрямую, минуя Python.
        read_end, write_end = os.pipe()
        try:
            core = await _Process.start("sdr-core", f"--offsets={offsets}", stdin=read_end)
            started.append(core)
            tuner = await _Process.start(
                "rtl_sdr", "-f", str(center * 1000), "-s", str(WIDE_RATE), *self._tuner(gain), "-", stdout=write_end
            )
            started.append(tuner)
        finally:
            os.close(read_end)
            os.close(write_end)
        return core, tuner


def raw_groups(pi: str, name: str, text: str, codec: str = "cp1251") -> list[str]:
    """Сырые группы 0A и 2A с названием и текстом, как их выдаёт sdr-core."""
    ps, rt = name.encode(codec).ljust(8), text.encode(codec)[:63] + b"\r"
    rt = rt.ljust(-(-len(rt) // 4) * 4)
    return [f"{pi} {0x0408 + i:04X} E0E0 {ps[i * 2:i * 2 + 2].hex()}" for i in range(4)] + [
        f"{pi} {0x2000 + i // 4:04X} {rt[i:i + 2].hex()} {rt[i + 2:i + 4].hex()}" for i in range(0, len(rt), 4)]


class SimulatedReceiver:
    """Имитация эфира для проверки интерфейса и джоб без железа."""

    STATIONS = {
        91_200: ("7201", "ROCK FM", "Rock music", [("Nova", "First Light"), ("Delta", "Long Road")]),
        101_200: ("7202", "DEMO", "Pop music", [("Анна", "Утро"), ("Марк", "Дорога домой")]),
        104_500: ("7203", "NEWS", "News", []),
    }

    def __init__(self, delay: float = 0.3) -> None:
        self.delay, self.gain = delay, "auto"

    async def recover(self) -> bool:
        return False

    async def spectrum(self, start_khz: int, end_khz: int, integrate: float, gain: str | None = None) -> Spectrum:
        await asyncio.sleep(self.delay)
        return [
            (float(f), random.uniform(-41, -40) + (25 if any(abs(f - s) <= 75 for s in self.STATIONS) else 0))
            for f in range(start_khz - 200, end_khz + 201, 25)
        ]

    def windows(self, stations: Sequence[int]) -> list[list[int]]:
        return plan_windows(stations)

    async def rds(self, window: Sequence[int], gain: str | None = None) -> AsyncIterator[tuple[int, dict[str, Any]]]:
        turn = random.randrange(100)
        while True:
            await asyncio.sleep(self.delay)
            for khz in window:
                if khz in self.STATIONS:
                    for group in self._groups(khz, turn):
                        yield khz, group
            turn += 1

    async def samples(self, window: Sequence[int], gain: str | None = None) -> AsyncIterator[bytes]:
        while True:
            await asyncio.sleep(self.delay)
            yield bytes(65536)

    def _groups(self, khz: int, turn: int) -> list[dict[str, Any]]:
        pi, name, program, songs = self.STATIONS[khz]
        artist, title = songs[turn // 20 % len(songs)] if songs else ("", "")
        text = f"{artist} - {title}" if songs else "Новости каждый час"
        groups: list[dict[str, Any]] = [
            {"pi": f"0x{pi}", "raw_data": raw, "prog_type": program, "ta": False}
            for raw in raw_groups(pi, name, text)
        ]
        groups.append({"pi": f"0x{pi}", "text_again": True, "radiotext_plus": {"item_running": bool(songs), "tags": [
            {"content-type": "item.artist", "start": 0, "length": len(artist)},
            {"content-type": "item.title", "start": len(artist) + 3, "length": len(title)}]}})
        return groups
