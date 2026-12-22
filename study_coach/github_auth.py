"""OAuth login for the hosted server, delegated to GitHub.

Our server is the OAuth authorization server that claude.ai / Claude Desktop
talk to. The MCP SDK implements the HTTP endpoints (register, authorize,
token, revoke), PKCE and the bearer-token check; this module only stores
clients, codes and tokens and sends the student to GitHub to log in.

Flow:
  client -> /authorize -> authorize() -> our consent page (/github/consent)
  student clicks "Allow" -> GitHub login page
  GitHub -> /github/callback -> handle_callback() -> client's redirect_uri?code=...
  client -> /token -> exchange_authorization_code() -> access + refresh tokens

Why a consent page? Anyone can register a client (that's how claude.ai connects). Without it, an attacker
could register a client that redirects to their own site and send a student a login link: if the student
is already logged in to GitHub, the login would finish silently and hand the attacker the student's token.
The consent page shows where the login goes, needs a click, and sets a cookie that the GitHub callback
checks, so the login can only finish in the browser that clicked "Allow".

Everything lives in a small SQLite file so logins survive a restart.
Codes and tokens are stored as SHA-256 hashes, never in clear.
"""

import hashlib
import html
import json
import secrets
import sqlite3
import time
from pathlib import Path
from urllib.parse import urlencode, urlparse

import httpx2
from mcp.server.auth.provider import (
    AccessToken,
    AuthorizationCode,
    AuthorizationParams,
    RefreshToken,
    TokenError,
    construct_redirect_uri,
)
from mcp.shared.auth import OAuthClientInformationFull, OAuthToken
from starlette.requests import Request
from starlette.responses import HTMLResponse, RedirectResponse, Response

CALLBACK_PATH = "/github/callback"
CONSENT_PATH = "/github/consent"

GITHUB_AUTHORIZE_URL = "https://github.com/login/oauth/authorize"
GITHUB_TOKEN_URL = "https://github.com/login/oauth/access_token"
GITHUB_USER_URL = "https://api.github.com/user"

LOGIN_TTL = 10 * 60  # time to finish the GitHub login
CODE_TTL = 5 * 60  # our authorization code
ACCESS_TTL = 60 * 60  # 1 hour
REFRESH_TTL = 30 * 24 * 60 * 60  # 30 days

SCHEMA = """
CREATE TABLE IF NOT EXISTS clients (
    client_id TEXT PRIMARY KEY,
    info TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS pending_logins (
    state TEXT PRIMARY KEY,
    client_id TEXT NOT NULL,
    client_name TEXT,
    params TEXT NOT NULL,
    browser_hash TEXT,           -- hash of the cookie set by the consent page
    consented INTEGER NOT NULL DEFAULT 0,
    expires_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS codes (
    code_hash TEXT PRIMARY KEY,
    client_id TEXT NOT NULL,
    data TEXT NOT NULL,
    expires_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS tokens (
    token_hash TEXT PRIMARY KEY,
    kind TEXT NOT NULL,          -- 'access' or 'refresh'
    grant_id TEXT NOT NULL,      -- shared by an access/refresh pair
    client_id TEXT NOT NULL,
    scopes TEXT NOT NULL,        -- JSON list
    resource TEXT,
    subject TEXT,
    expires_at INTEGER NOT NULL
);
"""


def _now() -> float:
    # Wrapped so tests can move the clock.
    return time.time()


def _hash(secret: str) -> str:
    return hashlib.sha256(secret.encode()).hexdigest()


def _cookie_name(state: str) -> str:
    return "study_coach_login_" + _hash(state)[:16]


# The consent page must never be shown inside someone else's page (clickjacking).
NO_FRAMES = {"X-Frame-Options": "DENY", "Content-Security-Policy": "frame-ancestors 'none'"}


def _error_page(message: str, status: int) -> HTMLResponse:
    body = (
        "<!DOCTYPE html><html><head><meta charset='utf-8'><title>Login failed</title></head>"
        f"<body><h1>Login failed</h1><p>{html.escape(message)}</p>"
        "<p>Close this tab and try connecting again.</p></body></html>"
    )
    return HTMLResponse(body, status_code=status, headers=NO_FRAMES)


class GitHubOAuthProvider:
    """Implements OAuthAuthorizationServerProvider[AuthorizationCode, RefreshToken, AccessToken]."""

    def __init__(self, db_path: Path, public_url: str, client_id: str, client_secret: str):
        self.db_path = Path(db_path)
        self.public_url = public_url.rstrip("/")
        self.github_client_id = client_id
        self.github_client_secret = client_secret
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as db:
            db.executescript(SCHEMA)

    @property
    def callback_url(self) -> str:
        return self.public_url + CALLBACK_PATH

    def _connect(self) -> sqlite3.Connection:
        db = sqlite3.connect(self.db_path)
        db.row_factory = sqlite3.Row
        return db

    def _run(self, sql: str, args: tuple = ()) -> list[sqlite3.Row]:
        # One short connection per call; the with-block commits.
        db = self._connect()
        try:
            with db:
                return db.execute(sql, args).fetchall()
        finally:
            db.close()

    def _clean_expired(self) -> None:
        now = _now()
        for table in ("pending_logins", "codes", "tokens"):
            self._run(f"DELETE FROM {table} WHERE expires_at < ?", (now,))

    # ---- clients (dynamic client registration) ----

    async def get_client(self, client_id: str) -> OAuthClientInformationFull | None:
        rows = self._run("SELECT info FROM clients WHERE client_id = ?", (client_id,))
        return OAuthClientInformationFull.model_validate_json(rows[0]["info"]) if rows else None

    async def register_client(self, client_info: OAuthClientInformationFull) -> None:
        self._run(
            "INSERT OR REPLACE INTO clients (client_id, info) VALUES (?, ?)",
            (client_info.client_id, client_info.model_dump_json()),
        )

    # ---- login: our /authorize -> GitHub -> our callback ----

    async def authorize(self, client: OAuthClientInformationFull, params: AuthorizationParams) -> str:
        self._clean_expired()
        state = secrets.token_urlsafe(32)
        self._run(
            "INSERT INTO pending_logins (state, client_id, client_name, params, expires_at) VALUES (?, ?, ?, ?, ?)",
            (state, client.client_id, client.client_name, params.model_dump_json(), _now() + LOGIN_TTL),
        )
        return f"{self.public_url}{CONSENT_PATH}?{urlencode({'state': state})}"

    def _pending(self, state: str | None) -> sqlite3.Row | None:
        rows = self._run("SELECT * FROM pending_logins WHERE state = ? AND expires_at >= ?", (state or "", _now()))
        return rows[0] if rows else None

    async def handle_consent(self, request: Request) -> Response:
        """GET: show "<app> wants to use Study Coach" + Allow/Deny. POST: the student's answer."""
        if request.method == "GET":
            state = request.query_params.get("state")
            row = self._pending(state)
            if row is None or row["consented"]:
                return _error_page("Unknown or expired login request.", 400)
            browser_secret = secrets.token_urlsafe(32)
            self._run("UPDATE pending_logins SET browser_hash = ? WHERE state = ?", (_hash(browser_secret), state))
            params = AuthorizationParams.model_validate_json(row["params"])
            app_name = html.escape(row["client_name"] or "An AI app")
            back_to = html.escape(urlparse(str(params.redirect_uri)).netloc or str(params.redirect_uri))
            body = (
                "<!DOCTYPE html><html><head><meta charset='utf-8'><title>Study Coach - connect</title></head>"
                "<body style='font-family:sans-serif;max-width:32em;margin:3em auto'>"
                f"<h1>Connect to Study Coach?</h1><p><b>{app_name}</b> wants to use Study Coach with your "
                f"GitHub account. After you log in, you will be sent back to <b>{back_to}</b>.</p>"
                "<p>Only continue if you started this connection yourself.</p>"
                f"<form method='post' action='{CONSENT_PATH}'>"
                f"<input type='hidden' name='state' value='{html.escape(state)}'>"
                f"<input type='hidden' name='csrf' value='{browser_secret}'>"
                "<button name='action' value='allow'>Allow and log in with GitHub</button> "
                "<button name='action' value='deny'>Cancel</button></form></body></html>"
            )
            response = HTMLResponse(body, headers=NO_FRAMES)
            response.set_cookie(
                _cookie_name(state), browser_secret, max_age=LOGIN_TTL, httponly=True,
                secure=self.public_url.startswith("https://"), samesite="lax",
            )
            return response

        form = await request.form()
        state, csrf = str(form.get("state", "")), str(form.get("csrf", ""))
        row = self._pending(state)
        cookie = request.cookies.get(_cookie_name(state), "")
        # The form's secret must match this browser's cookie: a forged form from another site can't know it.
        if row is None or not cookie or cookie != csrf or _hash(cookie) != row["browser_hash"]:
            return _error_page("This login request is not valid any more.", 400)
        params = AuthorizationParams.model_validate_json(row["params"])
        if form.get("action") != "allow":
            self._run("DELETE FROM pending_logins WHERE state = ?", (state,))
            target = construct_redirect_uri(str(params.redirect_uri), error="access_denied", state=params.state)
            return RedirectResponse(target, status_code=303)
        self._run("UPDATE pending_logins SET consented = 1 WHERE state = ?", (state,))
        query = urlencode({"client_id": self.github_client_id, "redirect_uri": self.callback_url, "state": state})
        return RedirectResponse(f"{GITHUB_AUTHORIZE_URL}?{query}", status_code=303)

    async def _github_user_id(self, code: str) -> int:
        """Trade GitHub's code for a GitHub token, then read the user's numeric id."""
        async with httpx2.AsyncClient(timeout=10) as http:
            resp = await http.post(
                GITHUB_TOKEN_URL,
                headers={"Accept": "application/json"},
                data={
                    "client_id": self.github_client_id,
                    "client_secret": self.github_client_secret,
                    "code": code,
                    "redirect_uri": self.callback_url,
                },
            )
            resp.raise_for_status()
            github_token = resp.json().get("access_token")
            if not github_token:
                raise ValueError("GitHub did not return an access token")
            resp = await http.get(
                GITHUB_USER_URL,
                headers={"Authorization": f"Bearer {github_token}", "Accept": "application/vnd.github+json"},
            )
            resp.raise_for_status()
            return int(resp.json()["id"])

    async def handle_callback(self, request: Request) -> Response:
        state = request.query_params.get("state")
        code = request.query_params.get("code")
        rows = self._run("SELECT * FROM pending_logins WHERE state = ?", (state or "",))
        if not rows:
            return _error_page("Unknown or expired login request.", 400)
        # A state is used once, whatever happens next.
        self._run("DELETE FROM pending_logins WHERE state = ?", (state,))
        row = rows[0]
        if row["expires_at"] < _now():
            return _error_page("This login request has expired.", 400)
        cookie = request.cookies.get(_cookie_name(state), "")
        if not row["consented"] or not cookie or _hash(cookie) != row["browser_hash"]:
            # Not the browser that clicked "Allow": refuse (protects against forged login links).
            return _error_page("Please start the connection again from your AI app.", 400)
        if request.query_params.get("error") or not code:
            return _error_page("GitHub login was cancelled or refused.", 400)

        try:
            github_id = await self._github_user_id(code)
        except Exception:
            return _error_page("Could not verify your GitHub account. Please try again.", 502)

        params = AuthorizationParams.model_validate_json(row["params"])
        our_code = secrets.token_urlsafe(32)
        auth_code = AuthorizationCode(
            code=our_code,
            scopes=params.scopes or [],
            expires_at=_now() + CODE_TTL,
            client_id=row["client_id"],
            code_challenge=params.code_challenge,
            redirect_uri=params.redirect_uri,
            redirect_uri_provided_explicitly=params.redirect_uri_provided_explicitly,
            resource=params.resource,
            subject=f"gh-{github_id}",
        )
        # The raw code is not stored: it is rebuilt from the caller's copy on load.
        self._run(
            "INSERT INTO codes (code_hash, client_id, data, expires_at) VALUES (?, ?, ?, ?)",
            (_hash(our_code), auth_code.client_id, auth_code.model_dump_json(exclude={"code"}), auth_code.expires_at),
        )
        target = construct_redirect_uri(str(params.redirect_uri), code=our_code, state=params.state)
        response = RedirectResponse(target, status_code=302)
        response.delete_cookie(_cookie_name(state))
        return response

    # ---- authorization codes ----

    async def load_authorization_code(
        self, client: OAuthClientInformationFull, authorization_code: str
    ) -> AuthorizationCode | None:
        rows = self._run(
            "SELECT data FROM codes WHERE code_hash = ? AND client_id = ? AND expires_at >= ?",
            (_hash(authorization_code), client.client_id, _now()),
        )
        if not rows:
            return None
        return AuthorizationCode(code=authorization_code, **json.loads(rows[0]["data"]))

    async def exchange_authorization_code(
        self, client: OAuthClientInformationFull, authorization_code: AuthorizationCode
    ) -> OAuthToken:
        # Single use: the code disappears now. If it was already gone, another request used it first.
        if not self._run("DELETE FROM codes WHERE code_hash = ? RETURNING code_hash", (_hash(authorization_code.code),)):
            raise TokenError("invalid_grant", "This authorization code was already used.")
        return self._issue_tokens(
            client.client_id, authorization_code.scopes, authorization_code.resource, authorization_code.subject
        )

    # ---- tokens ----

    def _issue_tokens(self, client_id: str, scopes: list[str], resource: str | None, subject: str | None) -> OAuthToken:
        self._clean_expired()
        access, refresh = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
        grant_id = secrets.token_hex(16)
        now = int(_now())
        for token, kind, ttl in ((access, "access", ACCESS_TTL), (refresh, "refresh", REFRESH_TTL)):
            self._run(
                "INSERT INTO tokens (token_hash, kind, grant_id, client_id, scopes, resource, subject, expires_at)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (_hash(token), kind, grant_id, client_id, json.dumps(scopes), resource, subject, now + ttl),
            )
        return OAuthToken(
            access_token=access,
            expires_in=ACCESS_TTL,
            refresh_token=refresh,
            scope=" ".join(scopes) or None,
        )

    def _load_token(self, token: str, kind: str) -> sqlite3.Row | None:
        rows = self._run(
            "SELECT * FROM tokens WHERE token_hash = ? AND kind = ? AND expires_at >= ?",
            (_hash(token), kind, _now()),
        )
        return rows[0] if rows else None

    async def load_refresh_token(self, client: OAuthClientInformationFull, refresh_token: str) -> RefreshToken | None:
        row = self._load_token(refresh_token, "refresh")
        if row is None or row["client_id"] != client.client_id:
            return None
        return RefreshToken(
            token=refresh_token,
            client_id=row["client_id"],
            scopes=json.loads(row["scopes"]),
            expires_at=row["expires_at"],
            resource=row["resource"],
            subject=row["subject"],
        )

    async def exchange_refresh_token(
        self, client: OAuthClientInformationFull, refresh_token: RefreshToken, scopes: list[str]
    ) -> OAuthToken:
        # Rotation: the old pair (refresh + its access token) stops working.
        if not self._revoke(refresh_token.token):
            raise TokenError("invalid_grant", "This refresh token was already used.")
        # Only scopes already granted are kept (the SDK checks this too).
        kept = [s for s in scopes if s in refresh_token.scopes] if scopes else refresh_token.scopes
        return self._issue_tokens(client.client_id, kept, refresh_token.resource, refresh_token.subject)

    async def load_access_token(self, token: str) -> AccessToken | None:
        row = self._load_token(token, "access")
        if row is None:
            return None
        return AccessToken(
            token=token,
            client_id=row["client_id"],
            scopes=json.loads(row["scopes"]),
            expires_at=row["expires_at"],
            resource=row["resource"],
            subject=row["subject"],
        )

    def _revoke(self, raw_token: str) -> bool:
        """Delete a token and its pair. True if something was deleted."""
        return bool(self._run(
            "DELETE FROM tokens WHERE grant_id IN (SELECT grant_id FROM tokens WHERE token_hash = ?) RETURNING token_hash",
            (_hash(raw_token),),
        ))

    async def revoke_token(self, token: AccessToken | RefreshToken) -> None:
        # Revoking either token of a pair revokes both. Unknown token: nothing happens.
        self._revoke(token.token)
