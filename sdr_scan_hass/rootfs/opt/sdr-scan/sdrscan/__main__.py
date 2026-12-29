from __future__ import annotations

import argparse
import asyncio
import logging
import signal
from pathlib import Path

from aiohttp import web

from .app import App
from .engine import Engine
from .receiver import RtlReceiver, SimulatedReceiver, WidebandReceiver
from .store import Store
from .web import create_web

log = logging.getLogger("sdrscan")


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(prog="sdrscan", description="Планировщик задач для SDR-приёмника")
    p.add_argument("--jobs", type=Path, default=Path("jobs.yaml"), help="файл с джобами")
    p.add_argument("--data", type=Path, default=Path("data"), help="папка для базы данных")
    p.add_argument("--records", type=Path, help="папка для записей, по умолчанию records рядом с jobs.yaml")
    p.add_argument("--device", default="0", help="номер или серийный номер приёмника")
    p.add_argument("--gain", default="auto", help="auto, best (подбор для каждого окна) или усиление в дБ")
    p.add_argument("--ppm", type=int, default=0, help="поправка частоты")
    p.add_argument("--receiver", default="wideband", choices=["wideband", "classic"],
                   help="wideband: все станции окна сразу, classic: по одной через rtl_fm")
    p.add_argument("--decoder", default="own", choices=["own", "redsea"], help="декодер RDS")
    p.add_argument("--history-days", type=int, default=180, help="сколько дней хранить историю")
    p.add_argument("--log-level", default="info", choices=["debug", "info", "warning", "error"])
    p.add_argument("--host", default="127.0.0.1")
    p.add_argument("--port", type=int, default=8099)
    p.add_argument("--allow", action="append", default=[], help="принимать запросы только с этого IP, можно повторять")
    p.add_argument("--simulate", action="store_true", help="имитация эфира без приёмника")
    return p.parse_args()


async def serve(args: argparse.Namespace) -> None:
    args.data.mkdir(parents=True, exist_ok=True)
    store = Store(args.data / "sdr-scan.db")
    kind = WidebandReceiver if args.receiver == "wideband" else RtlReceiver
    receiver = SimulatedReceiver() if args.simulate else kind(
        args.device, args.gain, args.ppm, args.decoder)
    engine = Engine(receiver, store, args.records or args.jobs.parent / "records")
    app = App(engine, store, args.jobs, args.history_days)
    logging.getLogger().addHandler(app.log_buffer)
    app.reload()

    runner = web.AppRunner(create_web(app, frozenset(args.allow)), access_log=None)
    await runner.setup()
    await web.TCPSite(runner, args.host, args.port).start()
    log.info("страница: http://%s:%d", args.host, args.port)

    stop = asyncio.Event()
    for sig in (signal.SIGINT, signal.SIGTERM):
        asyncio.get_running_loop().add_signal_handler(sig, stop.set)
    workers = [asyncio.create_task(engine.run_forever()), asyncio.create_task(app.run_schedule())]
    waiter = asyncio.create_task(stop.wait())
    try:
        # Фоновые задачи сами не завершаются: если это случилось, лучше упасть с ошибкой.
        done, _ = await asyncio.wait({*workers, waiter}, return_when=asyncio.FIRST_COMPLETED)
        for task in done:
            task.result()
    finally:
        for task in (*workers, waiter):
            task.cancel()
        await asyncio.gather(*workers, waiter, return_exceptions=True)
        await runner.cleanup()
        store.close()


def main() -> None:
    args = parse_args()
    logging.basicConfig(level=args.log_level.upper(), format="%(asctime)s %(levelname)s %(message)s")
    asyncio.run(serve(args))


if __name__ == "__main__":
    main()
