# Investigation log — TB-H2-LM-165-BT and the ToughBuilt Connect app

> Reverse-engineering trail for the ToughBuilt TB-H2-LM-165-BT laser
> distance measurer, written so the next person doesn't have to repeat
> the dead ends.

## TL;DR (read this first)

1. The laser uses a **Feasycom FSC-BT986** BLE module configured as a
   transparent serial bridge over GATT (service `0xFFF0`, notify char
   `0xFFF1`, write char `0xFFF2`).
2. The official app sends exactly **one** command, ASCII `"YD"`
   (`0x59 0x44`), with no terminator, with-response.
3. The laser firmware only emits three things in response to anything:
   `OK` ack (`0x4F 0x4B`), a 5-byte status frame `AA <status> <mode>
   <unit?> <unit?>`, and a 3-byte ASCII `"1.0"` (firmware version).
4. **No client — including the official app — can extract measurement
   values from this firmware over BLE.** The 35-byte slot-based
   measurement frame the JS bundle is wired to decode (and that this
   doc fully documents) is never emitted by this device.
5. ToughBuilt's auth backend at `app.tbconnect.toughbuilt.com` is
   offline; the company is in serious financial distress (Nasdaq
   delisted June 2024, going-concern warning). No firmware update is
   coming.
6. The app can be unbricked locally (this repo's `auth-stub/`); doing
   so confirms the iOS app exhibits identical BLE behaviour (i.e. the
   bug is not in the app, it's in the laser firmware).

## Hard truth

> The device firmware is a partial implementation. The vendor wrote
> the parser for a 35-byte format on the app side, then shipped the
> hardware with a firmware that doesn't emit it. Without a firmware
> update — which there is no path to obtain or install — this hardware
> is read-only-on-its-own-screen.

---

## Timeline of investigation

### 1. The original problem

Goal: drive an OpenSCAD parametric model from laser measurements.
Windows' Bluetooth stack would not reliably pair with the laser, so the
plan became: connect from a Linux host (BlueZ + bleak), receive
measurement notifications, push them into an OpenSCAD `.scad` file via
HTTP, and let the OpenSCAD watch-and-rebuild loop do the rest.

### 2. First-pass assumption: vendor-documented protocol exists

We assumed the official ToughBuilt Connect app on the App Store /
Play Store knew how to drive the device, and the protocol just needed
to be extracted from the APK.

A first pass through `com.tbconnectv2` v1.1 (decompiled with `jadx`)
yielded:

- **Service UUID:** `0000fff0-0000-1000-8000-00805f9b34fb`
- **Notify char (FFF1):** `0000fff1-0000-1000-8000-00805f9b34fb` —
  enable with CCCD `0x0100`
- **Write char (FFF2):** `0000fff2-0000-1000-8000-00805f9b34fb` —
  WRITE_TYPE_DEFAULT (with response)
- **Wake handshake:** ASCII `"YD"` (`0x59 0x44`) sent once after
  enabling notifications
- **Notification dispatch by length:** 2 → ack (`OK`), 5 → status
  frame, 16/20 → measurement fragment halves, ≥35 → measurement
- **Measurement format:** `AA 05 <mode> <slot0:8B> <slot1:8B>
  <slot2:8B> <slot3:8B>` — each slot encodes unit code + sign +
  big-endian whole part + decimal/extra bytes. Full decoder in
  [`protocol.md`](protocol.md) §5.

### 3. First success — and immediate confusion

Bringing the BlueZ stack up inside a container with hci0 passthrough,
running `bridge.py`, we got a **clean GATT handshake**:

```
connected → subscribed FFF1 → wrote YD → received OK ack →
received 5-byte status frame {READY, CONTINUOUS}
```

So far so good. Then we waited for the user to press the measure
button. What we got back wasn't a 35-byte frame. It was three bytes:
`0x31 0x2E 0x30` — ASCII `"1.0"`.

We initially assumed this was BLE MTU fragmentation (the default ATT
MTU is 23 bytes; a 35-byte frame fragments into 16+20+leftover and
"1.0" looked like the leftover ASCII tail of something).

### 4. Second pass — fixing what we thought was the issue

Hypotheses chased and ruled out:
- **MTU fragmentation.** Forced explicit MTU exchange, got 185.
  Subsequent button presses still produced the same 3-byte `"1.0"`.
  Not fragmentation.
- **Missing CCCD write.** Wrote `0x0100` to the CCCD descriptor of
  FFF1 explicitly. No change.
- **Connection priority.** Set high-priority connection parameters.
  No change.
- **Pairing requirement.** The laser's screen prompts the user to
  confirm a pair. We tried with and without a pairing agent, with
  bonded and unbonded states. Outcome:
  - Bonded → next reconnects fail with `ConnectionAttemptFailed`
    (Android app explicitly excludes `getBondState==12` devices —
    confirmed in `TBBluetoothManager.java:88`).
  - Unbonded → reconnects work but laser firmware emits the same
    payloads.
- **Stale BlueZ device cache.** Switched `/var/lib/bluetooth` to
  ephemeral (no volume). Eliminated cache-poison reconnect timeouts
  but didn't change payloads.
- **Wrong wake command.** Probed the entire ASCII `Y[A-Z]` space, plus
  generic AT commands (`AT`, `AT+VER`, `M+`, `MR`, `MEM`, `DUMP`,
  `GET`, `SEND`, …). **Only `V` and `AT+VER` produce a response, and
  the response is the same `"1.0"` we get after a button press.** That
  confirmed `"1.0"` is the device's firmware version, not a measurement.

### 5. Third pass — exhaustive APK re-search

A focused agent traced every byte path in the JS bundle (`com.tbconnectv2`,
`assets/index.android.bundle`, ~6 MB of minified RN):

- `writeCharacteristicBT` exists at exactly **one** byte offset (5528263).
- The only payload ever written to FFF2 for a laser is
  `getCommandDevice('laser')` → `'YD'` → bytes `0x59 0x44`. No CRLF.
- `getCommandDevice` is fully enumerated: 4 cases (`stud`→YD,
  `laser`→YD, `moister`→`d1,tbF4s<timestamp>,0\r\n`,
  `moisterMeasureData`→`d8,0,<crc>\r\n`). No 5th branch.
- Status handler `nn()` has 4 branches (status `0x01/0x02/0x04/0x05`);
  none write back to the device.
- Zero binary command builders (`Buffer.from([…])`, `Uint8Array.from`)
  in the BLE region of the bundle.
- Zero UI strings matching `download|sync|fetch|retrieve|transfer`
  near `measurement|laser|device`.
- `closeCommand` (the `\r\n` wrapper from `TBBluetoothCommands.java`)
  has **zero JS callsites**. It's dead code.
- No OTA / firmware-update functionality. No Nordic DFU UUIDs
  (`fe59`, `1530-1212-efde-…`). No `firmware|OTA|DFU|bootloader`
  strings outside TypeORM SQL boilerplate.

**Conclusion:** the official app talks to the laser identically to
our bridge. The 3-byte `"1.0"` is not a fragment, not a measurement,
not a sequence number — it's the firmware version, repeated as a kind
of heartbeat after each button press.

### 6. Advertisement-packet scan

One last rock left to turn: maybe the laser broadcasts measurements
in BLE advertisement packets (some sensors do this).

60-second passive scan, 75 advertisements captured from the laser:

```
mfr_id=0x0B12  hex=beb9e2300ddc 0100010001010000010100000001
                  └─ MAC reversed ─┘ └── static identity beacon ──┘
```

Every single packet identical. Static identity beacon. No measurement
data leaks via advertisements either.

### 7. Verification: running the actual app

Final step — was there ANY chance the official iOS app did something
our analysis missed? We:

1. Stood up the auth-stub in this repo.
2. DNS-rewrote `app.tbconnect.toughbuilt.com` → stub on the LAN.
3. Installed the stub's CA on the iPhone and trusted it.
4. Logged in with garbage credentials → success → reached the app's
   main menu.
5. Captured every API call from the app to the stub.

The app made **one** call after login (a profile fetch) and then
operated entirely locally. Subsequent BLE behaviour from the iOS app
was identical to what our bridge sees. Same 3-byte `"1.0"`. No magic.

### 8. State of the manufacturer

- ToughBuilt Industries was Nasdaq-delisted in June 2024 for missed
  SEC filings; trades OTC since then.
- "Going concern" auditor warnings active.
- Bankruptcy probability estimated 65–80% by independent analytics.
- Official `toughbuilt.com/connect` page is Lorem-ipsum filler.
- iOS app `ToughBuilt Connect` listed at v1.0.6, last touched
  2024-03-27.

The firmware will not be updated. There is no fix path.

---

## What we learned about the device, in detail

### BLE stack identification

| Field | Value |
|---|---|
| BLE module | Feasycom FSC-BT986 |
| Module firmware | 9.0.6, 2021-12-20 |
| Module hardware revision | 1.3 |
| Manufacturer name (DIS) | `Feasycom` |
| AddressType | `static` (BLE Random Static) |
| Advertised name | `ToughBuilt 165' Laser` |
| BLE roles | Peripheral only |

The FSC-BT986 is a generic transparent BLE-serial module. The "FFF0
service / FFF1 notify / FFF2 write" topology is Feasycom's stock
configuration — many low-cost OEM products use this exact module the
same way. Bytes the laser MCU writes to its UART arrive on FFF1 as
notifications; bytes a client writes to FFF2 arrive on the laser
MCU's UART RX. Pure transparent pipe. The MCU controls everything
about *what* gets sent and *when*.

### What the laser MCU actually emits

After connect → subscribe → write `YD`:

| Trigger | Bytes (hex) | ASCII | Meaning |
|---|---|---|---|
| (after `YD` or any FFF2 write) | `4F 4B` | `OK` | Generic ack |
| (after `YD` or button press) | `AA 01 02 07 0A` | `ª·····` | 5-byte status: `READY` / `LENGTH` mode / unit hints |
| (after `V` / `AT+VER` / sometimes button press) | `31 2E 30` | `1.0` | Firmware version reply |
| **(button press in LENGTH mode)** | **(nothing more)** | — | **No measurement value is sent.** |

Status frame byte breakdown:

```
byte[0]  AA           sync / magic
byte[1]  status code  01=READY  02=SELECTING  04=SAVED  05=STATUS
byte[2]  mode code    01=CONTINUOUS  02=LENGTH  ...  10=LEVEL
byte[3]  ?            possibly current unit (07=FT.x, 0A=cm match unit table)
byte[4]  ?            possibly secondary unit / terminator
```

Compare with the format the JS bundle expects but never receives:

```
byte[0..2]   AA 05 <mode>
byte[3..10]  slot 0  (8 bytes: unit, sign, whole_be32, dec, extra)
byte[11..18] slot 1
byte[19..26] slot 2
byte[27..34] slot 3
```

This 35-byte slot frame is fully decoded in `protocol.md` §5 and the
Python implementation lives in `ble-bridge/laser_decode.py` — wired,
tested, ready. It just never fires for this hardware.

### Pairing behaviour

The Android app's scanner explicitly excludes already-bonded devices
(`getBondState() == 12 // BOND_BONDED`). Translation: this device must
**not** be bonded for the app to pair with it. The "pair?" prompt
that appears on the laser's own screen is the device's own UX
asking the user to accept the connection — it's not a BLE-level
pairing requirement. Accepting it on-device is enough; do not
initiate pairing from the client side.

### Firmware version chip

Sending `V` (single ASCII byte), `AT+VER`, `AT+VER\r\n`, etc., all
return `b"1.0"`. This is most likely a stripped-down implementation
of the Feasycom AT command set OR a custom passthrough by the laser
MCU. Either way it confirms the chip is hearing our writes — when
the laser is asleep we get no `1.0` either.

### Power / sleep behaviour

The laser stays connectable for ~60 seconds after wake, then drops
the BLE link. Pressing any button on the laser appears to wake the
radio. There is no documented keep-alive command in the app
(verified — the app does no periodic writes after the initial
`YD`).

---

## Things that worked

- Self-contained BlueZ stack inside a Docker container (host's
  `/var/run/dbus` is NOT mounted; container runs its own dbus +
  bluetoothd). Avoids fighting Unraid/host BlueZ state.
- Ephemeral `/var/lib/bluetooth` (no persistent volume). The laser
  refuses bonded devices, so persistence actively hurts.
- Forcing MTU exchange via a no-op `read_gatt_char` of the
  manufacturer-name characteristic immediately after connect.
- DNS-rewrite + self-signed CA + stub server to revive the app
  past its dead login.
- Multi-shape login response in the auth-stub
  (`{success, status, code, data, user, token, access_token, …}`
  all in one payload) so it satisfies whatever envelope a given
  client version expects.

## Things that did NOT work (don't repeat these)

- Persisting `/var/lib/bluetooth` across container restarts — leads
  to half-bonded device records that poison reconnects with
  `ConnectionAttemptFailed`.
- Initiating pairing from the BlueZ side (`bluetoothctl pair <MAC>`).
- `bt-agent --capability=NoInputNoOutput` — registers fine, but the
  laser doesn't actually trigger pairing requests we can answer; it
  drops the link instead.
- Sending `YD` with a `\r\n` terminator. The Java `closeCommand` is
  dead code; the laser case in `getCommandDevice` returns 2 raw
  bytes by design. Adding CRLF risks confusing a state machine.
- Probing `YA`, `YB`, …, `YZ`. Initial regex matches in the bundle
  for `'YB'` and `'YY'` were red herrings — they're date format
  tokens (`YY` for 2-digit year) and storage units (`YB` =
  yottabyte). Not BLE commands.
- ASCII commands (`M`, `R`, `MEM`, `MR`, `DUMP`, `GET`, `SEND`,
  `M+`, …). Only `V` and `AT+VER` get a reply, and the reply is
  `b"1.0"`.
- Looking for a 4th BLE service. The device only exposes
  `0x1800` (GAP), `0x1801` (GATT), `0x180A` (Device Information),
  `0xFFF0` (Feasycom transparent serial). No DFU service, no
  battery service.
- Searching the APK for OTA/firmware-update functionality. There is
  none. ToughBuilt did not build a firmware update path.
- Looking for a memory-dump command in the JS bundle. Verified
  exhaustively — there is no UI element or API call that fetches
  saved measurements from the device. The app's "history" UI reads
  from the phone's local SQLite DB only.

---

## Open angles (long shots)

If you want to push further:

1. **Talk to the BLE module directly.** The FSC-BT986 has a fairly
   well-documented host-side AT command set. Most are accessed via
   the module's UART; a few may be exposed over BLE if the laser MCU
   passes them through. Try sending `AT+ADDR`, `AT+NAME`, `AT+SCAN`,
   etc. — if the laser MCU is naive, some may pass through.
2. **Look for a second BLE device.** Some ToughBuilt laser SKUs are
   identical hardware shipped with newer firmware that may expose
   additional commands. If you find a FCC ID variant of this device,
   compare teardown photos.
3. **Buy a tested-working device with documented protocol.** Bosch
   GLM 100C / 50-27 CG, Mileseey P7/T7/DT20, Leica Disto D2/X3 all
   have working open-source BLE projects — drop-in replacements at
   the bridge layer (~50 lines of UUID + decoder swap).
4. **iOS HCI snoop.** If you have a Mac, `PacketLogger` from
   Apple's "Additional Tools for Xcode" captures all BLE traffic
   from the phone. Run the official iOS app captured against this
   laser. If the iOS app — for whatever reason — manages to extract
   data, you'll see the byte sequence that pulls it. We did not have
   a Mac available to confirm this.

If you find anything new, please open an issue or PR on this repo.
