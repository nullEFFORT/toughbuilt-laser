"""Thin wrapper around the OpenSCAD CLI for PNG/STL renders."""

from __future__ import annotations

import asyncio
import logging
import os
import tempfile
from pathlib import Path

from scad_ops import PROJECT_SCAD

log = logging.getLogger("openscad")

OPENSCAD_BIN = os.getenv("OPENSCAD_BIN", "openscad")
RENDER_TIMEOUT = float(os.getenv("RENDER_TIMEOUT", "30"))
# Debian's openscad is GUI-linked; xvfb-run gives it a virtual display for
# headless PNG renders. For STL it isn't strictly required but harmless.
USE_XVFB = os.getenv("USE_XVFB", "1") == "1"


async def _run(*args: str) -> bytes:
    cmd = (["xvfb-run", "-a", "--server-args=-screen 0 1024x768x24", OPENSCAD_BIN]
           if USE_XVFB else [OPENSCAD_BIN]) + list(args)
    log.info("run %s", " ".join(cmd))
    proc = await asyncio.create_subprocess_exec(
        *cmd,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    try:
        stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout=RENDER_TIMEOUT)
    except asyncio.TimeoutError:
        proc.kill()
        raise RuntimeError(f"openscad timed out after {RENDER_TIMEOUT}s")
    if proc.returncode != 0:
        raise RuntimeError(f"openscad failed ({proc.returncode}): {stderr.decode(errors='replace')[:500]}")
    return stdout


async def render_png(size: int = 512) -> bytes:
    size = max(128, min(size, 2048))
    with tempfile.TemporaryDirectory() as td:
        out = Path(td) / "out.png"
        await _run("-o", str(out), f"--imgsize={size},{size}", "--colorscheme=Tomorrow Night", str(PROJECT_SCAD))
        return out.read_bytes()


async def render_stl() -> bytes:
    with tempfile.TemporaryDirectory() as td:
        out = Path(td) / "out.stl"
        await _run("-o", str(out), str(PROJECT_SCAD))
        return out.read_bytes()
