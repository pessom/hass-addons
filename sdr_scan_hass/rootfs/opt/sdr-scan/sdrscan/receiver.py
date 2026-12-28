"""Доступ к приёмнику через rtl_power, rtl_fm и redsea, а также его имитация."""

from __future__ import annotations

import asyncio
import json
import logging
import random
import re
from collections import deque
from collections.abc import AsyncIterator
from contextlib import suppress
from typing import Any, Protocol

from .spectrum import Spectrum, parse_rtl_power

log = logging.getLogger(__name__)

SAMPLE_RATE = "171k"  # родная частота redsea, без передискретизации
STALL_SECONDS = 8.0
_CAUSE = re.compile(r"no supported|fail|error|busy|denied|unable", re.IGNORECASE)


class ReceiverError(RuntimeError):
    pass


class Receiver(Protocol):
    async def spectrum(self, start_khz: int, end_khz: int, integrate: float) -> Spectrum: ...

    def rds(self, khz: int) -> AsyncIterator[dict[str, Any]]: ...


class _Process:
    """Дочерний процесс, который гарантированно завершается и помнит конец stderr."""

    def __init__(self, process: asyncio.subprocess.Process, name: str) -> None:
        self.process, self.name = process, name
        self.tail: deque[str] = deque(maxlen=40)
        self._stderr = asyncio.create_task(self._read_stderr())

    @classmethod
    async def start(cls, *args: str, stdin: int = asyncio.subprocess.DEVNULL) -> _Process:
        log.debug("запуск: %s", " ".join(args))
        try:
            process = await asyncio.create_subprocess_exec(
                *args, stdin=stdin, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE
            )
        except OSError as e:
            raise ReceiverError(f"не удалось запустить {args[0]}: {e}") from None
        return cls(process, args[0])

    async def _read_stderr(self) -> None:
        assert self.process.stderr
        while chunk := await self.process.stderr.read(4096):
            self.tail.extend(s.strip() for s in chunk.decode(errors="replace").splitlines() if s.strip())

    async def failure(self, reason: str) -> ReceiverError:
        with suppress(asyncio.TimeoutError):
            await asyncio.wait_for(asyncio.shield(self._stderr), 0.5)
        # Причина бывает в начале вывода, а после неё идёт обычная техническая сводка.
        lines = [line for line in self.tail if _CAUSE.search(line)] or list(self.tail)
        return ReceiverError(f"{self.name}: {reason}. {' | '.join(lines[-4:])}".strip())

    async def stop(self) -> None:
        try:
            if self.process.returncode is None:
                with suppress(ProcessLookupError):
                    self.process.terminate()
                try:
                    await asyncio.wait_for(self.process.wait(), 3)
                except asyncio.TimeoutError:
                    log.warning("%s не завершился сам, останавливаю принудительно", self.name)
        finally:
            if self.process.returncode is None:
                with suppress(ProcessLookupError):
                    self.process.kill()
                await self.process.wait()
            self._stderr.cancel()
            # Канал с недочитанными данными сам не закроется, и дескрипторы копились бы.
            self.process._transport.close()  # type: ignore[attr-defined]


class RtlReceiver:
    def __init__(self, device: str = "0", gain: str = "auto", ppm: int = 0) -> None:
        self._common = ["-d", device]
        if gain != "auto":
            self._common += ["-g", gain]
        if ppm:
            self._common += ["-p", str(ppm)]

    async def spectrum(self, start_khz: int, end_khz: int, integrate: float) -> Spectrum:
        # Запас по краям, чтобы крайние станции попали в спектр целиком.
        band = f"{(start_khz - 200) * 1000}:{(end_khz + 200) * 1000}:25000"
        process = await _Process.start(
            "rtl_power", "-f", band, "-i", str(max(1, round(integrate))), "-1", "-c", "20%", *self._common, "-"
        )
        try:
            assert process.process.stdout
            try:
                output = await asyncio.wait_for(process.process.stdout.read(), integrate + 60)
            except asyncio.TimeoutError:
                raise await process.failure("сканирование зависло") from None
            code = await process.process.wait()
            points = parse_rtl_power(output.decode(errors="replace"))
            if code or not points:
                raise await process.failure(f"нет данных спектра, код {code}")
            return points
        finally:
            await process.stop()

    @staticmethod
    async def _pump(source: _Process, target: _Process) -> None:
        """Передаёт сэмплы в redsea. Если приёмник выдернуть, rtl_fm не завершается,
        а замолкает, поэтому следим за потоком сами. Функция завершается только ошибкой."""
        assert source.process.stdout and target.process.stdin
        while True:
            try:
                chunk = await asyncio.wait_for(source.process.stdout.read(65536), STALL_SECONDS)
            except asyncio.TimeoutError:
                raise await source.failure("нет данных от приёмника") from None
            if not chunk:
                raise await source.failure("неожиданно завершился")
            try:
                target.process.stdin.write(chunk)
                await target.process.stdin.drain()
            except (BrokenPipeError, ConnectionResetError):
                raise await target.failure("неожиданно завершился") from None

    async def rds(self, khz: int) -> AsyncIterator[dict[str, Any]]:
        started: list[_Process] = []
        tasks: list[asyncio.Task[Any]] = []
        try:
            decoder = await _Process.start(
                "redsea", "-i", "mpx", "-r", SAMPLE_RATE, "--show-raw", stdin=asyncio.subprocess.PIPE
            )
            started.append(decoder)
            tuner = await _Process.start(
                "rtl_fm", "-M", "fm", "-l", "0", "-A", "std", "-s", SAMPLE_RATE, "-F", "9",
                "-f", str(khz * 1000), *self._common, "-",
            )
            started.append(tuner)
            pump = asyncio.create_task(self._pump(tuner, decoder))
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
                except ValueError:
                    continue
                if isinstance(group, dict):
                    yield group
        finally:
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            # Сначала тюнер: следующий запуск возможен, только когда он отпустит USB.
            for process in reversed(started):
                await process.stop()


class SimulatedReceiver:
    """Имитация эфира для проверки интерфейса и джоб без железа."""

    STATIONS = {
        91_200: ("0x7201", "ROCK FM", "Rock music", [("Nova", "First Light"), ("Delta", "Long Road")]),
        101_200: ("0x7202", "DEMO", "Pop music", [("Анна", "Утро"), ("Марк", "Дорога домой")]),
        104_500: ("0x7203", "NEWS", "News", []),
    }

    def __init__(self, delay: float = 0.3) -> None:
        self.delay = delay

    async def spectrum(self, start_khz: int, end_khz: int, integrate: float) -> Spectrum:
        await asyncio.sleep(self.delay)
        return [
            (float(f), random.uniform(-41, -40) + (25 if any(abs(f - s) <= 75 for s in self.STATIONS) else 0))
            for f in range(start_khz - 200, end_khz + 201, 25)
        ]

    async def rds(self, khz: int) -> AsyncIterator[dict[str, Any]]:
        station = self.STATIONS.get(khz)
        turn = random.randrange(100)
        while True:
            await asyncio.sleep(self.delay)
            if station is None:
                continue
            pi, name, program, songs = station
            yield {"pi": pi, "raw_data": f"{pi[2:]} 4000 0000 0000", "ps": name, "prog_type": program, "ta": False}
            if songs:
                artist, title = songs[turn // 20 % len(songs)]
                yield {"pi": pi, "radiotext": f"{artist} - {title}", "radiotext_plus": {
                    "item_running": True, "item_toggle": 0, "tags": [
                        {"content-type": "item.artist", "data": artist},
                        {"content-type": "item.title", "data": title}]}}
            else:
                yield {"pi": pi, "radiotext": "Новости каждый час"}
            turn += 1
