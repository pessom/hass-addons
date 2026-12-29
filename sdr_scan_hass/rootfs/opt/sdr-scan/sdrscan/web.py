"""REST API и страница. В HA работает за Ingress, который отвечает за вход пользователя."""

from __future__ import annotations

import hashlib
import re
from pathlib import Path

from aiohttp import web

from .app import App

STATIC = Path(__file__).parent / "static"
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
    return web.json_response({"config_error": app.config_error, "current": app.current(), "jobs": app.job_list()})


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
    server.router.add_get("/api/runs", runs)
    server.router.add_get("/api/log", journal)
    server.router.add_get("/api/records", records)
    server.router.add_get("/api/records/{name}", record_file)
    server.router.add_post("/api/jobs/{name}/start", start_job)
    server.router.add_post("/api/jobs/{name}/stop", stop_job)
    server.router.add_post("/api/reload", reload_jobs)
    server.router.add_static("/static", STATIC)
    return server
