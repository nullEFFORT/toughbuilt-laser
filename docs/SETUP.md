# Detailed setup

End-to-end instructions for both deployment paths. Pick the one that fits.

---

## Path A — Unbrick the official app on your phone

The official ToughBuilt Connect app rejects all logins because the auth
backend is offline. We stand up a stub locally, redirect DNS, and the app
believes it logged in.

### A1. Prerequisites

- A machine on your LAN that can run Docker (a small Linux box, NAS,
  Raspberry Pi 4+, etc.)
- A LAN-wide DNS resolver you control (AdGuard Home, Pi-hole, pfSense
  with Unbound, OPNsense, your router's custom DNS, etc.)
- The phone(s) you want to unbrick on the same WiFi as the DNS resolver
- A free static IP for the stub on your LAN

### A2. Run the auth-stub

```bash
git clone https://github.com/<owner>/tbconnect-revival
cd tbconnect-revival/auth-stub
docker compose up -d
```

The stub binds **port 443** of the host network. If the host already
serves something on 443, give the stub its own LAN IP via Docker's
`ipvlan` or `macvlan` driver. Example for a host with the BT adapter at
192.168.1.9 free:

```yaml
# auth-stub/compose.yaml — uncomment the networks section
networks:
  br0:
    external: true
services:
  auth-stub:
    networks:
      br0:
        ipv4_address: 192.168.1.9
```

(How you create `br0` is OS-specific — search "Unraid macvlan", "Docker
ipvlan host network", etc.)

A self-signed CA is generated on first start and persisted to
`./certs/`. The CN is `app.tbconnect.toughbuilt.com`.

### A3. Add the DNS rewrite

Tell your DNS resolver to override `app.tbconnect.toughbuilt.com`.

**AdGuard Home** (web UI): *Filters → DNS rewrites → Add DNS rewrite*
- Domain: `app.tbconnect.toughbuilt.com`
- Answer: `<the stub's LAN IP>`

**Pi-hole**: *Local DNS → DNS Records*

**OPNsense / pfSense**: *Services → Unbound DNS → Overrides*

Verify on a LAN client:

```bash
nslookup app.tbconnect.toughbuilt.com
# should return your stub's LAN IP, not a real address
```

### A4. Install the trust profile on your phone

#### iOS

1. Browse to `http://<stub-ip>/cert.mobileconfig` in Safari.
   *(If the stub is on its own ipvlan IP, you'll typically host the
   profile from a separate small HTTP server, since the stub itself
   only listens on 443. The reference `hub/` service does this.)*
2. Safari prompts: *"This website is trying to download a configuration
   profile"* → **Allow**.
3. Settings shows *"Profile Downloaded"* at the very top → tap →
   **Install** → enter passcode → **Install** again.
4. **The trust step everyone forgets:**
   *Settings → General → About → Certificate Trust Settings* →
   toggle ON the entry for the new CA. Without this, iOS still
   refuses the cert.

#### Android

1. Copy `auth-stub/certs/server.crt` to the phone (email, Drive, USB).
2. *Settings → Security → Encryption & credentials → Install a
   certificate → CA certificate → Install anyway*. Pick the file.
3. The cert lands in **user trust store**. Most apps respect this; if
   the ToughBuilt app uses a `network_security_config.xml` that only
   honours system CAs, you'll need a rooted device to push the CA into
   `/system/etc/security/cacerts/`. (This was NOT required for the
   official ToughBuilt Connect app — it has no pinning.)

### A5. Test on the phone

1. Open the **ToughBuilt Connect** app.
2. Enter any email + password (e.g. `test@example.com` / `password123`).
3. The login completes — you're at the main MENU.
4. Watch `docker logs -f auth-stub` to confirm the request landed.

Once logged in, the app is fully local. It will only contact the stub
again to fetch the user profile or save profile changes; the BLE
features work without any network at all.

---

## Path B — BLE bridge (skip the app)

Goal: connect to the laser yourself, decode notifications, POST them
somewhere useful. No phone or app required.

### B1. Prerequisites

- A Linux host with a USB BLE adapter (any cheap CSR / Intel / Realtek
  adapter works; native bluetooth on a Raspberry Pi works too).
- BlueZ on the host. The bridge container ships its own BlueZ stack and
  runs `bluetoothd` inside, so the host doesn't strictly need it as
  long as the kernel exposes `/dev/hci0`.
- Docker.

### B2. Bring it up

```bash
cd tbconnect-revival
# edit compose.yaml to set HUB_URL to wherever you want notifications
# POSTed (or leave the default — they'll try to hit the hub on
# 127.0.0.1:8787, which is the optional reference consumer)
docker compose up -d ble-bridge
```

The container needs `network_mode: host` and `--privileged` so it can
talk to the BlueZ system bus and bind hci0. Both are set in the shipped
compose file.

### B3. What you should see

```
[entrypoint] starting bluetoothd (ephemeral state)...
[entrypoint] launching bridge.py
INFO ble-bridge scanning for ToughBuilt laser (name contains any of ('165', 'Laser'), 30s)...
INFO ble-bridge connecting to ToughBuilt 165' Laser (XX:XX:XX:XX:XX:XX)
INFO ble-bridge connected (mtu=23)
INFO ble-bridge manufacturer: 'Feasycom'  mtu=185
INFO ble-bridge subscribed to 0000fff1-0000-1000-8000-00805f9b34fb
INFO ble-bridge CMD >> b'YD' (hex=5944) → 0000fff2-0000-1000-8000-00805f9b34fb
INFO ble-bridge ready — press the measure button on the laser
```

Press the measure button on the laser. You will see `OK` ack frames
and 5-byte status frames. **You will not see measurement values.**
Read [`INVESTIGATION.md`](INVESTIGATION.md) §"Hard truth" for why.

### B4. Catching the notifications elsewhere

The bridge POSTs each notification to `${HUB_URL}/api/measurement`
with a JSON body like:

```json
{
  "value_m": null,
  "raw_hex": "aa0102070a",
  "char_uuid": "0000fff1-0000-1000-8000-00805f9b34fb",
  "ts": 1776387900.123,
  "decoded": {"kind": "status", "status": "READY", "mode": "LENGTH", ...}
}
```

Point `HUB_URL` at any service that wants to consume them. The reference
consumer in `hub/` is wired up for OpenSCAD live-reload; gut it and
keep just `POST /api/measurement` if you only want to log.

---

## Path C — Both, plus the OpenSCAD hub

```bash
docker compose up -d
```

Brings up everything — auth-stub, ble-bridge, openscad-hub. The hub web
UI lives at `http://<host>:8787/`. You won't get measurement values
unless someone at ToughBuilt ships a firmware update to the laser, but
the rest of the pipeline is verified working.

---

## Tearing it all down

```bash
docker compose down -v        # stops + removes containers + named volumes
```

Remove the iOS profile via *Settings → General → VPN & Device Management →
ToughBuilt Stub CA → Remove Profile*.

Remove the AdGuard / Pi-hole / Unbound rewrite.

Remove the user CA on Android via *Settings → Security → Encryption &
credentials → User credentials*.
