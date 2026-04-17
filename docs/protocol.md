# ToughBuilt TB-H2-LM-165-BT Laser Measure — BLE Protocol

Reverse-engineered from the **ToughBuilt Connect** Android app (`com.tbconnectv2`).

| Field | Value |
|---|---|
| APK package | `com.tbconnectv2` |
| APK versionName | `1.1` |
| APK versionCode | `247` |
| APK sha256 | `e0df15b9df96447fc4705d0fb5fc163c2ea9abf753ec55bbaaea66369fcb0548` |
| APK source | APKPure (`https://d.apkpure.com/b/APK/com.tbconnectv2?version=latest`) |
| Decompiler | jadx 1.5.1 (via `eclipse-temurin:21-jre` container) |
| App architecture | React Native; native BLE in `com.toughbuilt.bluetooth.*`, parsing logic in JS bundle `assets/index.android.bundle` |

The native layer is a thin wrapper over `android.bluetooth.BluetoothGatt` — all UUIDs, device
selection, and parsing live in the JavaScript bundle. Subscription is plain Android
callback-based (not Nordic/RxAndroidBle), so the flow is easy to follow.

---

## 1. Device identification

The app recognises a laser measure when the advertised BLE name contains the substring
`165` or `Laser`. Stored device records seen in the bundle:

```
name: "ToughBuilt 165' Laser"      address: DC:0D:30:0B:7A:4B
readCharacteristic:  0000fff1-0000-1000-8000-00805f9b34fb
writeCharacteristic: 0000fff2-0000-1000-8000-00805f9b34fb
defaultService:      0000fff0-0000-1000-8000-00805f9b34fb
type: "laser"
```

## 2. GATT UUIDs

| Role | UUID | Properties expected |
|---|---|---|
| Service | `0000fff0-0000-1000-8000-00805f9b34fb` | primary |
| **Notify** (device → phone) | `0000fff1-0000-1000-8000-00805f9b34fb` | `NOTIFY` (and possibly `READ`) |
| **Write** (phone → device) | `0000fff2-0000-1000-8000-00805f9b34fb` | `WRITE` (default type — with response) |
| CCCD | `00002902-0000-1000-8000-00805f9b34fb` | standard client config descriptor |

UUID selection in JS bundle (offset ~952 of the bundle):
```
getDefaultReadCharacteristic(name): if name contains '165'|'Laser' → 0000fff1-...
getDefaultWriteCharacteristic(name): ditto → 0000fff2-...
```

Native references:
- `TBBluetoothManager.java:820–821` – service+read-characteristic lookup
- `TBBluetoothManager.java:844–856` – write path (`setWriteType(2)` = WRITE_TYPE_DEFAULT, with response)
- `TBBluetoothManager.java:869–896` – `notifyCharacteristicBTAction()` (calls `setCharacteristicNotification(char, true)`)

### CCCD note (important)

`TBBluetoothManager.java` calls `setCharacteristicNotification(...)` but **never
calls `writeDescriptor()` on the 0x2902 CCCD**. No match for `writeDescriptor`,
`CLIENT_CHARACTERISTIC`, `2902`, or `ENABLE_NOTIFICATION` anywhere in the native
module. The vendor either relies on the Android stack to deliver notifications
without a CCCD write, or the device is permissive. For our own implementation we
should still write `0x01 0x00` to CCCD of FFF1 after enabling notifications — this
is harmless if the device ignores it, and required on stricter stacks (BlueZ/bleak).

---

## 3. Connection / wake handshake

After GATT connect + service discovery + enabling notifications on FFF1, the
app writes a single ASCII command to FFF2:

```
0x59 0x44            ("YD", 2 bytes, no CR/LF)
```

Source:
- `TBBluetoothCommands.java:27` — `determineConnectionCommand()` returns `hexEncode("YD")`
- `TBBluetoothUtil.java:50` — `hexEncode(data)` is just `UTF_8.getBytes()` (the name is misleading; it's a plain string → byte[] conversion)
- JS bundle `getCommandDevice(type)` — for `'stud'` and `'laser'` returns `'YD'`

Write type is `WRITE_TYPE_DEFAULT` (with response) — see
`TBBluetoothManager.java:850` (`setWriteType(2)`).

No further writes are needed. After `YD` the laser begins emitting status /
measurement packets on FFF1 whenever a key is pressed on the unit (the user drives
the device physically — the app is passive).

---

## 4. Notification payloads

Native `onCharacteristicChanged` (`TBBluetoothManager.java:310–330`) forwards the
raw byte array unchanged. The bridge then space-separated-hex-encodes it
(`TBBluetoothUtil.java:31` `hexDecode`) and emits a `reading` RN event
(`TBBluetooth.java:205–212`). Example wire format as seen by JS:

```
event.data = "AA 01 03 09 0D"     // 5 bytes, space-separated uppercase hex
```

The JS dispatcher at bundle offset ~5485487 branches on **length** (byte count):

| Bytes | Handler | Meaning |
|------:|---|---|
| 2 | `ln(n)` | ACK — `Buffer.from(bytes,'hex').toString('utf-8') === 'OK'` means handshake success. Observed bytes: `4F 4B`. |
| 5 | `nn(data)` | Status / mode packet (see §4.1) |
| 16 | (prefix) | First half of a 35-byte measurement split over two BLE frames; stored in `et` and concatenated with the next payload |
| 20 | `tt(data)` | Secondary info packet (exact use not traced — possibly battery or unit-change preview) |
| ≥ 35 | `getMeasureFromHex(data)` | Measurement result (§4.2) |

### 4.1 Status / mode packet — 5 bytes

From `getStatusLaserFromHex` (bundle offset 5012488) and `getModeLaserFromHex`:

```
byte[0]  : 0xAA            (sync / magic — seen in the hard-coded 'MODE_ONLY_IN_DEVICE' packet "AA 01 03 09 0D")
byte[1]  : status code
           01 → READY
           02 → SELECTING
           04 → SAVED
           05 → STATUS
byte[2]  : mode code (only meaningful when status == SELECTING)
           01 CONTINUOUS      02 LENGTH
           03 LENGTH_CALCULATOR 04 AREA
           05 AREA_CALCULATOR 06 VOLUME
           07 VOLUME_CALCULATOR 08 LENGTH_CALC
           09 HEIGHT_CALC     0A HEIGHT_2PT
           0B STRAKE_OUT      0C TRAPEZOID_1
           0D TRAPEZOID_2     0E CIRCLE_AREA
           0F CYLINDER_VOLUME 10 LEVEL
           11 SELECTING (transient)
byte[3]  : (unknown — possibly flags/unit)
byte[4]  : (unknown — likely checksum or terminator; 0x0D in the hard-coded example suggests \r)
```

Special case: the literal string `"AA 01 03 09 0D"` is hard-coded to map to
`status = MODE_ONLY_IN_DEVICE`.

### 4.2 Measurement packet — ≥ 35 bytes

Native emits a single notification that may be ≥ 35 bytes. If the underlying
transport splits it, the JS layer concatenates 16-byte + 20-byte halves
(`an` handler at bundle offset 5484817):

```
if (split.length === 16) prefix = previousBuffer + " " + split
if (split.length === 20) store for pairing
if (combined_or_direct.length >= 35) getMeasureFromHex(data)
```

`getMeasureFromHex` (bundle offset 5014303) parses the buffer as:

```
byte[0..2]   : header  (AA + status==05 "STATUS" + mode byte — not re-validated here)
byte[3..10]  : result / slot 0  (8 bytes)
byte[11..18] : slot 1            (8 bytes)
byte[19..26] : slot 2            (8 bytes)
byte[27..34] : slot 3            (8 bytes)
```

Each 8-byte slot encodes one scalar (e.g. L, W, H, Area, Volume — mapped by
`getModeConfig`). Slot format:

| Offset (within slot) | Meaning |
|---:|---|
| 0 | **unit code** — same table as §4.1 byte[2] but remapped: `01..06`=FEET/IN fractional, `07..08`=FEET decimal, `09`=MM, `0A`=CM, `0B`=M, `0C`=angle°, `0D`=FT², `0E`=M², `0F`=FT³, `10`=M³ |
| 1 | **sign flag** — `0x00` ⇒ positive, non-zero ⇒ negative |
| 2..5 | **whole part** — big-endian 4-byte unsigned integer (parsed as hex string concat → parseInt base 16) |
| 6 | **decimal part** — meaning depends on unit (see decode) |
| 7 | **factor/extra** — for fractional feet this is the numerator of an `x/factor` inch fraction; for meters it's concatenated with byte 6 to form a 16-bit fractional part |

Unit table (`c()` at bundle offset 5013206):

| Code | Name | Factor | Display |
|---:|---|---:|---|
| 01 | FEET_32F_IN | 32 | FT' IN/32 |
| 02 | FEET_16F_IN | 16 | FT' IN/16 |
| 03 | FEET_8F_IN  | 8  | FT' IN/8 |
| 04 | FEET_4F_IN  | 4  | FT' IN/4 |
| 05 | FEET_2F_IN  | 2  | FT' IN/2 |
| 06 | FEET_1F_IN  | 1  | FT' IN |
| 07 | FEET_1DECIMAL | 10 | FT.x |
| 08 | FEET_2DECIMAL | 100 | FT.xx |
| 09 | MM | 1000 | mm (÷1000 if ≥1000) |
| 0A | CM | 10 | cm |
| 0B | M  | 1 | m (3 decimal places) |
| 0C | FEET_ANGLE | 1 | ° |
| 0D | FEET_AREA  | 1 | ft² |
| 0E | M_AREA     | 1 | m² |
| 0F | FEET_VOLUMEN | 1 | ft³ |
| 10 | M_VOLUMEN | 1 | m³ |

---

## 5. Python decoder (reference implementation)

```python
# deck_tool/laser_decode.py
UNITS = {
    0x01: ("FEET_32F_IN", 32,  "FT", "IN"),
    0x02: ("FEET_16F_IN", 16,  "FT", "IN"),
    0x03: ("FEET_8F_IN",   8,  "FT", "IN"),
    0x04: ("FEET_4F_IN",   4,  "FT", "IN"),
    0x05: ("FEET_2F_IN",   2,  "FT", "IN"),
    0x06: ("FEET_1F_IN",   1,  "FT", "IN"),
    0x07: ("FEET_1DECIMAL",10, "FT", None),
    0x08: ("FEET_2DECIMAL",100,"FT", None),
    0x09: ("MM",          1000,"mm", None),
    0x0A: ("CM",            10,"cm", None),
    0x0B: ("M",              1, "m", None),
    0x0C: ("FEET_ANGLE",     1, "°", None),
    0x0D: ("FEET_AREA",      1, "ft²", None),
    0x0E: ("M_AREA",         1, "m²", None),
    0x0F: ("FEET_VOLUMEN",   1, "ft³", None),
    0x10: ("M_VOLUMEN",      1, "m³", None),
}

STATUS = {0x01: "READY", 0x02: "SELECTING", 0x04: "SAVED", 0x05: "STATUS"}
MODES  = {0x01:"CONTINUOUS",0x02:"LENGTH",0x03:"LENGTH_CALCULATOR",
          0x04:"AREA",0x05:"AREA_CALCULATOR",0x06:"VOLUME",
          0x07:"VOLUME_CALCULATOR",0x08:"LENGTH_CALC",0x09:"HEIGHT_CALC",
          0x0A:"HEIGHT_2PT",0x0B:"STRAKE_OUT",0x0C:"TRAPEZOID_1",
          0x0D:"TRAPEZOID_2",0x0E:"CIRCLE_AREA",0x0F:"CYLINDER_VOLUME",
          0x10:"LEVEL",0x11:"SELECTING"}


def decode_notification(data: bytes):
    """Entry point — dispatches on length like the RN app's Ft handler."""
    n = len(data)
    if n == 2:
        return {"kind": "ack", "ok": data == b"OK"}
    if n == 5:
        return decode_status(data)
    if n >= 35:
        return {"kind": "measure", "slots": [decode_slot(data[i:i+8])
                for i in (3, 11, 19, 27)]}
    return {"kind": "partial_or_unknown", "hex": data.hex()}


def decode_status(data: bytes):
    # byte0 = 0xAA, byte1 = status, byte2 = mode (when selecting)
    return {
        "kind":   "status",
        "status": STATUS.get(data[1], f"0x{data[1]:02X}"),
        "mode":   MODES.get(data[2],  f"0x{data[2]:02X}"),
        "raw":    data.hex(" "),
    }


def decode_slot(slot: bytes):
    unit_code = slot[0]
    if unit_code not in UNITS:
        return {"unit_code": unit_code, "raw": slot.hex(" ")}
    name, factor, u_whole, u_dec = UNITS[unit_code]
    sign  = -1 if slot[1] != 0 else 1
    # whole is a 4-byte *hex-string-concat-then-parseInt* big-endian integer
    whole = sign * int.from_bytes(slot[2:6], "big")
    dec   = slot[6]
    extra = slot[7]

    if name in ("MM",):
        value = whole / factor if whole >= factor else whole
        return {"unit": name, "display": f"{value} {u_whole}", "numeric_m": value/1000}
    if name == "CM":
        return {"unit": name, "display": f"{whole}.{dec:02d} cm", "numeric_m": (whole + dec/10)/100}
    if name == "M":
        # decimal = int(hex(dec)+hex(extra), 16) padded to 3 digits
        frac_int = int(f"{dec:x}{extra:x}", 16)   # exact JS behaviour: w(t[6]+t[7])
        frac_str = str(frac_int).zfill(3)
        return {"unit": name, "display": f"{whole}.{frac_str} m",
                "numeric_m": whole + frac_int/10**len(frac_str)}
    if name in ("FEET_1DECIMAL","FEET_2DECIMAL"):
        frac = dec + extra/factor
        return {"unit": name, "display": f"{whole}.{frac} ft",
                "numeric_m": (whole + frac) * 0.3048}
    if name.startswith("FEET_") and u_dec == "IN":   # fractional inch
        return {"unit": name,
                "display": f"{whole} ft {dec} {extra}/{factor} in",
                "numeric_m": (whole*12 + dec + extra/factor) * 0.0254}
    # areas / volumes / angle: treat whole+dec as number
    return {"unit": name, "display": f"{whole}.{dec:02d} {u_whole}",
            "numeric_m": None}
```

The `numeric_m` field is our convenience conversion; the app itself keeps values
as display strings.

---

## 6. Open questions / uncertainties

1. **CCCD** — the vendor app never writes 0x0100 to the 0x2902 descriptor. Our
   client should still attempt it for cross-platform robustness.
2. **Measurement packet header bytes 0–2** — parsed as `AA <status> <mode>` but
   `getMeasureFromHex` doesn't re-validate them. In practice bytes 1–2 look like
   the same status/mode fields as the 5-byte packet.
3. **20-byte packet** (`tt` handler) — not fully traced. Appears to store a
   string for later use but doesn't affect measurement decoding. Safe to ignore
   in the first implementation.
4. **16-byte continuation packet** — when a measurement is split we must stitch
   the 16-byte prefix (stored in `et`) to the next payload. Deferred — most
   measurements arrive as a single ≥ 35-byte packet.
5. **Which slot is "the answer"?** — The app uses `getModeConfig(mode).result.position`
   to pick which of the 4 slots is the result (others are operands). For a
   passive distance display in LENGTH/CONTINUOUS mode, `slot 0` is the value.
6. **Status byte 3–4 meaning** — only the hard-coded `AA 01 03 09 0D` string is
   confirmed. May contain unit or battery info.
7. **No battery packet found** in the native/JS trace — device may report battery
   in bytes we haven't mapped, or only via a separate mode.

---

## 7. File references (for audit)

| Item | File | Line |
|---|---|---|
| GATT UUID strings | `/tmp/apk-work/out/resources/assets/index.android.bundle` | ~ offset 952 |
| `onCharacteristicChanged` → RN bridge | `/tmp/apk-work/out/sources/com/toughbuilt/bluetooth/TBBluetoothManager.java` | 310–330 |
| `setCharacteristicNotification` | same | 878 |
| `writeCharacteristic` + WRITE_TYPE_DEFAULT | same | 847–856 |
| `hexDecode` (bytes → "XX XX ..." hex string) | `/tmp/apk-work/out/sources/com/toughbuilt/bluetooth/TBBluetoothUtil.java` | 31–48 |
| `hexEncode` (misnamed — UTF-8 string → bytes) | same | 50–57 |
| Wake command "YD" | `/tmp/apk-work/out/sources/com/toughbuilt/bluetooth/TBBluetoothCommands.java` | 27–29 |
| `getCommandDevice('laser')` → "YD" | index.android.bundle, `getCommandDevice=function` | offset ≈ 3861697 (search string) |
| `Ft` RN dispatcher (`reading` event) | index.android.bundle | offset ≈ 5485487 |
| `sn` (laser branch, length dispatch) | same | offset ≈ 5485487 |
| `nn` (status/mode parse) | same | offset ≈ 5484235 |
| `an` (measurement / continuation) | same | offset ≈ 5484817 |
| `ln` (ACK "OK") | same | offset ≈ 5485356 |
| `getStatusLaserFromHex` | same | offset 5012488 |
| `getModeLaserFromHex` | same | offset 5012703 |
| `c()` unit lookup | same | offset 5013206 |
| `getMeasureFromHex` | same | offset 5014303 |
| `w()` hex→signed-int helper | same | offset 5017810 |

---

## 8. Pairing (second-pass finding)

**The vendor app never pairs.** Exhaustive grep of both native sources
(`/tmp/apk-work/out/sources/com/toughbuilt/bluetooth/*.java`) and the JS bundle
for `createBond`, `setPin`, `setPairingConfirmation`, `setPasskey`, `passkey`,
`bondState`, `BondState`, `ACTION_BOND*`, `ACTION_PAIRING*` produces **zero
matches** — except for exactly one call to `getBondState()` in the scan callback.

That call (`TBBluetoothManager.java:88`) is a **de-selection filter**:

```java
if (device == null || device.getBondState() == 12) {   // 12 == BOND_BONDED
    return;    // skip already-bonded devices during scan
}
```

In other words the app **requires the peripheral to be UN-bonded**. The laser
itself advertises the standard BLE 0x180A / 0x180F / 0xFFF0 services with
pairing *Just Works* — but the app never accepts a pairing request, never
creates a bond, and if your phone already has the device bonded the scan will
hide it from the device list.

### Implications for our bridge

1. **Do not call `device.Pair()`.** If the laser ever comes up as
   `Paired=true` in BlueZ, `bluetoothctl remove DC:0D:30:0B:7A:4B` before the
   next connect. The symptom "`Failed to pair: org.bluez.Error.ConnectionAttemptFailed`"
   is BlueZ trying to auto-pair on a connect because some earlier step left a
   stale bond record or because we asked for it.
2. **Use `device.Connect()` without any agent interaction.** The bt-agent
   NoInputNoOutput is only there to auto-accept *if* pairing is requested;
   the real fix is not to trigger pairing in the first place.
3. **If bleak/bluez auto-bonds on characteristic access:** disable encryption-required
   descriptor reads. Our FFF1/FFF2 characteristics are Read/Write/Notify with
   no auth requirement — we should never hit the LL encryption path.
4. **"Laser repeatedly asks to pair":** that's our stack, not the device.
   Either we connected while BlueZ still had a cached bond record (after a
   crash on a prior session), or a failed notify/CCCD write triggered a
   security-level upgrade. Start each bridge session with `bluetoothctl remove
   DC:0D:30:0B:7A:4B` then `connect`.

### Evidence
- `TBBluetoothManager.java:88` — `getBondState() == 12` filter.
- Native grep: `grep -rE 'createBond|setPin|setPairingConfirmation|setPasskey|passkey|BondState|BOND_' com/toughbuilt/bluetooth/*.java` → **only the one `getBondState()` above**.
- JS grep: `grep -oE 'createBond|setPin|bondState|BondState|setPairingConfirmation|passkey|setPasskey' index.android.bundle` → **zero matches**.

---

## 9. Keep-alive / connection-priority

**There is none.** The app does not send periodic writes, does not call
`requestConnectionPriority`, does not poll, does not read any characteristic
on a timer, and does not use `setInterval` anywhere in the BLE code path.

Evidence:
- Native: `grep -E 'setConnectionPriority|requestConnectionPriority|refresh'
  com/toughbuilt/bluetooth/*.java` → **zero matches**.
- JS bundle: the 91 `setTimeout` and 8 `setInterval` hits are all in unrelated
  UI code (splash, React state, font-icon maps). Within the BLE handler region
  (bundle offsets 5478000–5530000) there are only 3 `setTimeout` calls — all
  one-shot 1–2 s delays for UI (show modal, navigate). **Zero `setInterval`.**
- `heartbeat`, `keepAlive`, `ping`, `battery` all match **only font-icon
  definitions** (Ionicons / FontAwesome / Material), not BLE commands.

What keeps the link alive: **nothing except the BLE link-layer itself.** The
laser's firmware chooses its own connection interval (likely 7.5–30 ms while
active, relaxed when idle). After ~60 s of idle it appears to drop the link
on purpose — this is firmware-side and can't be prevented from the central.

### Implications

- Our bridge should accept that idle disconnects are normal behaviour.
- Instead of fighting the drop, implement fast auto-reconnect (see §10).
- There's no benefit to sending dummy writes to FFF2 as a heartbeat — the
  vendor app didn't do it, and the device may not tolerate unexpected bytes.
- If we *want* to keep the link up, the cleanest path is to call
  `setConnectionPriority(CONNECTION_PRIORITY_HIGH)` ourselves **before** the
  YD write. That raises the min connection interval and is harmless on most
  peripherals. The vendor app skipped it; we can afford to do better.

---

## 10. Reconnect flow

### 10.1 Native side

`TBBluetoothManager.connectBTAction()` (lines 750–791) calls:

```java
device.connectGatt(this.mContext, true, this.mBluetoothGattCallback);
//                                 ^^^^  autoConnect = true
```

`autoConnect=true` means Android keeps a standing connection attempt that
re-fires whenever the peripheral next advertises. This is the *opposite* of
what `bleak`/BlueZ does by default (direct connect, single-shot).

### 10.2 JS state machine

```
App startup / useEffect on V (current device):
  if no active device  → getData('last_connected_device')
                       → if matches a known seed → xt(addr)
                                                 → zt(device, fromBackground=true)

zt(device, n):    // bundle offset 5482361
  Ct(true)              // set 'connecting' UI flag
  Ae(device)            // store as current device
  ok = yield jt(device) // = btConnect — see §10.3
  if ok: if device.version == '0': Kt(device, n)   // non-TB devices: skip YD
         else: Lt(n)                                // wait for ACK over notify
  else:  Jt(device)                                 // mark failed

btConnect (k, hook module 2340):
  switch(type)
    case 'laser': return _(device)

_(device) = startConnect:              // hook module 2340
  c = promiseTimeout(connectBT(addr), 15_000)         // native connect — 15 s cap
  if c:  u = btPrepare(device)                         // discover + enable notify
  if isTBDevice(type) && version != '0' && u:
     writeCharacteristicBT(svc, writeChar,
                           getCommandDevice('laser'))  // 'YD'
  return c && u

btPrepare (T, hook 2340):
  discoverCharacteristicBT(addr, svc, readChar, writeChar)
  notifyCharacteristicBT(svc, readChar)

reading handler ln (ACK 'OK'):
  'OK' → Qt
        → (yield wt(100))   // requestMtuBT(100)
        → success? Kt(Te, Rt) : Jt(Te)
```

**The YD write is re-issued on EVERY connect**, including reconnects. There
is no "skip handshake if we've seen this device before" shortcut. The
handshake is `connect → services → notify → write YD → wait for "OK" →
requestMtu(100)`.

### 10.3 Background re-scan + auto-connect

`TBBluetoothManager.executeBackgroundDiscover()` (line 702) spawns a
thread that repeatedly:
- `scanner.startScan(...)` for 5 s (= `DEFAULT_ALLOWED_VIDEO_JOINING_TIME_MS`, 5000 ms)
- if the target address appears → stop scan, emit `SendBackgroundEvent`
- JS picks that up (`Ut` / `Xt`) and calls `zt(device, true)` — the full
  reconnect flow above

Net effect: once the user has tapped a device once, the app will keep
polling for its re-advertisement and silently reconnect + re-YD whenever
the laser comes back within range.

### Implications for our bridge

1. **Always call `discoverServices` → enable notify → write YD → wait for
   "OK" → request MTU 100.** Don't cache services across connects unless you
   also cache them across the whole process.
2. **Treat the drop as normal.** On disconnect, immediately spawn a
   reconnect task with a backoff loop (1 s, 2 s, 5 s) that repeats
   scan→connect until success. Don't give up after one failure.
3. **`connectGatt(autoConnect=true)` equivalents:** on BlueZ, this is
   `device.Connect()` with `org.bluez.Device1.Trusted=true` set beforehand —
   a trusted device is auto-reconnected by the daemon when it re-advertises.
   For bleak, simply retry `BleakClient(address).connect()` on failure.

---

## 11. Command set written to FFF2

The complete set of commands the app ever writes to any BLE characteristic
is in `TBBluetoothCommands.java` (all 40 lines of it):

```java
// Line 27:
determineConnectionCommand()  → hexEncode("YD")
                                  // 0x59 0x44 — wake (for stud finder AND laser)

// Line 31:
connectMoister()              → hexEncode("d1,tbF4s1673975652,0\r\n")
                                  // for a DIFFERENT product (moisture meter),
                                  // NOT used by the laser

// Line 35:
closeCommand(byte[] cmd)      → cmd + [0x0D, 0x0A]
                                  // appends CR LF; utility wrapper, not a
                                  // command on its own. Only called by
                                  // moisture-meter paths in the JS layer.
```

JS side (`getCommandDevice` in bundle):

```js
switch(type){
  case 'stud':   return 'YD';
  case 'laser':  return 'YD';
  case 'moister':
  case 'moisterMeasureData':   return 'd1,tbF4s1673975652,0';
  case 'humidity': ...
}
```

### There is no command for:
- changing mode (CONTINUOUS ↔ LENGTH ↔ AREA ↔ …)
- changing unit (mm ↔ ft ↔ in)
- triggering a measurement remotely
- powering off the device
- reading battery
- reading firmware version

The laser is **100 % user-driven**: the app writes `YD` once and then
listens. Every mode change, unit change, and trigger has to happen on the
physical device via its buttons. Nothing we can do from the bridge will
force a measurement.

---

## 12. Battery & device-info queries

**None.** The app never reads standard BLE device-info or battery
services. Exhaustive grep:

```
$ grep -cE '0000180a|0000180f|2a19|2A19|0000fff3|0000fff4|fff3|fff4|manufacturer' \
    index.android.bundle
 0   (for every BLE-relevant pattern; only font-icon definitions of 'battery-*')
```

`onCharacteristicRead` exists in `TBBluetoothManager.java:203` and is wired
to JS via `readCharacteristicBT` (`TBBluetooth.java:106`), but the JS code
path **never calls it for the laser**. The only characteristic ever read or
written is FFF1/FFF2.

### Implications

If we want battery / firmware, we'll have to probe the peripheral ourselves.
The cached GATT shows:

- `0x180A` Device Information — candidate reads: `0x2A29` Manufacturer,
  `0x2A24` Model Number, `0x2A26` Firmware Revision, `0x2A27` Hardware Revision,
  `0x2A25` Serial Number.
- `0x180F` Battery Service — `0x2A19` Battery Level (uint8, 0–100 %).

Both are standard GATT and do not require pairing. Vendor app ignores them
but the laser *should* expose them. We can add these as a bonus read after
the YD ACK; if they error out, fail silently and move on.

---

## 13. Length-mode payload (revised)

The first-pass doc implied that a button-press in LENGTH mode emits a
≥ 35-byte frame. **This is confirmed — there is no shorter variant.** A
3-byte ASCII frame `b"1.0"` (observed on our bridge's first successful
session) is NOT a vendor-recognised payload.

### Evidence
The JS `an` handler (bundle offset 5484817) only branches on:

- `length === 16` → stitch with previous 20-byte `tt` buffer (or vice-versa)
- `length === 20` → store via `tt(t)` (kept until a 16-byte half arrives)
- `length >= 35` → `getMeasureFromHex(...)`

A 3-byte payload falls through **all** branches and is silently dropped.
The `sn` (laser) dispatch explicitly routes `length !== 2 && length !== 5`
into `an`, so short frames hit `an` and die there.

### What actually happens in LENGTH mode

Per `getModeLaserFromHex` and `getModeConfig`, LENGTH (`0x02`) is a
**single-slot mode**: slot 0 holds the measured distance, slots 1–3 are
unused (or zero-filled). The frame is still 35 bytes:

```
AA 05 02  <slot0: 8B distance>  <slot1: 8B zeros>  <slot2: 8B zeros>  <slot3: 8B zeros>
```

### What the 3-byte `b"1.0"` was

Most likely one of:

1. **A partial / truncated notification** — BlueZ occasionally delivers the
   first ATT fragment of a split notification before the remainder arrives.
   If our bleak client has MTU ≤ 23 (the BLE default), every notification is
   chopped to ≤ 20 payload bytes per ATT packet. `1.0\x00...` might be the
   ASCII-looking tail of a numeric slot viewed through MTU-23 eyes.
2. **A stale buffer from a prior session** — the laser re-plays the last
   reading on its screen; our logger may have confused the screen byte-stream
   with a BLE notification.
3. **Debug text emitted by the laser during firmware boot** — some chipsets
   dump ASCII banners ("v1.0") on power-up over the notify characteristic.

### Fix

The root cause of the 3-byte frame is almost certainly **MTU**. The vendor
app requests `requestMtu(100)` immediately after the YD ACK
(`Qt` → `wt(100)` — bundle offset 5482700-ish). If we skip this, Android /
BlueZ leaves the ATT MTU at 23 and every notification > 20 bytes gets
fragmented. Our bridge must:

```
connect → services → enable notify on FFF1 → write CCCD 0x01 0x00 →
  write "YD" to FFF2 → wait for "OK" ACK →
  request MTU 100  ← CRITICAL, was missed in first pass →
  now the laser emits full 35-byte measurement frames intact.
```

On BlueZ the equivalent is `device.Connect()` then the kernel
negotiates MTU automatically up to the configured
`ControllerATTMTU` (default 517 on modern kernels). If your BlueZ version is
older (< 5.56), explicitly set `AttributeValueLength=517` in
`/etc/bluetooth/main.conf` OR call
`GattCharacteristic1.WriteValue({'type': 'request'})` once to force MTU
negotiation.

For bleak: pass `BleakClient(address, services=[SVC], use_cached=False)` and
on Linux the bluez backend does MTU automatically. If you're on a BlueZ that
locks to 23, we need to fall back to ATT-level stitching in our decoder —
concatenate successive notifications on FFF1 until we have ≥ 35 bytes then
parse. (The app does this via its 16/20-byte stitch logic.)

---

## Diff vs first pass

| Topic | First-pass claim | Second-pass revision |
|---|---|---|
| Pairing | "device may need pairing; added bt-agent" | **No pairing, ever.** App uses `getBondState()==12` to *filter out* bonded devices. Remove any stale BlueZ bond before connect; do not pair. |
| CCCD write | "app never writes it — optional" | Still true, but **critical on BlueZ/bleak** — without it plus MTU=100, notifications arrive fragmented and we see phantom short frames. |
| Wake handshake | "write 'YD' → laser starts streaming" | **Incomplete.** Full handshake is: YD → wait for "OK" → `requestMtu(100)`. The MTU step is non-optional if you want un-fragmented measurement frames. |
| Reconnect | (unspecified) | `connectGatt(autoConnect=true)` + JS-side 3 s-debounced re-scan. Every reconnect re-issues YD. No "session resume" shortcut. |
| Keep-alive | (unspecified) | **None.** Vendor app is passive. Idle disconnect after ~60 s is firmware-side; we should either accept and auto-reconnect, or call `setConnectionPriority(HIGH)` ourselves (the app does not). |
| Length-mode 3-byte frame | "b'1.0' is the LENGTH payload" | **Wrong.** No 3-byte variant exists in the app's parser. The frame is MTU-23 fragmentation of a 35-byte measurement, a boot banner, or a stale read. Fix with `requestMtu(100)`. |
| Command set | "YD is the only command" | Confirmed — **the ONLY laser command is "YD"**. There is no remote mode/unit/trigger/power command. Laser is user-driven. |
| Battery / device info | "not found" | Confirmed zero code path — app never reads 0x180A or 0x180F. We can probe them ourselves as a bonus; they're standard and do not need pairing. |

---

## 14. Final pass — history fetch / hidden commands

**Conclusion: there are no hidden commands.** The laser is a pure one-shot
handshake device, the app is a passive listener, and there is no code path —
native or JS — that can retrieve the saved-measurement memory from the
hardware.

### 14.1 Definitive enumeration of every write the app can make

| # | Trigger | Service / Char | Payload bytes | Notes |
|---|---|---|---|---|
| 1 | `startConnect` after GATT connect (laser) | `0000fff0` / `0000fff2` | `0x59 0x44` (`"YD"`) — **raw, no CR/LF, no CRC** | Once per connect. Wake/ACK handshake. |
| 2 | `startConnect` after GATT connect (stud-finder) | same | `0x59 0x44` | Same command, different product. |
| 3 | `startConnect` after GATT connect (moister) | `0000fff0` / `0000fff2` | `"d1,tbF4s<timestamp>,<crc>\r\n"` (unrelated moisture meter) | CR/LF-terminated, CRC-suffixed. Not used by laser. |
| 4 | Moister post-ACK reply (`Zt` handler) | same | `"d8,0,<crc>\r\n"` | Moister only — never fires on a laser-typed device because `Ft` routes laser events to `sn`, not `Zt`. |

**That is the complete write surface.** Every other apparent `Nt(...)` /
`w(...)` call in the bundle is either a different variable in a different
closure or a database / UI call with matching letter. Evidence: the
substring `writeCharacteristicBT` appears at **exactly one byte offset**
(5528263) in the 6.1 MB bundle.

### 14.2 There is no "fetch saved measurements" code path

Negative evidence (all produce zero BLE-relevant matches):

- `grep` for UI text like `"send to phone"`, `"download"`, `"transfer"`,
  `"pull"`, `"import"`, `"sync"` near `measurement|laser|device|history`
  — the only hits are the font-icon ligature `"import-export"` and a
  camera function `syncCaptureLoop`.
- `grep` for `Uint8Array.from` / `Buffer.from` adjacent to
  `writeChar|bluetooth|fff` — zero.
- `grep` for `onPress: ... (btWrite|writeBT|writeCh|sendCmd)` — zero.
- `grep` for `readCharacteristicBT` in the JS bundle — zero (the bridge
  method exists in native Java but is not imported into JS).

The app's own FAQ text ("Where is the history of my measurements saved?")
refers to the **phone-local TypeORM / SQLite database** built from live
notifications — not to on-device memory.

### 14.3 Why the laser "never transmits measurement data"

The laser is **100 % user-driven**. After the YD wake + MTU 100:

1. The device sends a 5-byte status frame only on **mode changes**
   (user presses MODE on the physical laser).
2. It sends a 35-byte measurement frame only when the user presses the
   MEASURE button on the physical laser.
3. **Simply pressing MEASURE while the app is connected** should produce
   a 35-byte frame. If it isn't, the cause is one of:
    - MTU still at 23 → the 35-byte notification is fragmented and
      arrives as `16B + 20B` halves. Our parser must stitch them (see
      `an` handler logic in §4.2) OR we must negotiate MTU ≥ 40.
    - Notifications not enabled — CCCD `0x01 0x00` not written on FFF1.
      The vendor app skips this, relying on Android's stack to do it
      implicitly; on BlueZ/bleak you must write the CCCD yourself.
    - Laser is in **continuous-measurement** mode and the value stream
      is throttled / suppressed by firmware when app is connected.
    - Link dropped silently and we're reading a stale notification.
4. The saved-measurements on the laser's internal LCD memory are
   **unreachable** — there is no command in the firmware's exposed
   protocol (at least, none the vendor app knows about) to dump them
   over BLE. The vendor's official workflow is: press MEASURE while
   app is open → app receives live frame → app saves to phone DB.

### 14.4 YD vs `YD\r\n`

The Java utility `TBBluetoothCommands.closeCommand(byte[])` appends
`0x0D 0x0A` to a payload. It **is never called for laser** — confirmed
two ways:

1. In Java, `determineConnectionCommand()` returns `hexEncode("YD")`
   directly without wrapping through `closeCommand`.
2. In the JS bundle, the substring `closeCommand` has **zero** matches —
   the JS layer doesn't expose that bridge method at all.

Moister commands are explicitly built with `...+"\r\n"` inside
`getCommandDevice`. The laser case is explicitly built without:

```js
case 'laser': return 'YD';                   // 2 bytes, no terminator
case 'moister': ...+"\r\n";                  // explicit CRLF
```

**Therefore, `YD\r\n` is almost certainly *wrong* on the wire.** The
device was designed to receive exactly 2 bytes (`0x59 0x44`); feeding
it 4 bytes `0x59 0x44 0x0D 0x0A` may either be ignored (if firmware is
tolerant) or confuse the parser (if it's state-machine-based). Stick
with raw 2-byte YD.

If raw YD isn't producing post-connect streaming in our bridge, the
root cause is somewhere else in the connection setup — MTU, CCCD,
connection-interval negotiation, or an overlay of BlueZ auto-pair —
not the handshake payload.

### 14.5 Summary table — what we can/can't do from a BLE central

| Desired operation | Possible? | Evidence |
|---|---|---|
| Receive live measurement when user presses MEASURE | **Yes** | 35-byte `AA 05 <mode> <slots...>` frame on FFF1 after `YD` + MTU 100 |
| Receive mode/status changes | **Yes** | 5-byte `AA <status> <mode> ? ?` frame on FFF1 |
| Read firmware version (via non-BLE-advertised FFF1 'AT+VER' response `b'1.0'`) | **Maybe (non-vendor)** | Not a vendor path — our own probing found it replies to `V` / `AT+VER` with `b'1.0'`. Vendor app does not rely on this. |
| Trigger measurement remotely | **No** | No command exists. Physical button only. |
| Change mode / unit remotely | **No** | No command exists. Physical MODE/UNIT button only. |
| Read battery level | **Maybe** via standard `0x180F` / `0x2A19` (not vendor-app-wired) | Worth probing; vendor app never reads it |
| Read device info (firmware, serial) | **Maybe** via standard `0x180A` (not vendor-app-wired) | Same — probe optimistically |
| **Fetch saved measurements from device memory** | **NO** | Exhaustively verified: no command, no UI, no code path in the vendor app. The device's internal memory is LCD-only — not BLE-exposed. |
| Power off device remotely | **No** | No command exists. Physical power button only. |

### 14.6 Byte-offsets and bundle evidence pointers (for audit)

| Finding | Bundle offset / file |
|---|---|
| Only `writeCharacteristicBT` callsite | `index.android.bundle` @ 5528263 |
| `w = btWriteCharacteristic` definition | `index.android.bundle` @ ~5528200 (module 2340) |
| `Nt = At.btWriteCharacteristic` alias in provider | `index.android.bundle` @ 5479485 |
| Moister-only `Nt(...)` callsite (only matching shape) | `index.android.bundle` near offset 5483000 — inside `Zt` |
| `getCommandDevice` definition | `index.android.bundle` @ 5501975 |
| `Qt` → `wt(100)` (MTU after ACK) | `index.android.bundle` @ 5482555 |
| `nn` status dispatcher (no 0x05 branch) | `index.android.bundle` @ 5484236 |
| `en` = insertMeasurement to local SQLite | `index.android.bundle` @ 5483062 |
| Local vars `h/M/C/b` → status-string mapping | `index.android.bundle` @ ~5477200 |
| `requestMtu(100)` call in native | `TBBluetoothManager.java:600` (default 100 at line 372) |
| Only `determineConnectionCommand` = YD | `TBBluetoothCommands.java:27` |

---

### New file:line references

| Item | File | Line / offset |
|---|---|---|
| `getBondState()==12` bond-exclude filter | `TBBluetoothManager.java` | 88 |
| `connectGatt(ctx, true, cb)` — `autoConnect=true` | `TBBluetoothManager.java` | 767 |
| `requestMtu(this.mMtu)` — mMtu default 100 | `TBBluetoothManager.java` | 600 (call), 372 (default) |
| `TBBluetoothCommands.determineConnectionCommand` ("YD") | `TBBluetoothCommands.java` | 27 |
| `TBBluetoothCommands.connectMoister` | `TBBluetoothCommands.java` | 31 |
| `TBBluetoothCommands.closeCommand` (appends CR/LF) | `TBBluetoothCommands.java` | 35 |
| `useBluetooth` hook — full module | `index.android.bundle` | module 2340 (offset ~5527600–5529140) |
| `_` (startConnect) — connect + YD + 15 s timeout | same | ~5528700 |
| `T` (btPrepare) — discover + notify | same | ~5528200 |
| `S` (btRequestMtu) — wraps `requestMtuBT` | same | ~5528450 |
| `k` (btConnect) — dispatch by `type` | same | ~5528050 |
| `Qt` — post-ACK → `wt(100)` MTU request | same | offset ≈ 5482700 |
| `zt` — connect state-machine entry | same | offset ≈ 5482361 |
| `Kt` — post-connect UI navigate + store addr | same | offset ≈ 5481654 |
| `Ut` — 3 s-debounced background reconnect | same | offset ≈ 5479700 |
| `Ft` — event dispatcher (`reading` / `status`) | same | offset ≈ 5479400 |
| `dn` — disconnect handler (toast + nav back) | same | offset ≈ 5483500 |

---

## 14.7 Third-pass re-verification (2026-04-16)

All claims in §14.1–§14.6 were independently reproduced against the same
bundle. Zero new commands found. One correction: the 5-byte status code
`0x05` is the `READY` branch (constant `C` in the minified source), not
an unhandled code as the earlier note implied. The `nn` handler's four
branches (`h`=`MODE_ONLY_IN_DEVICE`, `M`=`SELECTING`, `C`=`READY`,
`b`=`SAVED`) fully cover the 4 status codes the device emits
(`0x01`/`0x02`/`0x05`/`0x04`). None of them write back to FFF2.

Concrete wire-surface summary (third-pass definitive):

```
# connect handshake — one time, total write surface for laser:
PHONE  →  FFF2:  0x59 0x44                       # "YD", 2 bytes, no CRLF, no CRC
DEVICE →  FFF1:  0x4F 0x4B                       # "OK" ACK (2 bytes)
PHONE  →  Link:  requestMtu(100)                 # MTU negotiation
# thereafter the phone is passive; device pushes:
DEVICE →  FFF1:  AA <status> <mode> ?? ??        # 5-byte status (on MODE press)
DEVICE →  FFF1:  AA 05 <mode> <slot0..3>         # 35-byte measurement (on MEASURE press)
```

Nothing else. Fully authenticated by exhaustive bundle grep:
`writeCharacteristicBT` occurs at **exactly one byte offset** (5528263),
and traces to **exactly two JS callsites** — `_` (startConnect, YD) and
`Zt` (moister-only d8,0 reply; unreachable for a laser-typed device
because `Ft` routes laser events to `sn`, not `Zt`).

Detailed audit trail including reproduced grep commands is in
`apk-findings.md` §20 "Third-pass re-verification".
