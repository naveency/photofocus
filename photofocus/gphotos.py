"""Google Photos: signing in and uploading.

Google only lets an app upload on someone's behalf through an OAuth client
registered with Google. This tool has none of its own, so the user creates one
in their Google Cloud project (type "Desktop app", with the Photos Library API
switched on) and gives its client ID and secret to a destination.

Signing in is the standard flow for an app on a computer: the browser is sent to
Google's consent page, Google sends the browser back to a one-time address on
this computer (127.0.0.1), and the code that arrives there is exchanged for a
refresh token. The token is kept through vault.py. Only the "append only"
permission is asked for: the app can add photos and albums and can see what it
added itself, but cannot read or change the rest of the library.

Uploading is two steps per file, as the API requires: send the bytes and get an
upload token, then turn the token into a media item (in an album, if asked)."""

from __future__ import annotations

import base64
import hashlib
import http.client
import json
import mimetypes
import os
import secrets
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

# Overridable so the flow can be exercised against a stand-in server.
AUTH_URL = os.environ.get("PHOTOFOCUS_GOOGLE_AUTH", "https://accounts.google.com/o/oauth2/v2/auth")
TOKEN_URL = os.environ.get("PHOTOFOCUS_GOOGLE_TOKEN", "https://oauth2.googleapis.com/token")
API = os.environ.get("PHOTOFOCUS_GOOGLE_API", "https://photoslibrary.googleapis.com/v1")
SCOPE = "https://www.googleapis.com/auth/photoslibrary.appendonly"


class GoogleError(Exception):
    pass


def _post_form(url: str, fields: dict) -> dict:
    req = urllib.request.Request(url, data=urllib.parse.urlencode(fields).encode(),
                                 headers={"Content-Type": "application/x-www-form-urlencoded"})
    try:
        with urllib.request.urlopen(req, timeout=60) as res:
            return json.loads(res.read())
    except urllib.error.HTTPError as e:
        try:
            info = json.loads(e.read())
        except ValueError:
            info = {}
        why = info.get("error_description") or info.get("error") or f"HTTP {e.code}"
        if info.get("error") == "invalid_grant":
            why = "the Google sign-in has expired or was withdrawn; connect to Google again"
        elif info.get("error") == "invalid_client":
            why = "Google does not recognise the client ID and secret"
        raise GoogleError(str(why)) from e
    except OSError as e:
        raise GoogleError(f"could not reach Google: {e}") from e


# --- signing in -------------------------------------------------------------------

_pending: dict[str, dict] = {}   # destination id -> {"state": waiting|done|failed, "message"}


def status(dest_id: str) -> dict:
    return dict(_pending.get(dest_id) or {"state": "idle", "message": ""})


def begin(dest_id: str, client_id: str, client_secret: str, on_token) -> str:
    """Start a sign-in. Returns the address to open in the browser; `on_token`
    is called with the refresh token when the user has agreed."""
    verifier = secrets.token_urlsafe(48)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    state = secrets.token_urlsafe(16)
    box: dict = {}

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *a):   # no console noise
            pass

        def do_GET(self):
            q = urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query)
            if q.get("state", [""])[0] != state:
                self.send_response(400)
                self.end_headers()
                return
            box["code"], box["error"] = q.get("code", [""])[0], q.get("error", [""])[0]
            ok = bool(box["code"])
            page = ("<h2>Photo Focus is connected to Google Photos.</h2><p>You can close this tab.</p>" if ok
                    else "<h2>Google Photos was not connected.</h2><p>You can close this tab and try again.</p>")
            body = f"<html><body style='font-family:sans-serif;margin:3em'>{page}</body></html>".encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    server = HTTPServer(("127.0.0.1", 0), Handler)
    redirect = f"http://127.0.0.1:{server.server_address[1]}"
    _pending[dest_id] = {"state": "waiting", "message": ""}

    def wait():
        server.timeout = 1
        deadline = time.time() + 300
        try:
            while "code" not in box and time.time() < deadline:
                server.handle_request()
        finally:
            server.server_close()
        try:
            if not box.get("code"):
                raise GoogleError("sign-in was cancelled" if box.get("error") else
                                  "nothing came back from Google within five minutes")
            tokens = _post_form(TOKEN_URL, {
                "client_id": client_id, "client_secret": client_secret, "code": box["code"],
                "code_verifier": verifier, "grant_type": "authorization_code", "redirect_uri": redirect})
            if not tokens.get("refresh_token"):
                raise GoogleError("Google gave no lasting sign-in; remove Photo Focus under "
                                  "'Third-party access' in your Google account and connect again")
            on_token(tokens["refresh_token"])
            _pending[dest_id] = {"state": "done", "message": ""}
        except Exception as e:  # noqa: BLE001
            _pending[dest_id] = {"state": "failed", "message": str(e)}

    threading.Thread(target=wait, daemon=True).start()
    return AUTH_URL + "?" + urllib.parse.urlencode({
        "client_id": client_id, "redirect_uri": redirect, "response_type": "code", "scope": SCOPE,
        "access_type": "offline", "prompt": "consent", "state": state,
        "code_challenge": challenge, "code_challenge_method": "S256"})


# --- uploading --------------------------------------------------------------------

class Photos:
    def __init__(self, client_id: str, client_secret: str, refresh_token: str):
        if not refresh_token:
            raise GoogleError("not connected to Google yet")
        self._ids = (client_id, client_secret, refresh_token)
        self._token, self._until = "", 0.0

    def _access(self) -> str:
        if time.time() > self._until - 60:
            got = _post_form(TOKEN_URL, {"client_id": self._ids[0], "client_secret": self._ids[1],
                                         "refresh_token": self._ids[2], "grant_type": "refresh_token"})
            self._token, self._until = got["access_token"], time.time() + int(got.get("expires_in", 3000))
        return self._token

    def _call(self, method: str, path: str, body=None, headers: dict | None = None,
              length: int | None = None, timeout: float = 600) -> bytes:
        u = urllib.parse.urlsplit(API + path)
        send = {"Authorization": "Bearer " + self._access(), **(headers or {})}
        if isinstance(body, (dict, list)):
            body = json.dumps(body).encode()
            send["Content-Type"] = "application/json"
        if length is None:
            length = len(body) if isinstance(body, (bytes, bytearray)) else 0
        send["Content-Length"] = str(length)
        conn = (http.client.HTTPSConnection if u.scheme == "https" else http.client.HTTPConnection)(
            u.netloc, timeout=timeout)
        try:
            conn.request(method, u.path + ("?" + u.query if u.query else ""), body=body, headers=send)
            res = conn.getresponse()
            data = res.read()
        except (OSError, http.client.HTTPException) as e:
            raise GoogleError(f"could not reach Google Photos: {e}") from e
        finally:
            conn.close()
        if res.status >= 300:
            try:
                why = json.loads(data)["error"]["message"]
            except (ValueError, KeyError, TypeError):
                why = data.decode("utf-8", "replace")[:200] or f"HTTP {res.status}"
            if res.status == 403 and "not been used" in why:
                why = "the Photos Library API is not switched on in your Google Cloud project"
            elif res.status == 429:
                why = "Google's daily limit for this app has been reached; try again tomorrow"
            raise GoogleError(why)
        return data

    def check(self) -> None:
        self._access()

    def album(self, title: str) -> str:
        """Make an album and return its id. (With append-only access an album
        the app did not make cannot be found, so each folder gets its own, once.)"""
        return json.loads(self._call("POST", "/albums", {"album": {"title": title[:500]}}))["id"]

    def put(self, path: Path, album_id: str | None = None) -> str:
        """Upload one file. Returns the new item's id."""
        mime = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
        with open(path, "rb") as f:
            token = self._call("POST", "/uploads", body=f, length=path.stat().st_size, headers={
                "Content-Type": "application/octet-stream", "X-Goog-Upload-Content-Type": mime,
                "X-Goog-Upload-Protocol": "raw", "X-Goog-Upload-File-Name": urllib.parse.quote(path.name)}).decode()
        made = json.loads(self._call("POST", "/mediaItems:batchCreate", {
            **({"albumId": album_id} if album_id else {}),
            "newMediaItems": [{"simpleMediaItem": {"fileName": path.name, "uploadToken": token}}]}))
        result = (made.get("newMediaItemResults") or [{}])[0]
        state = result.get("status", {})
        if not result.get("mediaItem"):
            raise GoogleError(state.get("message") or "Google did not accept the file")
        return result["mediaItem"].get("id", "")
