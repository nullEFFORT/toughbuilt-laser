"""
ToughBuilt TB-H2-LM-165-BT notification decoder.

Ported from the reverse-engineered ToughBuilt Connect app. See
/home/chad/tools/deck-tool/docs/protocol.md for the full annotated protocol.
"""

from __future__ import annotations

from typing import Optional

# (name, factor, whole-unit, dec-unit)
UNITS: dict[int, tuple[str, int, str, Optional[str]]] = {
    0x01: ("FEET_32F_IN",   32,  "FT", "IN"),
    0x02: ("FEET_16F_IN",   16,  "FT", "IN"),
    0x03: ("FEET_8F_IN",     8,  "FT", "IN"),
    0x04: ("FEET_4F_IN",     4,  "FT", "IN"),
    0x05: ("FEET_2F_IN",     2,  "FT", "IN"),
    0x06: ("FEET_1F_IN",     1,  "FT", "IN"),
    0x07: ("FEET_1DECIMAL", 10,  "FT", None),
    0x08: ("FEET_2DECIMAL", 100, "FT", None),
    0x09: ("MM",           1000, "mm", None),
    0x0A: ("CM",             10, "cm", None),
    0x0B: ("M",               1, "m",  None),
    0x0C: ("FEET_ANGLE",      1, "°",  None),
    0x0D: ("FEET_AREA",       1, "ft²", None),
    0x0E: ("M_AREA",          1, "m²",  None),
    0x0F: ("FEET_VOLUMEN",    1, "ft³", None),
    0x10: ("M_VOLUMEN",       1, "m³",  None),
}

STATUS = {0x01: "READY", 0x02: "SELECTING", 0x04: "SAVED", 0x05: "STATUS"}
MODES = {
    0x01: "CONTINUOUS", 0x02: "LENGTH", 0x03: "LENGTH_CALCULATOR",
    0x04: "AREA", 0x05: "AREA_CALCULATOR", 0x06: "VOLUME",
    0x07: "VOLUME_CALCULATOR", 0x08: "LENGTH_CALC", 0x09: "HEIGHT_CALC",
    0x0A: "HEIGHT_2PT", 0x0B: "STRAKE_OUT", 0x0C: "TRAPEZOID_1",
    0x0D: "TRAPEZOID_2", 0x0E: "CIRCLE_AREA", 0x0F: "CYLINDER_VOLUME",
    0x10: "LEVEL", 0x11: "SELECTING_2",
}


def decode_notification(data: bytes) -> dict:
    n = len(data)
    if n == 2:
        return {"kind": "ack", "ok": data == b"OK", "raw": data.hex()}
    if n == 5:
        return decode_status(data)
    if n >= 35:
        slots = [decode_slot(data[i:i + 8]) for i in (3, 11, 19, 27)]
        primary = next((s for s in slots if s.get("numeric_m") is not None), None)
        return {
            "kind": "measure",
            "slots": slots,
            "primary_m": primary["numeric_m"] if primary else None,
            "primary_display": primary["display"] if primary else None,
            "raw": data.hex(),
        }
    return {"kind": "partial_or_unknown", "len": n, "raw": data.hex()}


def decode_status(data: bytes) -> dict:
    return {
        "kind": "status",
        "status": STATUS.get(data[1], f"0x{data[1]:02X}"),
        "mode": MODES.get(data[2], f"0x{data[2]:02X}"),
        "raw": data.hex(),
    }


def decode_slot(slot: bytes) -> dict:
    if len(slot) < 8:
        return {"unit_code": None, "raw": slot.hex()}
    unit_code = slot[0]
    if unit_code not in UNITS:
        return {"unit_code": unit_code, "raw": slot.hex()}
    name, factor, u_whole, u_dec = UNITS[unit_code]
    sign = -1 if slot[1] != 0 else 1
    whole = sign * int.from_bytes(slot[2:6], "big")
    dec = slot[6]
    extra = slot[7]

    if name == "MM":
        value = whole
        return {"unit": name, "display": f"{value} mm", "numeric_m": value / 1000.0}
    if name == "CM":
        cm = whole + dec / 10.0
        return {"unit": name, "display": f"{cm:.1f} cm", "numeric_m": cm / 100.0}
    if name == "M":
        # JS: decimal part = int(hex(dec)+hex(extra), 16), treated as decimal string
        frac_int = int(f"{dec:x}{extra:x}", 16)
        frac_str = str(frac_int).zfill(3)
        meters = whole + (1 if whole >= 0 else -1) * frac_int / (10 ** len(frac_str))
        return {"unit": name, "display": f"{whole}.{frac_str} m", "numeric_m": meters}
    if name in ("FEET_1DECIMAL", "FEET_2DECIMAL"):
        frac = dec + extra / factor
        total_ft = whole + (1 if whole >= 0 else -1) * frac
        return {"unit": name, "display": f"{total_ft:.3f} ft", "numeric_m": total_ft * 0.3048}
    if name.startswith("FEET_") and u_dec == "IN":
        inches = dec + extra / factor
        total_ft = whole + (1 if whole >= 0 else -1) * inches / 12.0
        return {
            "unit": name,
            "display": f"{whole} ft {dec} {extra}/{factor} in",
            "numeric_m": total_ft * 0.3048,
        }
    # areas / volumes / angle: numeric conversion uncertain, keep display only
    return {
        "unit": name,
        "display": f"{whole}.{dec:02d} {u_whole}",
        "numeric_m": None,
    }
