"""REST API и страница. В HA работает за Ingress, который отвечает за вход пользователя."""

from __future__ import annotations

import asyncio
import csv
import hashlib
import io
import logging
import re
import tempfile
import time
from pathlib import Path
from typing import Any

from aiohttp import web

from . import transfer
from .app import App
from .store import SONG_ORDER

log = logging.getLogger(__name__)
STATIC = Path(__file__).parent / "static"
MAX_DATABASE = 2 * 1024**3
KINDS = {"text", "track", "ticker", "name", "traffic", "program"}
APP: web.AppKey[App] = web.AppKey("app", App)
PAGE: web.AppKey[str] = web.AppKey("page", str)
_HEADERS = {
    # Тексты приходят из эфира, поэтому страница не должна исполнять ничего постороннего.
    "Content-Security-Policy": "default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; "
                               "img-src 'self'; base-uri 'none'; form-action 'none'",
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    "Cache-Control": "no-cache",
}


def _integer(request: web.Request, key: str, default: int | None, low: int, high: int) -> int | None:
    text = request.query.get(key)
    if text is None:
        return default
    if not (text.isascii() and text.isdigit() and low <= int(text[:20]) <= high):
        raise web.HTTPBadRequest(text=f"{key}: нужно целое число от {low} до {high}")
    return int(text)


def _page() -> str:
    """Страница с меткой содержимого в адресах файлов: после обновления браузер
    не сможет взять старый скрипт из кэша."""
    page = (STATIC / "index.html").read_text(encoding="utf-8")
    for name in ("style.css", "app.js"):
        mark = hashlib.sha256((STATIC / name).read_bytes()).hexdigest()[:12]
        page = page.replace(f"static/{name}", f"static/{name}?v={mark}")
    return page


async def index(request: web.Request) -> web.Response:
    return web.Response(text=request.app[PAGE], content_type="text/html")


async def status(request: web.Request) -> web.Response:
    app = request.app[APP]
    return web.json_response({"config_error": app.config_error, "current": app.current(), "jobs": app.job_list(),
                              "import_waiting": transfer.waiting_path(app.store.path).is_file()})


async def stations(request: web.Request) -> web.Response:
    return web.json_response(request.app[APP].store.stations())


async def messages(request: web.Request) -> web.Response:
    kinds = [k for k in request.query.get("kinds", "").split(",") if k]
    if set(kinds) - KINDS:
        raise web.HTTPBadRequest(text=f"kinds: допустимо {', '.join(sorted(KINDS))}")
    return web.json_response(request.app[APP].store.messages(
        khz=_integer(request, "khz", None, 0, 10**6),
        kinds=kinds,
        before=_integer(request, "before", None, 0, 2**62),
        limit=_integer(request, "limit", 100, 1, 500) or 100,
    ))


def _songs(request: web.Request, limit: int) -> list[dict[str, Any]]:
    order = request.query.get("order", "recent")
    if order not in SONG_ORDER:
        raise web.HTTPBadRequest(text=f"order: допустимо {', '.join(SONG_ORDER)}")
    return request.app[APP].store.songs(
        request.query.get("q", "")[:100], _integer(request, "khz", None, 0, 10**6), order, limit,
        _integer(request, "days", None, 1, 36_500))


async def songs(request: web.Request) -> web.Response:
    limit = _integer(request, "limit", 100, 1, 10_000) or 100
    found = _songs(request, limit + 1)
    return web.json_response({
        "songs": found[:limit], "more": len(found) > limit, "stations": request.app[APP].store.song_stations()})


async def song_plays(request: web.Request) -> web.Response:
    return web.json_response(request.app[APP].store.song_plays(int(request.match_info["id"])))


def _csv_text(value: str | None) -> str:
    """Тексты приходят из эфира: таблица не должна принять их за формулу."""
    text = value or ""
    return f"'{text}" if text.lstrip()[:1] in ("=", "+", "-", "@") else text


async def songs_csv(request: web.Request) -> web.Response:
    output = io.StringIO()
    table = csv.writer(output, delimiter=";")  # такой разделитель ждёт Excel с русскими настройками
    table.writerow(["Исполнитель", "Название", "Станции, МГц", "Проигрываний", "Впервые", "Последний раз"])
    for s in _songs(request, -1):
        first, last = (time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(s[k])) for k in ("first", "last"))
        table.writerow([_csv_text(s["artist"]), _csv_text(s["title"] if s["artist"] else s["text"]),
                        ", ".join(f"{khz / 1000:g}" for khz in s["khz"]), s["plays"], first, last])
    name = time.strftime("songs-%Y%m%d.csv")
    return web.Response(body=output.getvalue().encode("utf-8-sig"), content_type="text/csv", charset="utf-8",
                        headers={"Content-Disposition": f'attachment; filename="{name}"'})


async def runs(request: web.Request) -> web.Response:
    return web.json_response(request.app[APP].store.runs(_integer(request, "limit", 50, 1, 500) or 50))


async def journal(request: web.Request) -> web.Response:
    return web.json_response(list(request.app[APP].log_buffer.records))


async def records(request: web.Request) -> web.Response:
    folder = request.app[APP].engine.records
    files = sorted(folder.glob("*.wav"), reverse=True) if folder and folder.is_dir() else []
    return web.json_response([{"name": f.name, "size": f.stat().st_size} for f in files])


async def record_file(request: web.Request) -> web.FileResponse:
    folder, name = request.app[APP].engine.records, request.match_info["name"]
    if not folder or not re.fullmatch(r"[0-9][0-9._-]*\.wav", name) or not (folder / name).is_file():
        raise web.HTTPNotFound(text="такой записи нет")
    return web.FileResponse(folder / name, headers={"Content-Disposition": f'attachment; filename="{name}"'})


async def download_database(request: web.Request) -> web.StreamResponse:
    path = request.app[APP].store.path
    with tempfile.TemporaryDirectory(prefix="export-", dir=path.parent) as folder:
        copy = Path(folder) / "copy.db"
        await asyncio.to_thread(transfer.export, path, copy)
        response = web.StreamResponse(headers={
            "Content-Type": "application/octet-stream",
            "Content-Disposition": time.strftime('attachment; filename="sdr-scan-%Y%m%d-%H%M.db"')})
        response.content_length = copy.stat().st_size
        await response.prepare(request)
        with copy.open("rb") as file:
            while data := file.read(1 << 18):
                await response.write(data)
        await response.write_eof()
        return response


async def upload_database(request: web.Request) -> web.Response:
    path = request.app[APP].store.path
    with tempfile.TemporaryDirectory(prefix="import-", dir=path.parent) as folder:
        uploaded, size = Path(folder) / "uploaded.db", 0
        with uploaded.open("wb") as file:
            async for data in request.content.iter_chunked(1 << 18):
                size += len(data)
                if size > MAX_DATABASE:
                    raise web.HTTPRequestEntityTooLarge(MAX_DATABASE, size, text="файл больше 2 ГБ")
                file.write(data)
        try:
            await asyncio.to_thread(transfer.accept, path, uploaded)
        except transfer.TransferError as e:
            raise web.HTTPUnprocessableEntity(text=str(e)) from e
    log.info("база принята и заменит текущую после перезапуска")
    return web.json_response({"ok": True})


async def start_job(request: web.Request) -> web.Response:
    app = request.app[APP]
    job = app.jobs.get(request.match_info["name"])
    if job is None:
        raise web.HTTPNotFound(text="такой джобы нет")
    if app.engine.submit(job, "manual") is None:
        raise web.HTTPConflict(text="джоба уже работает или ждёт в очереди")
    return web.json_response({"ok": True})


async def stop_job(request: web.Request) -> web.Response:
    if not request.app[APP].engine.stop(request.match_info["name"]):
        raise web.HTTPConflict(text="джоба не запущена")
    return web.json_response({"ok": True})


async def reload_jobs(request: web.Request) -> web.Response:
    app = request.app[APP]
    if not app.reload():
        raise web.HTTPUnprocessableEntity(text=app.config_error)
    return web.json_response({"ok": True})


def create_web(app: App, allow: frozenset[str] = frozenset()) -> web.Application:
    @web.middleware
    async def guard(request: web.Request, handler):  # type: ignore[no-untyped-def]
        if allow and request.remote not in allow:
            raise web.HTTPForbidden(text="доступ только через Home Assistant")
        # Чужой сайт не может добавить такой заголовок без разрешения CORS.
        if request.method != "GET" and request.headers.get("X-Requested-With") != "sdr-scan":
            raise web.HTTPForbidden(text="нужен заголовок X-Requested-With: sdr-scan")
        return await handler(request)

    async def add_headers(_: web.Request, response: web.StreamResponse) -> None:
        response.headers.update(_HEADERS)

    server = web.Application(middlewares=[guard])
    server[APP] = app
    server[PAGE] = _page()
    server.on_response_prepare.append(add_headers)
    server.router.add_get("/", index)
    server.router.add_get("/api/status", status)
    server.router.add_get("/api/stations", stations)
    server.router.add_get("/api/messages", messages)
    server.router.add_get("/api/songs", songs)
    server.router.add_get("/api/songs.csv", songs_csv)
    server.router.add_get(r"/api/songs/{id:\d{1,15}}/plays", song_plays)
    server.router.add_get("/api/runs", runs)
    server.router.add_get("/api/log", journal)
    server.router.add_get("/api/records", records)
    server.router.add_get("/api/records/{name}", record_file)
    server.router.add_get("/api/database", download_database)
    server.router.add_post("/api/database", upload_database)
    server.router.add_post("/api/jobs/{name}/start", start_job)
    server.router.add_post("/api/jobs/{name}/stop", stop_job)
    server.router.add_post("/api/reload", reload_jobs)
    server.router.add_static("/static", STATIC)
    return server
