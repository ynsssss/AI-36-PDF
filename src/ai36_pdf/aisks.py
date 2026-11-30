"""Explicit AIS KS login and bounded, same-origin PDF download.

The login contract was observed in the deployed AIS KS web application:
POST /api/account/login {login, password, fingerprint}; cookies authenticate
GET /api/account/user and /api/document/file. Tokens/cookies stay in memory.
"""
from __future__ import annotations

import hashlib
import http.cookiejar
import json
import os
from pathlib import Path
import secrets
import ssl
import tempfile
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urlsplit
from urllib.request import HTTPCookieProcessor, HTTPSHandler, HTTPRedirectHandler, Request, build_opener


class AISError(RuntimeError):
    """Sanitized AIS transport or input failure."""


class SameOriginRedirect(HTTPRedirectHandler):
    def __init__(self, origin: str):
        self.origin = urlsplit(origin)

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        target = urlsplit(newurl)
        if (target.scheme, target.netloc) != (self.origin.scheme, self.origin.netloc):
            raise AISError("AIS redirect to a different origin is blocked")
        # Never replay a login POST (and its password) at another path.
        if req.data is not None:
            raise AISError("AIS login redirect is blocked; check the configured endpoint")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


class AISClient:
    def __init__(self, *, base_url="https://aisks.netcom.corp", insecure=False,
                 ca_file=None, timeout=30, max_bytes=100_000_000,
                 fingerprint=None, opener=None):
        parsed = urlsplit(base_url)
        if (parsed.scheme != "https" or not parsed.hostname or parsed.username
                or parsed.password or parsed.path not in ("", "/")
                or parsed.query or parsed.fragment):
            raise ValueError("AIS base URL must be an HTTPS origin without credentials or path")
        if timeout <= 0 or max_bytes < 1:
            raise ValueError("AIS timeout and size limit must be positive")
        if insecure and ca_file:
            raise ValueError("Choose either a CA file or explicit insecure TLS, not both")
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout
        self.max_bytes = max_bytes
        self.fingerprint = fingerprint or secrets.token_hex(16)
        self.authenticated = False
        # User-authorized intranet exception, scoped to this client only.
        # Verification remains the default; never modify global SSL defaults.
        context = (ssl._create_unverified_context() if insecure
                   else ssl.create_default_context(cafile=ca_file))
        self.opener = opener or build_opener(
            SameOriginRedirect(self.base_url),
            HTTPCookieProcessor(http.cookiejar.CookieJar()),
            HTTPSHandler(context=context),
        )

    def _open(self, path, *, payload=None):
        data = None if payload is None else json.dumps(payload).encode("utf-8")
        request = Request(self.base_url + path, data=data,
                          headers={"Accept": "application/json" if data else "*/*",
                                   **({"Content-Type": "application/json"} if data else {})})
        try:
            response = self.opener.open(request, timeout=self.timeout)
            if response.status != 200:
                response.close()
                raise AISError("AIS returned an unexpected HTTP status")
            return response
        except HTTPError as error:
            status = error.code
            error.close()
            raise AISError(f"AIS HTTP {status}; check access and authentication") from None
        except (URLError, OSError):
            raise AISError("AIS connection failed; check VPN, DNS, TLS and timeout") from None

    def _json(self, path, *, payload=None):
        try:
            with self._open(path, payload=payload) as response:
                if "application/json" not in response.headers.get("Content-Type", "").lower():
                    raise AISError("AIS returned non-JSON content; authentication is not confirmed")
                raw = response.read(1_000_001)
                if len(raw) > 1_000_000:
                    raise AISError("AIS JSON response exceeds the size limit")
                result = json.loads(raw)
                if not isinstance(result, dict):
                    raise AISError("AIS JSON response has an unexpected shape")
                return result
        except (ValueError, OSError):
            raise AISError("AIS JSON response is invalid or incomplete") from None

    def login(self, login: str, password: str):
        self.authenticated = False
        if not login or not password:
            raise AISError("AISKS_LOGIN and AISKS_PASSWORD are required")
        self._json("/api/account/login", payload={
            "login": login, "password": password, "fingerprint": self.fingerprint,
        })
        user = self._json("/api/account/user")
        if user.get("id") is None:
            raise AISError("AIS login did not establish a verified user session")
        self.authenticated = True

    def download_main(self, pd_id: str, destination: Path) -> str:
        if not self.authenticated:
            raise AISError("AIS login is required before downloading documents")
        if not str(pd_id).isascii() or not str(pd_id).isdigit() or int(pd_id) < 1:
            raise AISError("AIS document ID must be a positive integer")
        destination = Path(destination)
        if destination.exists():
            raise AISError("Download target already exists; refusing to overwrite")
        destination.parent.mkdir(parents=True, exist_ok=True)
        temporary = None
        try:
            with self._open("/api/document/file?" + urlencode({"id": pd_id, "type": "main"})) as response:
                kind = response.headers.get("Content-Type", "").split(";", 1)[0].strip().lower()
                if kind not in {"application/pdf", "application/octet-stream"}:
                    raise AISError("AIS download is not a PDF response (possibly a login page)")
                with tempfile.NamedTemporaryFile(dir=destination.parent, prefix=".aisks-", delete=False) as stream:
                    temporary = Path(stream.name)
                    digest = hashlib.sha256()
                    size = 0
                    while True:
                        chunk = response.read(min(65536, self.max_bytes + 1 - size))
                        if not chunk:
                            break
                        size += len(chunk)
                        if size > self.max_bytes:
                            raise AISError("AIS PDF exceeds the download size limit")
                        digest.update(chunk)
                        stream.write(chunk)
                    stream.flush()
                    os.fsync(stream.fileno())
                import pymupdf
                with temporary.open("rb") as stream:
                    if stream.read(5) != b"%PDF-":
                        raise AISError("AIS response has no PDF signature")
                try:
                    with pymupdf.open(temporary) as document:
                        if document.page_count < 1 or document.needs_pass:
                            raise AISError("AIS PDF is empty or password-protected")
                except AISError:
                    raise
                except Exception:
                    raise AISError("AIS response is not a readable PDF") from None
                os.link(temporary, destination)  # Exclusive publication, no overwrite.
                return digest.hexdigest()
        except (OSError, ValueError):
            raise AISError("AIS PDF download could not be completed safely") from None
        finally:
            if temporary is not None:
                temporary.unlink(missing_ok=True)
