"""
ToughBuilt TB-H2-LM-165-BT → openscad-hub bridge.

Connects to the laser's GATT service (FFF0), subscribes to FFF1 for measurement
notifications, sends the "YD" wake command to FFF2, decodes each notification
with the reverse-engineered protocol, and POSTs the result to the hub.
"""

from __future__ import annotations

import asyncio
import logging
import os
import sys
import time
from typing import Optional

import httpx
from bleak import BleakClient, BleakScanner
from bleak.backends.device import BLEDevice
from bleak.backends.scanner import AdvertisementData

import laser_decode

log = logging.getLogger("ble-bridge")
logging.basicConfig(
    level=os.getenv("LOG_LEVEL", "INFO"),
    format="%(asctime)s %(levelname)s %(name)s %(message)s",
)

# --- Protocol constants (from docs/protocol.md) ---------------------------
SERVICE_UUID = "0000fff0-0000-1000-8000-00805f9b34fb"
NOTIFY_UUID  = "0000fff1-0000-1000-8000-00805f9b34fb"
WRITE_UUID   = "0000fff2-0000-1000-8000-00805f9b34fb"
WAKE_BYTES   = b"YD"   # ASCII handshake sent once after subscribing

# --- Config (env-overridable) ---------------------------------------------
HUB_URL = os.getenv("HUB_URL", "http://127.0.0.1:8787").rstrip("/")
DEVICE_MAC = os.getenv("DEVICE_MAC", "").strip() or None
# The app recognises these substrings in the advertised name.
DEVICE_NAME_MATCHES = tuple(
    s.strip() for s in os.getenv("DEVICE_NAME_MATCHES", "165,Laser").split(",") if s.strip()
)
SCAN_TIMEOUT = float(os.getenv("SCAN_TIMEOUT", "30"))
RECONNECT_MIN = float(os.getenv("RECONNECT_MIN", "8"))
RECONNECT_MAX = float(os.getenv("RECONNECT_MAX", "30"))


# --- Hub client -----------------------------------------------------------
class Hub:
    def __init__(self, base_url: str):
        self._client = httpx.AsyncClient(base_url=base_url, timeout=5.0)

    async def post_measurement(self, value_m: Optional[float], raw: bytes, decoded: dict) -> None:
        payload = {
            "value_m": value_m,
            "raw_hex": raw.hex(),
            "char_uuid": NOTIFY_UUID,
            "ts": time.time(),
            "decoded": decoded,
        }
        try:
            r = await self._client.post("/api/measurement", json=payload)
            r.raise_for_status()
            log.info("hub ack: %s", r.json() if r.content else "(empty)")
        except httpx.HTTPError as exc:
            log.warning("hub POST failed: %s", exc)

    async def close(self) -> None:
        await self._client.aclose()


# --- BLE ------------------------------------------------------------------
async def find_device() -> Optional[BLEDevice]:
    if DEVICE_MAC:
        log.info("looking up device by MAC: %s", DEVICE_MAC)
        dev = await BleakScanner.find_device_by_address(DEVICE_MAC, timeout=SCAN_TIMEOUT)
        if dev is None:
            log.warning("MAC %s not found in %.0fs scan", DEVICE_MAC, SCAN_TIMEOUT)
        return dev

    log.info("scanning for ToughBuilt laser (name contains any of %s, %.0fs)...",
             DEVICE_NAME_MATCHES, SCAN_TIMEOUT)

    def match(d: BLEDevice, adv: AdvertisementData) -> bool:
        name = d.name or adv.local_name or ""
        return any(m.lower() in name.lower() for m in DEVICE_NAME_MATCHES)

    return await BleakScanner.find_device_by_filter(match, timeout=SCAN_TIMEOUT)


async def _bluetoothctl_remove(mac: str) -> None:
    """Clear bluetoothd's cached device entry to avoid stale-bond reconnect hangs."""
    try:
        proc = await asyncio.create_subprocess_exec(
            "bluetoothctl", "remove", mac,
            stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.DEVNULL,
        )
        await asyncio.wait_for(proc.communicate(), timeout=3.0)
    except Exception:
        pass


async def _bluetoothctl(*cmds: str, timeout: float = 10.0) -> str:
    """Feed a sequence of lines into bluetoothctl and return output."""
    proc = await asyncio.create_subprocess_exec(
        "bluetoothctl",
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.STDOUT,
    )
    script = "\n".join(list(cmds) + ["quit", ""]).encode()
    try:
        out, _ = await asyncio.wait_for(proc.communicate(script), timeout=timeout)
    except asyncio.TimeoutError:
        proc.kill()
        return ""
    return out.decode(errors="replace")


async def ensure_paired(mac: str) -> None:
    """Pair + trust the device if it isn't already bonded."""
    info = await _bluetoothctl(f"info {mac}")
    if "Paired: yes" in info:
        log.info("%s already paired", mac)
        # Still trust it in case the prior run didn't mark it trusted.
        await _bluetoothctl(f"trust {mac}")
        return

    log.info("attempting pair with %s (bt-agent should auto-accept)...", mac)
    # `pair` returns async; bluetoothctl needs time to observe the outcome
    # before quit kills the session. We pass a small sleep command bluetoothctl
    # doesn't understand — instead use multiple pair lines with real wait.
    proc = await asyncio.create_subprocess_exec(
        "bluetoothctl",
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.STDOUT,
    )
    script = f"pair {mac}\n".encode()
    try:
        proc.stdin.write(script)
        await proc.stdin.drain()
        # Read output for up to 20s or until we see pair result
        deadline = asyncio.get_event_loop().time() + 20.0
        buf = bytearray()
        while asyncio.get_event_loop().time() < deadline:
            try:
                chunk = await asyncio.wait_for(proc.stdout.read(4096), timeout=1.0)
            except asyncio.TimeoutError:
                continue
            if not chunk:
                break
            buf.extend(chunk)
            if b"Pairing successful" in buf or b"Failed to pair" in buf or b"AlreadyExists" in buf:
                break
        proc.stdin.write(b"quit\n")
        await proc.stdin.drain()
        await asyncio.wait_for(proc.wait(), timeout=3.0)
        text = buf.decode(errors="replace")
    except Exception as exc:
        log.warning("pair subprocess error: %s", exc)
        proc.kill()
        return

    for ln in [l for l in text.splitlines() if l.strip()][-10:]:
        log.info("  pair: %s", ln)

    await _bluetoothctl(f"trust {mac}")


async def session(device: BLEDevice, hub: Hub) -> None:
    log.info("connecting to %s (%s)", device.name, device.address)
    # The laser REFUSES bonded devices (TBBluetoothManager.java:88 excludes
    # getBondState==12 from results). We never pair, never bond.

    async with BleakClient(device, timeout=20.0) as client:
        log.info("connected (mtu=%s)", getattr(client, "mtu_size", "?"))

        # The Android app explicitly requests MTU after connect. Without this,
        # BlueZ stays at MTU 23 and the laser fragments its 35-byte measurement
        # frames into 16+20+leftover pieces — what we previously misread as
        # ASCII "1.0" were actually MTU fragments.
        try:
            await client._backend._acquire_mtu()  # type: ignore[attr-defined]
        except Exception:
            pass
        # Reading the manufacturer-name characteristic forces MTU negotiation
        # on BlueZ. Side effect: confirms the link is alive end-to-end.
        try:
            mfr = await client.read_gatt_char("00002a29-0000-1000-8000-00805f9b34fb")
            log.info("manufacturer: %r  mtu=%s", mfr.decode(errors="replace"),
                     getattr(client, "mtu_size", "?"))
        except Exception as exc:
            log.debug("manufacturer read failed: %s", exc)

        ascii_buf = bytearray()
        flush_task: Optional[asyncio.Task] = None

        async def flush_ascii(buf: bytes) -> None:
            await asyncio.sleep(0.25)
            try:
                s = buf.decode("ascii", errors="ignore").strip().rstrip("m").strip()
                val = float(s)
            except ValueError:
                log.warning("ascii flush: %r not a float", buf)
                return
            decoded = {"kind": "measure", "primary_m": val, "primary_display": f"{val} m", "raw": buf.hex()}
            log.info("ascii-decoded: %.4f m from %r", val, buf)
            await hub.post_measurement(val, bytes(buf), decoded)

        def handler(_char, data: bytearray) -> None:
            nonlocal flush_task
            b = bytes(data)
            decoded = laser_decode.decode_notification(b)
            log.info("notify kind=%s len=%d hex=%s decoded=%s",
                     decoded.get("kind"), len(b), b.hex(), decoded)

            if decoded.get("kind") == "measure":
                value_m = decoded.get("primary_m")
                asyncio.create_task(hub.post_measurement(value_m, b, decoded))
                return

            # ASCII accumulation: the TB-H2 LENGTH mode pushes values as plain
            # ASCII like b"1.0" or b"3.452" in one or more notification frames.
            # We buffer and flush shortly after the last fragment.
            if decoded.get("kind") == "partial_or_unknown" and all(0x20 <= c < 0x7F for c in b):
                ascii_buf.extend(b)
                if flush_task and not flush_task.done():
                    flush_task.cancel()
                snapshot = bytes(ascii_buf)
                flush_task = asyncio.create_task(flush_ascii(snapshot))
                # Reset buffer once scheduled — the snapshot already has the data.
                ascii_buf.clear()

        await client.start_notify(NOTIFY_UUID, handler)
        log.info("subscribed to %s", NOTIFY_UUID)

        # Probe the full ToughBuilt command set found in the JS bundle:
        # YD = wake / handshake (returns "OK" + status frame)
        # YB = ??? (unknown — possibly battery, begin, or buffer dump)
        # YY = ??? (unknown — possibly "yes/confirm" or "send all data")
        # All three are written to FFF2 with response.
        for cmd in (b"YD", b"YB", b"YY"):
            log.info("CMD >> %s (hex=%s) → %s", cmd, cmd.hex(), WRITE_UUID)
            try:
                await client.write_gatt_char(WRITE_UUID, cmd, response=True)
            except Exception as exc:
                log.warning("CMD %s failed: %s", cmd, exc)
            await asyncio.sleep(2.5)

        log.info("ready — press the measure button on the laser")

        # Keep-alive: the laser's link supervision drops the connection after
        # ~60s of total radio silence. A periodic harmless GATT read on the
        # Device Information service (manufacturer string) keeps the link
        # active without the device interpreting it as a wake/measure command.
        async def keepalive() -> None:
            di_char = "00002a29-0000-1000-8000-00805f9b34fb"  # Manufacturer Name
            while client.is_connected:
                await asyncio.sleep(20.0)
                if not client.is_connected:
                    return
                try:
                    await client.read_gatt_char(di_char)
                except Exception as exc:
                    log.debug("keepalive read failed (non-fatal): %s", exc)

        ka_task = asyncio.create_task(keepalive())
        try:
            while client.is_connected:
                await asyncio.sleep(1.0)
        finally:
            ka_task.cancel()

        log.info("client disconnected")

    # AFTER the BleakClient context fully exits, drop the BlueZ device record
    # so the next scan/connect starts clean. Stale device entries are the
    # main cause of reconnect timeouts and the spurious "Pair?" prompts.
    await _bluetoothctl(f"remove {device.address}")
    await asyncio.sleep(2.0)


async def main() -> int:
    hub = Hub(HUB_URL)
    backoff = RECONNECT_MIN
    try:
        while True:
            try:
                device = await find_device()
                if device is None:
                    log.warning("no device; retrying in %.1fs", backoff)
                    await asyncio.sleep(backoff)
                    backoff = min(backoff * 1.5, RECONNECT_MAX)
                    continue
                backoff = RECONNECT_MIN
                await session(device, hub)
            except Exception as exc:
                log.exception("session error: %s", exc)
            log.info("reconnecting in %.1fs", backoff)
            await asyncio.sleep(backoff)
            backoff = min(backoff * 1.5, RECONNECT_MAX)
    finally:
        await hub.close()


if __name__ == "__main__":
    try:
        sys.exit(asyncio.run(main()) or 0)
    except KeyboardInterrupt:
        sys.exit(130)
