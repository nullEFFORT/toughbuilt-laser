# tbconnect auth stub

Fake backend for the ToughBuilt Connect Android app. The real host
`app.tbconnect.toughbuilt.com` is dead (DNS NXDOMAIN); this service
impersonates `/api` so the app can log in and reach its main screen.

Meant to sit on the Unraid LAN at **`<STUB_IP>`** (dedicated IP on the
`br0` ipvlan network — the host at `.16` already runs nginx on 443) with a
LAN DNS override (managed separately) pointing
`app.tbconnect.toughbuilt.com` at **`<STUB_IP>`**.

## Bring it up

```bash
cd /home/chad/tools/deck-tool/auth-stub
docker compose -p auth-stub up -d --build
docker compose -p auth-stub logs -f
```

The first boot generates a self-signed cert for
`app.tbconnect.toughbuilt.com` + `<HUB_IP>` into
`/mnt/user/appdata/deck-tool/auth-stub/certs/`. Subsequent boots reuse it.

## Smoke test

```bash
curl -k -v https://localhost/api/login \
  -H 'Content-Type: application/json' \
  -d '{"email":"test@example.com","password":"hunter2"}'

curl -k https://localhost/api/me
```

## Endpoints

Extracted from the minified RN bundle (axios `restClient` at baseURL
`https://app.tbconnect.toughbuilt.com/api`):

| Method | Path | Notes |
|--------|------|-------|
| POST   | `/api/login` | returns `{token, email, name, uuid, ...}` at top level |
| POST   | `/api/register` | same shape as login |
| GET    | `/api/me` | returns `{name, email, ...}` at top level |
| GET    | `/api/user/profile` | full user |
| PATCH  | `/api/user/profile` | merges patch into fake user |
| POST   | `/api/user/email` | email change |
| POST   | `/api/email/verify` | `{success: true, verified: true}` |
| POST   | `/api/password/email` | reset link |
| POST   | `/api/logout` | `{success: true}` |
| POST   | `/api/share/project` | PDF share response |
| POST   | `/api/geolocation/address` | address lookup |
| POST   | `/api/geolocation/reverse` | reverse geocode |
| GET    | `/api/geocode/json` | Google-style geocode (for map UI) |
| DELETE | `/api/delete-account` | `{success: true}` |
| *      | `/*` (catch-all) | `{ok: true, success: true, data: {}}` |

Every request is logged (method, path, headers, body) so if the app hits
an unknown endpoint you'll see it in `docker compose logs` and can add a
proper handler.

## The TLS problem

Android 7+ does **not** trust user-installed CAs by default for app traffic.
Two options:

### Option A — patch the APK (preferred, already on the deck-tool path)

Add a `network_security_config.xml` that trusts user CAs (or trusts the
self-signed cert directly) and reference it from `AndroidManifest.xml`:

```xml
<!-- res/xml/network_security_config.xml -->
<network-security-config>
  <base-config cleartextTrafficPermitted="true">
    <trust-anchors>
      <certificates src="system"/>
      <certificates src="user"/>
    </trust-anchors>
  </base-config>
</network-security-config>
```

```xml
<!-- AndroidManifest.xml -->
<application ... android:networkSecurityConfig="@xml/network_security_config">
```

Then re-sign and reinstall. Once this is in place, adding the stub's cert
to the **user** trust store on the device (or in Android Studio emulator,
`Settings -> Security -> Install from storage`) is enough.

Install the generated cert on the device:

```bash
cp /mnt/user/appdata/deck-tool/auth-stub/certs/server.crt /path/to/push/cert.crt
# then on the device: Settings -> Security -> Encryption & credentials ->
# Install a certificate -> CA certificate
```

### Option B — system CA (root / emulator only)

For an emulator with a writable `/system`:

```bash
HASH=$(openssl x509 -inform PEM -subject_hash_old -in server.crt | head -n 1)
adb root && adb remount
adb push server.crt /system/etc/security/cacerts/${HASH}.0
adb shell chmod 644 /system/etc/security/cacerts/${HASH}.0
adb reboot
```

On a physical device this requires root + Magisk's "Move Certificates" or
the APK patch in Option A.

## Stop / rebuild

```bash
docker compose -p auth-stub down
docker compose -p auth-stub up -d --build
```

## Files

- `app.py` — FastAPI server, cert generator, request logger
- `Dockerfile` — python:3.12-slim + FastAPI + uvicorn + cryptography
- `compose.yaml` — runs as compose project `auth-stub`, binds host :443
- cert store: `/mnt/user/appdata/deck-tool/auth-stub/certs/`
