"""
openscad-hub: FastAPI + FastMCP service.

- Owns /data/project.scad and /data/measurements.scad
- Receives BLE notifications from toughbuilt-ble via POST /api/measurement
- Serves a minimal web UI for the label+arm+capture flow with live preview
- Exposes the same capabilities as MCP tools so Claude Code can drive OpenSCAD
"""

from __future__ import annotations

import asyncio
import base64
import logging
import os
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Optional

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, Response
from fastapi.staticfiles import StaticFiles
from fastmcp import FastMCP
from pydantic import BaseModel, Field
from sse_starlette.sse import EventSourceResponse
from watchdog.events import FileSystemEventHandler
from watchdog.observers import Observer

import scad_ops
import openscad_runner

logging.basicConfig(
    level=os.getenv("LOG_LEVEL", "INFO"),
    format="%(asctime)s %(levelname)s %(name)s %(message)s",
)
log = logging.getLogger("hub")

WEB_DIR = Path(__file__).parent / "web"


# --- Armed label state ----------------------------------------------------
class ArmState:
    def __init__(self) -> None:
        self._label: Optional[str] = None
        self._lock = asyncio.Lock()

    async def arm(self, label: str) -> None:
        async with self._lock:
            self._label = label

    async def consume(self) -> Optional[str]:
        async with self._lock:
            lbl, self._label = self._label, None
            return lbl

    def peek(self) -> Optional[str]:
        return self._label


arm_state = ArmState()


# --- SSE reload bus -------------------------------------------------------
class ReloadBus:
    def __init__(self) -> None:
        self._subs: set[asyncio.Queue[str]] = set()

    def subscribe(self) -> asyncio.Queue[str]:
        q: asyncio.Queue[str] = asyncio.Queue(maxsize=16)
        self._subs.add(q)
        return q

    def unsubscribe(self, q: asyncio.Queue[str]) -> None:
        self._subs.discard(q)

    def publish(self, kind: str) -> None:
        for q in list(self._subs):
            try:
                q.put_nowait(kind)
            except asyncio.QueueFull:
                pass


bus = ReloadBus()


class _Watcher(FileSystemEventHandler):
    def __init__(self, loop: asyncio.AbstractEventLoop):
        self._loop = loop

    def on_modified(self, event):  # noqa: D401
        if event.is_directory:
            return
        path = str(event.src_path)
        if path.endswith(".scad"):
            log.info("watcher saw change: %s", path)
            self._loop.call_soon_threadsafe(bus.publish, "reload")


# --- Models ---------------------------------------------------------------
class ArmRequest(BaseModel):
    label: str = Field(min_length=1, max_length=64)


class MeasurementPost(BaseModel):
    value_m: Optional[float] = None
    raw_hex: str
    char_uuid: str = ""
    ts: float


class ScadPut(BaseModel):
    source: str


# --- MCP server (built early so its lifespan can compose with ours) ------
mcp = FastMCP("openscad-hub")
mcp_asgi = mcp.http_app(path="/")   # streamable-http at the mount root


# --- FastAPI lifespan -----------------------------------------------------
@asynccontextmanager
async def lifespan(app: FastAPI):
    scad_ops.ensure_files()
    loop = asyncio.get_running_loop()
    observer = Observer()
    observer.schedule(_Watcher(loop), str(scad_ops.DATA_DIR), recursive=False)
    observer.start()
    log.info("watching %s", scad_ops.DATA_DIR)
    # Compose FastMCP's lifespan (it needs its task group started).
    async with mcp_asgi.router.lifespan_context(app):
        try:
            yield
        finally:
            observer.stop()
            observer.join(timeout=2)


app = FastAPI(title="openscad-hub", lifespan=lifespan)


# --- REST API -------------------------------------------------------------
@app.get("/api/scad")
async def api_get_scad() -> dict:
    return {"source": scad_ops.read_project()}


@app.put("/api/scad")
async def api_put_scad(body: ScadPut) -> dict:
    scad_ops.write_project(body.source)
    return {"ok": True, "bytes": len(body.source)}


@app.get("/api/measurements")
async def api_measurements() -> dict:
    return {
        "measurements": scad_ops.list_measurements(),
        "source": scad_ops.read_measurements_source(),
        "armed": arm_state.peek(),
    }


@app.post("/api/arm")
async def api_arm(body: ArmRequest) -> dict:
    await arm_state.arm(body.label)
    bus.publish("arm")
    return {"armed": body.label}


@app.delete("/api/arm")
async def api_disarm() -> dict:
    await arm_state.consume()
    bus.publish("arm")
    return {"armed": None}


@app.post("/api/measurement")
async def api_measurement(body: MeasurementPost) -> dict:
    if body.value_m is None:
        log.warning("undecoded measurement received: hex=%s char=%s", body.raw_hex, body.char_uuid)
        return {"ok": False, "reason": "undecoded", "raw_hex": body.raw_hex}

    label = await arm_state.consume()
    if label is None:
        existing = [m["name"] for m in scad_ops.list_measurements() if m["name"].startswith("_m")]
        n = 1 + max(
            (int(n[2:]) for n in existing if n[2:].isdigit()), default=0
        )
        label = f"_m{n}"

    scad_ops.append_measurement(label, body.value_m, comment=f"char={body.char_uuid}")
    log.info("captured %s = %.4f", label, body.value_m)
    bus.publish("reload")
    return {"ok": True, "label": label, "value_m": body.value_m}


@app.get("/api/render.png")
async def api_render_png(size: int = 512) -> Response:
    try:
        png = await openscad_runner.render_png(size=size)
    except RuntimeError as exc:
        raise HTTPException(500, str(exc)) from exc
    return Response(
        content=png,
        media_type="image/png",
        headers={"Cache-Control": "no-store"},
    )


# --- iOS profile / CA delivery -------------------------------------------
# Safari recognises .mobileconfig and prompts to install only when served
# with this exact MIME. Serving as text/plain (StaticFiles default) does
# nothing useful on iPhone.
@app.get("/cert", include_in_schema=False)
@app.get("/cert.mobileconfig", include_in_schema=False)
async def get_mobileconfig():
    return FileResponse(
        WEB_DIR / "tbconnect-stub-ca.mobileconfig",
        media_type="application/x-apple-aspen-config",
        filename="tbconnect-stub-ca.mobileconfig",
    )


@app.get("/cert.crt", include_in_schema=False)
async def get_cert_pem():
    return FileResponse(
        WEB_DIR / "tbconnect-stub-ca.crt",
        media_type="application/x-x509-ca-cert",
        filename="tbconnect-stub-ca.crt",
    )


@app.get("/api/render.stl")
async def api_render_stl() -> Response:
    try:
        stl = await openscad_runner.render_stl()
    except RuntimeError as exc:
        raise HTTPException(500, str(exc)) from exc
    return Response(content=stl, media_type="model/stl")


@app.get("/events")
async def events(request: Request):
    q = bus.subscribe()

    async def gen():
        try:
            yield {"event": "hello", "data": "ok"}
            while True:
                if await request.is_disconnected():
                    break
                try:
                    kind = await asyncio.wait_for(q.get(), timeout=25.0)
                    yield {"event": kind, "data": "1"}
                except asyncio.TimeoutError:
                    yield {"event": "ping", "data": "1"}
        finally:
            bus.unsubscribe(q)

    return EventSourceResponse(gen())


# --- Web UI ---------------------------------------------------------------
@app.get("/", response_class=HTMLResponse)
async def index() -> FileResponse:
    return FileResponse(WEB_DIR / "index.html")


app.mount("/static", StaticFiles(directory=WEB_DIR), name="static")


# --- MCP tools ------------------------------------------------------------
@mcp.tool()
def get_source() -> str:
    """Return the current project.scad source."""
    return scad_ops.read_project()


@mcp.tool()
def set_source(source: str) -> dict:
    """Overwrite project.scad with the given source."""
    scad_ops.write_project(source)
    bus.publish("reload")
    return {"ok": True, "bytes": len(source)}


@mcp.tool()
def list_measurements() -> list[dict]:
    """Return all captured laser measurements as [{name, value_m, comment}, ...]."""
    return scad_ops.list_measurements()


@mcp.tool()
async def arm_capture(label: str) -> dict:
    """Arm the next BLE measurement to be stored as `<label> = <meters>;`."""
    await arm_state.arm(label)
    bus.publish("arm")
    return {"armed": label}


@mcp.tool()
def set_parameter(name: str, value: float) -> dict:
    """Edit a `name = value;` line in project.scad (appends if not present)."""
    replaced = scad_ops.set_parameter(name, value)
    bus.publish("reload")
    return {"ok": True, "replaced": replaced, "name": name, "value": value}


@mcp.tool()
async def render_png(size: int = 512) -> dict:
    """Render project.scad to PNG; returns base64-encoded image."""
    png = await openscad_runner.render_png(size=size)
    return {"mime": "image/png", "base64": base64.b64encode(png).decode("ascii")}


app.mount("/mcp", mcp_asgi)
