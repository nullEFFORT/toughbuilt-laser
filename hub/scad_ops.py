"""Read/write helpers for project.scad and measurements.scad."""

from __future__ import annotations

import os
import re
import time
from pathlib import Path
from typing import Optional

DATA_DIR = Path(os.getenv("DATA_DIR", "/data"))
PROJECT_SCAD = DATA_DIR / "project.scad"
MEASUREMENTS_SCAD = DATA_DIR / "measurements.scad"

_MEAS_LINE = re.compile(r"^\s*([A-Za-z_][A-Za-z0-9_]*)\s*=\s*([-+]?\d*\.?\d+)\s*;\s*(?://\s*(.*))?$")
_VALID_IDENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


def ensure_files() -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    if not PROJECT_SCAD.exists():
        PROJECT_SCAD.write_text(_SEED_PROJECT)
    if not MEASUREMENTS_SCAD.exists():
        MEASUREMENTS_SCAD.write_text(_SEED_MEASUREMENTS)


def read_project() -> str:
    return PROJECT_SCAD.read_text()


def write_project(text: str) -> None:
    PROJECT_SCAD.write_text(text)


def read_measurements_source() -> str:
    return MEASUREMENTS_SCAD.read_text()


def list_measurements() -> list[dict]:
    out: list[dict] = []
    for line in MEASUREMENTS_SCAD.read_text().splitlines():
        m = _MEAS_LINE.match(line)
        if m:
            name, val, comment = m.groups()
            out.append({"name": name, "value_m": float(val), "comment": comment or ""})
    return out


def append_measurement(name: str, value_m: float, comment: str = "") -> None:
    if not _VALID_IDENT.match(name):
        raise ValueError(f"invalid OpenSCAD identifier: {name!r}")
    ts = time.strftime("%Y-%m-%d %H:%M:%S")
    extra = f"  // {comment}" if comment else f"  // {ts}"
    line = f"{name} = {value_m:.4f};{extra}\n"

    existing = MEASUREMENTS_SCAD.read_text().splitlines(keepends=True)
    kept = [ln for ln in existing if not (_MEAS_LINE.match(ln) and _MEAS_LINE.match(ln).group(1) == name)]
    kept.append(line)
    MEASUREMENTS_SCAD.write_text("".join(kept))


def set_parameter(name: str, value: float) -> bool:
    """Set `name = value;` in project.scad. Returns True if replaced, False if appended."""
    if not _VALID_IDENT.match(name):
        raise ValueError(f"invalid identifier: {name!r}")
    pat = re.compile(rf"^(\s*){re.escape(name)}\s*=\s*[^;]+;\s*(?://.*)?$", re.MULTILINE)
    text = PROJECT_SCAD.read_text()
    replacement = rf"\1{name} = {value};"
    new_text, n = pat.subn(replacement, text, count=1)
    if n == 0:
        if not new_text.endswith("\n"):
            new_text += "\n"
        new_text += f"{name} = {value};\n"
        replaced = False
    else:
        replaced = True
    PROJECT_SCAD.write_text(new_text)
    return replaced


_SEED_PROJECT = """\
// Deck rebuild — parametric model.
// Measurements captured from the ToughBuilt laser land in measurements.scad
// and are auto-available here via the include.

include <measurements.scad>;

// Fallback defaults if a measurement hasn't been captured yet.
deck_width = is_undef(deck_width) ? 4.0 : deck_width;       // meters
deck_length = is_undef(deck_length) ? 6.0 : deck_length;    // meters
deck_height = is_undef(deck_height) ? 0.9 : deck_height;    // meters

module deck() {
    cube([deck_length * 1000, deck_width * 1000, 40], center=false);
}

module posts() {
    post = 100;
    h = deck_height * 1000;
    for (x = [0, deck_length * 1000 - post])
        for (y = [0, deck_width * 1000 - post])
            translate([x, y, -h]) cube([post, post, h]);
}

deck();
posts();
"""

_SEED_MEASUREMENTS = """\
// Auto-populated by the BLE bridge. One variable per captured measurement.
// Re-captures replace the previous value for the same label.
"""
