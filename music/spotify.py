"""Spotify Web API for the scripts in this folder: login, requests, playlists.

Login uses Authorization Code with PKCE (no client secret). The client ID and
tokens live in ~/.config/spotify-scripts/auth.json, readable only by you.
"""

import base64
import hashlib
import json
import os
import re
import secrets
import time
import urllib.error
import urllib.parse
import urllib.request
import webbrowser
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

API = "https://api.spotify.com/v1"
ACCOUNTS = "https://accounts.spotify.com"
PORT = 8735
REDIRECT = f"http://127.0.0.1:{PORT}/callback"
STORE = Path.home() / ".config" / "spotify-scripts" / "auth.json"


class SpotifyError(Exception):
    def __init__(self, message, transient=False):
        super().__init__(message)
        self.transient = transient


class Spotify:
    def __init__(self, scopes):
        self.auth = json.loads(STORE.read_text()) if STORE.exists() else {}
        if not self.auth.get("client_id"):
            self.auth = {"client_id": ask_client_id()}
            self.save()
        granted = set(self.auth.get("scope", "").split())
        if not self.auth.get("refresh_token") or not set(scopes) <= granted:
            self.login(set(scopes) | granted)

    def save(self):
        STORE.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        tmp = STORE.with_suffix(".tmp")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as f:
            json.dump(self.auth, f)
        os.replace(tmp, STORE)

    def login(self, scopes):
        verifier = secrets.token_urlsafe(64)
        challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest())
        state = secrets.token_urlsafe(16)
        url = f"{ACCOUNTS}/authorize?" + urllib.parse.urlencode(
            {
                "client_id": self.auth["client_id"],
                "response_type": "code",
                "redirect_uri": REDIRECT,
                "code_challenge_method": "S256",
                "code_challenge": challenge.rstrip(b"=").decode(),
                "state": state,
                "scope": " ".join(sorted(scopes)),
            }
        )
        query = wait_for_callback(url, state)
        if query.get("state") != state:
            raise SpotifyError(
                "Login failed: the reply didn't match this login. Run again."
            )
        if "code" not in query:
            raise SpotifyError(
                f"Login failed: {query.get('error', 'no code returned')}."
            )
        self.token(
            {
                "grant_type": "authorization_code",
                "code": query["code"],
                "redirect_uri": REDIRECT,
                "code_verifier": verifier,
            }
        )

    def token(self, form):
        form["client_id"] = self.auth["client_id"]
        req = urllib.request.Request(
            f"{ACCOUNTS}/api/token",
            data=urllib.parse.urlencode(form).encode(),
            headers={"Content-Type": "application/x-www-form-urlencoded"},
        )
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                t = json.load(r)
        except urllib.error.HTTPError as e:
            body = read_json(e)
            if (
                body.get("error") == "invalid_grant"
                and form["grant_type"] == "refresh_token"
            ):
                return self.login(set(self.auth.get("scope", "").split()))
            raise SpotifyError(
                f"Spotify login error: {body.get('error_description') or e}"
            )
        except OSError as e:
            raise SpotifyError(f"Can't reach Spotify: {e}", transient=True)
        self.auth.update(
            access_token=t["access_token"],
            expires_at=time.time() + t["expires_in"],
            scope=t.get("scope", self.auth.get("scope", "")),
        )
        if t.get("refresh_token"):
            self.auth["refresh_token"] = t["refresh_token"]
        self.save()

    def request(self, method, path, params=None, body=None):
        """Call the Web API; path is "/me"-style or a full "next" URL.
        GETs retry network and server errors; other methods raise them as
        transient, since Spotify may already have applied the change."""
        url = path if path.startswith("https://") else API + path
        if params:
            url += "?" + urllib.parse.urlencode(params)
        data = json.dumps(body).encode() if body is not None else None
        tries = 0
        while True:
            if time.time() > self.auth.get("expires_at", 0) - 60:
                self.token(
                    {
                        "grant_type": "refresh_token",
                        "refresh_token": self.auth["refresh_token"],
                    }
                )
            req = urllib.request.Request(
                url,
                data=data,
                method=method,
                headers={
                    "Authorization": f"Bearer {self.auth['access_token']}",
                    "Content-Type": "application/json",
                },
            )
            tries += 1
            try:
                with urllib.request.urlopen(req, timeout=30) as r:
                    raw = r.read()
                return json.loads(raw) if raw else None
            except urllib.error.HTTPError as e:
                if e.code == 401 and tries == 1:
                    self.auth["expires_at"] = 0
                    continue
                if e.code == 429:
                    wait = int(e.headers.get("Retry-After") or 5)
                    if wait > 120:
                        raise SpotifyError(
                            f"Spotify's rate limit: try again in {wait // 60 + 1} min."
                        )
                    status(f"Spotify asked to slow down, waiting {wait} s…")
                    time.sleep(wait)
                    continue
                msg = (read_json(e).get("error") or {}).get("message") or e.reason
                if e.code < 500:
                    raise SpotifyError(f"Spotify said {e.code}: {msg}")
                err = SpotifyError(
                    f"Spotify server error {e.code}: {msg}", transient=True
                )
            except OSError as e:
                err = SpotifyError(f"Can't reach Spotify: {e}", transient=True)
            if method != "GET" or tries >= 4:
                raise err
            time.sleep(2**tries)

    def get(self, path, **params):
        return self.request("GET", path, params)

    def pages(self, path, **params):
        """Every item of a paged list, following "next" links."""
        page = self.get(path, **params)
        while page:
            yield from page["items"]
            page = page["next"] and self.get(page["next"])

    def playlist_items(self, pid, fields, label, n):
        """Each entry's track or episode ({} for one Spotify no longer has), in
        order, showing "label… k/n" as it goes."""
        entries = self.pages(
            f"/playlists/{pid}/items",
            limit=50,
            additional_types="track,episode",
            fields=f"next,items(item({fields}))",
        )
        for k, e in enumerate(entries, 1):
            if k % 50 == 0:
                status(f"{label}… {k}/{n}")
            yield e.get("item") or {}


def pick_playlist(sp):
    """Ask which of your editable playlists to use; None if you quit."""
    me = sp.get("/me")["id"]
    lists = [
        p
        for p in sp.pages("/me/playlists", limit=50)
        if p and (p["owner"]["id"] == me or p.get("collaborative"))
    ]
    if not lists:
        print("You have no playlists you can edit.")
        return None
    w = len(str(len(lists)))
    for k, p in enumerate(lists, 1):
        print(f"{k:>{w}}  {p['name']}  \033[2m{songs(total(p))}\033[0m")
    while True:
        pick = input("\nPlaylist number: ").strip()
        if not pick:
            return None
        if pick.isdigit() and 1 <= int(pick) <= len(lists):
            return lists[int(pick) - 1]
        print(f"Type a number from 1 to {len(lists)}, or press Enter to quit.")


def total(p):
    return (p.get("items") or {}).get("total", 0)


def songs(n):
    return f"{n} song" + ("" if n == 1 else "s")


def ask_client_id():
    print(f"""One-time setup:
  1. Open https://developer.spotify.com/dashboard and create an app.
  2. Redirect URI: {REDIRECT}   APIs used: Web API
  3. Save it, then copy its Client ID.
Spotify only allows this for accounts with Premium.
""")
    while True:
        cid = input("Client ID: ").strip()
        if re.fullmatch(r"[0-9a-f]{32}", cid):
            print()
            return cid
        print("A Client ID is 32 letters and digits, from the app's Settings page.")


def wait_for_callback(url, state):
    """Open the login page, return the query Spotify redirects back with."""
    got = {}

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            u = urllib.parse.urlsplit(self.path)
            if u.path != "/callback":
                self.send_response(404)
                self.end_headers()
                return
            got.update(urllib.parse.parse_qsl(u.query))
            ok = "code" in got and got.get("state") == state
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.end_headers()
            self.wfile.write(
                b"<p style='font:16px system-ui;margin:3em'>"
                + (
                    b"Logged in. You can close this tab."
                    if ok
                    else b"Login didn't finish. Check the terminal."
                )
            )

        def log_message(self, format, *args):
            pass

    try:
        server = HTTPServer(("127.0.0.1", PORT), Handler)
    except OSError:
        raise SpotifyError(
            f"Port {PORT} is in use. Close whatever is using it and run again."
        )
    with server:
        print(f"Log in to Spotify in your browser. If it didn't open:\n{url}\n")
        webbrowser.open(url)
        while not got:
            server.handle_request()
    return got


def read_json(e):
    try:
        return json.loads(e.read())
    except (ValueError, OSError):
        return {}


def status(text):
    """Replace the current terminal line."""
    print(f"\r\033[K{text}", end="", flush=True)
