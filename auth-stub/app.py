"""
ToughBuilt Connect auth stub.

Impersonates https://app.tbconnect.toughbuilt.com/api. Real backend is dead
(DNS NXDOMAIN). A LAN DNS override points the domain at this container so the
Android app can log in against fake responses and reach its main screen.

Endpoint shapes were extracted from the minified React Native bundle at
/tmp/apk-work/out/resources/assets/index.android.bundle (grep for `restClient`
and /api/ paths).

Everything returns 200s with predictable fake data. Every request (method,
path, headers, body) is echoed to stdout so we can watch what the app sends.
"""
from __future__ import annotations

import base64
import datetime as dt
import ipaddress
import json
import logging
import os
import secrets
import sys
from pathlib import Path
from typing import Any

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import NameOID
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

# ---------------------------------------------------------------------------
# Logging — dump everything to stdout so the container logs show full requests
# ---------------------------------------------------------------------------
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(message)s",
    stream=sys.stdout,
)
log = logging.getLogger("auth-stub")

# ---------------------------------------------------------------------------
# Cert generation — persisted to disk so we don't churn a new cert every boot
# ---------------------------------------------------------------------------
CERT_DIR = Path(os.environ.get("CERT_DIR", "/certs"))
CERT_HOSTNAME = os.environ.get("CERT_HOSTNAME", "app.tbconnect.toughbuilt.com")
CERT_LAN_IP = os.environ.get("CERT_LAN_IP", "<HUB_IP>")
CERT_FILE = CERT_DIR / "server.crt"
KEY_FILE = CERT_DIR / "server.key"


def generate_self_signed_cert() -> tuple[Path, Path]:
    """Create a self-signed cert for CERT_HOSTNAME + CERT_LAN_IP if missing."""
    if CERT_FILE.exists() and KEY_FILE.exists():
        log.info("Using existing cert at %s", CERT_FILE)
        return CERT_FILE, KEY_FILE

    CERT_DIR.mkdir(parents=True, exist_ok=True)
    log.info("Generating self-signed cert for %s", CERT_HOSTNAME)

    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    subject = issuer = x509.Name(
        [
            x509.NameAttribute(NameOID.COUNTRY_NAME, "US"),
            x509.NameAttribute(NameOID.ORGANIZATION_NAME, "auth-stub"),
            x509.NameAttribute(NameOID.COMMON_NAME, CERT_HOSTNAME),
        ]
    )

    san = [x509.DNSName(CERT_HOSTNAME), x509.DNSName("localhost")]
    try:
        san.append(x509.IPAddress(ipaddress.ip_address(CERT_LAN_IP)))
    except ValueError:
        log.warning("CERT_LAN_IP %r not a valid IP; skipping IP SAN", CERT_LAN_IP)
    san.append(x509.IPAddress(ipaddress.ip_address("127.0.0.1")))

    cert = (
        x509.CertificateBuilder()
        .subject_name(subject)
        .issuer_name(issuer)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(dt.datetime.utcnow() - dt.timedelta(days=1))
        .not_valid_after(dt.datetime.utcnow() + dt.timedelta(days=3650))
        .add_extension(x509.SubjectAlternativeName(san), critical=False)
        .add_extension(
            x509.BasicConstraints(ca=True, path_length=None), critical=True
        )
        .sign(key, hashes.SHA256())
    )

    KEY_FILE.write_bytes(
        key.private_bytes(
            encoding=serialization.Encoding.PEM,
            format=serialization.PrivateFormat.TraditionalOpenSSL,
            encryption_algorithm=serialization.NoEncryption(),
        )
    )
    CERT_FILE.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    os.chmod(KEY_FILE, 0o600)
    log.info("Wrote cert=%s key=%s", CERT_FILE, KEY_FILE)
    return CERT_FILE, KEY_FILE


# ---------------------------------------------------------------------------
# Fake data
# ---------------------------------------------------------------------------
FAKE_UUID = "00000000-0000-4000-8000-000000000001"
FAKE_EMAIL = "user@example.local"
FAKE_NAME = "Deck Tool"


def fake_token() -> str:
    """Return a random base64 string that *looks* like a JWT enough."""
    header = base64.urlsafe_b64encode(b'{"alg":"HS256","typ":"JWT"}').rstrip(b"=")
    payload = base64.urlsafe_b64encode(
        json.dumps({"sub": FAKE_UUID, "email": FAKE_EMAIL}).encode()
    ).rstrip(b"=")
    sig = base64.urlsafe_b64encode(secrets.token_bytes(32)).rstrip(b"=")
    return b".".join([header, payload, sig]).decode()


def fake_user() -> dict[str, Any]:
    return {
        "uuid": FAKE_UUID,
        "id": 1,
        "email": FAKE_EMAIL,
        "name": FAKE_NAME,
        "firstName": "Deck",
        "lastName": "Tool",
        "phone": "",
        "zip": "",
        "country": "US",
        "avatar": None,
        "subscription": {
            "active": True,
            "plan": "pro",
            "expires_at": "2099-12-31T23:59:59Z",
        },
    }


def fake_auth_response() -> dict[str, Any]:
    """Login response that satisfies multiple envelope shapes.

    Hits all the patterns we know clients of this API have used:
      * top-level token + user fields (Android v1.1 pattern from APK)
      * `{success, data:{token,...}, message}` envelope (auth-bypass agent's finding)
      * `{user, token}` two-field shape (common iOS RN convention)
    """
    user = fake_user()
    token = fake_token()
    payload = {
        # top-level (Android-style)
        **user,
        "token": token,
        "access_token": token,
        "refresh_token": token,
        # envelope (newer/iOS-style)
        "success": True,
        "status": "success",
        "code": 200,
        "message": "ok",
        "data": {**user, "token": token, "access_token": token, "user": user},
        # also expose user separately
        "user": user,
    }
    return payload


# ---------------------------------------------------------------------------
# FastAPI app
# ---------------------------------------------------------------------------
app = FastAPI(title="tbconnect-auth-stub")


@app.middleware("http")
async def log_everything(request: Request, call_next):
    body = await request.body()
    hdrs = {k: v for k, v in request.headers.items()}
    try:
        body_decoded: Any = json.loads(body) if body else None
    except Exception:
        body_decoded = body.decode("utf-8", errors="replace")
    log.info(
        "REQ %s %s headers=%s body=%s",
        request.method,
        request.url.path,
        json.dumps(hdrs),
        json.dumps(body_decoded) if body_decoded is not None else "null",
    )
    response = await call_next(request)
    log.info("RES %s %s -> %s", request.method, request.url.path, response.status_code)
    return response


# ---- known endpoints ------------------------------------------------------


@app.post("/api/login")
async def login() -> JSONResponse:
    return JSONResponse(fake_auth_response())


@app.post("/api/register")
async def register() -> JSONResponse:
    return JSONResponse(fake_auth_response())


@app.get("/api/me")
async def me() -> JSONResponse:
    return JSONResponse(fake_user())


@app.get("/api/user/profile")
async def user_profile() -> JSONResponse:
    return JSONResponse(fake_user())


@app.patch("/api/user/profile")
async def patch_profile(request: Request) -> JSONResponse:
    body = await request.body()
    try:
        patch = json.loads(body) if body else {}
    except Exception:
        patch = {}
    return JSONResponse({**fake_user(), **patch})


@app.get("/api/user/email")
@app.post("/api/user/email")
async def user_email(request: Request) -> JSONResponse:
    body = await request.body()
    try:
        patch = json.loads(body) if body else {}
    except Exception:
        patch = {}
    return JSONResponse({**fake_user(), **patch, "success": True})


@app.post("/api/email/verify")
async def email_verify() -> JSONResponse:
    return JSONResponse({"success": True, "verified": True})


@app.post("/api/password/email")
async def password_email() -> JSONResponse:
    return JSONResponse({"success": True, "message": "Reset link sent"})


@app.post("/api/logout")
async def logout() -> JSONResponse:
    return JSONResponse({"success": True})


@app.delete("/api/delete-account")
@app.get("/api/delete-account")
async def delete_account() -> JSONResponse:
    return JSONResponse({"success": True, "deleted": True})


@app.post("/api/share/project")
async def share_project() -> JSONResponse:
    return JSONResponse(
        {
            "success": True,
            "url": "https://app.tbconnect.toughbuilt.com/share/stub",
            "pdf": "https://app.tbconnect.toughbuilt.com/share/stub.pdf",
        }
    )


@app.post("/api/geolocation/address")
@app.post("/api/geolocation/reverse")
async def geolocation() -> JSONResponse:
    return JSONResponse(
        {
            "address": "1 Infinite Loop, Cupertino, CA 95014, USA",
            "city": "Cupertino",
            "state": "CA",
            "country": "US",
            "zip": "95014",
            "lat": 37.3318,
            "lng": -122.0312,
        }
    )


@app.get("/api/geocode/json")
async def geocode() -> JSONResponse:
    return JSONResponse(
        {
            "results": [
                {
                    "formatted_address": "1 Infinite Loop, Cupertino, CA 95014, USA",
                    "geometry": {"location": {"lat": 37.3318, "lng": -122.0312}},
                }
            ],
            "status": "OK",
        }
    )


# ---- catch-all ------------------------------------------------------------


@app.api_route(
    "/{full_path:path}",
    methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS", "HEAD"],
)
async def catch_all(full_path: str) -> JSONResponse:
    log.info("CATCH-ALL /%s -> {ok: true}", full_path)
    return JSONResponse({"ok": True, "success": True, "data": {}})


# ---------------------------------------------------------------------------
# Entrypoint
# ---------------------------------------------------------------------------
if __name__ == "__main__":
    import uvicorn

    cert, key = generate_self_signed_cert()
    port = int(os.environ.get("PORT", "443"))
    host = os.environ.get("HOST", "0.0.0.0")
    log.info("Starting uvicorn on https://%s:%s", host, port)
    uvicorn.run(
        app,
        host=host,
        port=port,
        ssl_certfile=str(cert),
        ssl_keyfile=str(key),
        log_level="info",
        access_log=False,  # we log ourselves in the middleware
    )
