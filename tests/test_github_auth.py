"""Tests for the GitHub OAuth provider. No network: GitHub is faked."""

import re
from urllib.parse import parse_qs, urlparse

import pytest
from mcp.server.auth.provider import AuthorizationParams, TokenError
from mcp.shared.auth import OAuthClientInformationFull
from pydantic import AnyUrl
from starlette.applications import Starlette
from starlette.routing import Route
from starlette.testclient import TestClient

from study_coach import github_auth
from study_coach.github_auth import CALLBACK_PATH, CONSENT_PATH, GitHubOAuthProvider

PUBLIC_URL = "https://coach.example.com"
REDIRECT = "https://claude.ai/api/mcp/auth_callback"


class FakeGitHubProvider(GitHubOAuthProvider):
    github_fails = False

    async def _github_user_id(self, code: str) -> int:
        if self.github_fails:
            raise RuntimeError("GitHub is down")
        return 12345


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.fixture
def db_path(tmp_path):
    return tmp_path / "auth" / "auth.db"


@pytest.fixture
def provider(db_path):
    return FakeGitHubProvider(db_path, PUBLIC_URL, "gh-client-id", "gh-secret")


def make_client(client_id="client-a", name="Claude"):
    return OAuthClientInformationFull(client_id=client_id, client_name=name, redirect_uris=[AnyUrl(REDIRECT)])


def make_params(state="client-state", scopes=None):
    return AuthorizationParams(
        state=state,
        scopes=scopes,
        code_challenge="challenge",
        redirect_uri=AnyUrl(REDIRECT),
        redirect_uri_provided_explicitly=True,
        resource=PUBLIC_URL + "/mcp",
    )


def browser(provider):
    """A browser (with its own cookies) talking to our consent + callback pages."""
    app = Starlette(routes=[
        Route(CONSENT_PATH, provider.handle_consent, methods=["GET", "POST"]),
        Route(CALLBACK_PATH, provider.handle_callback, methods=["GET"]),
    ])
    return TestClient(app, base_url=PUBLIC_URL)


def callback(provider, http=None, **query):
    http = http or browser(provider)
    return http.get(CALLBACK_PATH, params=query, follow_redirects=False)


def consent(http, authorize_url, action="allow"):
    """Open the consent page from authorize(), click a button. Returns (state, response)."""
    state = parse_qs(urlparse(authorize_url).query)["state"][0]
    page = http.get(CONSENT_PATH, params={"state": state})
    assert page.status_code == 200
    csrf = re.search(r"name='csrf' value='([^']+)'", page.text).group(1)
    resp = http.post(CONSENT_PATH, data={"state": state, "csrf": csrf, "action": action}, follow_redirects=False)
    return state, resp


async def start_login(provider, client, scopes=None):
    """authorize -> consent "Allow". Returns (browser, state), ready for GitHub's callback."""
    http = browser(provider)
    state, resp = consent(http, await provider.authorize(client, make_params(scopes=scopes)))
    assert resp.status_code == 303 and resp.headers["location"].startswith("https://github.com/")
    return http, state


async def login(provider, client, scopes=None):
    """authorize -> consent -> fake GitHub callback; returns our code from the redirect."""
    http, state = await start_login(provider, client, scopes)
    resp = callback(provider, http, code="github-code", state=state)
    assert resp.status_code == 302
    query = parse_qs(urlparse(resp.headers["location"]).query)
    return query["code"][0]


async def full_tokens(provider, client, scopes=None):
    code = await login(provider, client, scopes)
    auth_code = await provider.load_authorization_code(client, code)
    return await provider.exchange_authorization_code(client, auth_code)


@pytest.mark.anyio
async def test_register_and_get_client(provider):
    await provider.register_client(make_client())
    assert (await provider.get_client("client-a")).redirect_uris == [AnyUrl(REDIRECT)]
    assert await provider.get_client("nobody") is None


@pytest.mark.anyio
async def test_authorize_shows_consent_then_github(provider):
    url = await provider.authorize(make_client(), make_params())
    assert url.startswith(PUBLIC_URL + CONSENT_PATH)
    http = browser(provider)
    state, resp = consent(http, url)
    parsed = urlparse(resp.headers["location"])
    query = parse_qs(parsed.query)
    assert parsed.netloc == "github.com"
    assert query["client_id"] == ["gh-client-id"]
    assert query["redirect_uri"] == [PUBLIC_URL + CALLBACK_PATH]
    assert query["state"] == [state] and len(state) >= 32


@pytest.mark.anyio
async def test_consent_page_shows_app_and_destination_and_cannot_be_framed(provider):
    url = await provider.authorize(make_client(name="<b>Evil</b>"), make_params())
    page = browser(provider).get(url.removeprefix(PUBLIC_URL))
    assert "&lt;b&gt;Evil&lt;/b&gt;" in page.text  # escaped, not HTML
    assert "claude.ai" in page.text  # where the login will be sent
    assert page.headers["x-frame-options"] == "DENY"


@pytest.mark.anyio
async def test_forged_login_link_cannot_finish_in_another_browser(provider):
    """The attack: the victim's browser goes to GitHub and comes back, but never clicked Allow itself."""
    http, state = await start_login(provider, make_client())  # attacker's browser
    victim = browser(provider)  # no consent cookie
    resp = callback(provider, victim, code="github-code", state=state)
    assert resp.status_code == 400
    assert provider._run("SELECT COUNT(*) AS n FROM codes")[0]["n"] == 0


@pytest.mark.anyio
async def test_callback_before_consent_is_refused(provider):
    url = await provider.authorize(make_client(), make_params())
    state = parse_qs(urlparse(url).query)["state"][0]
    assert callback(provider, code="github-code", state=state).status_code == 400


@pytest.mark.anyio
async def test_consent_form_needs_the_browser_secret(provider):
    url = await provider.authorize(make_client(), make_params())
    state = parse_qs(urlparse(url).query)["state"][0]
    http = browser(provider)
    http.get(CONSENT_PATH, params={"state": state})
    forged = http.post(CONSENT_PATH, data={"state": state, "csrf": "guess", "action": "allow"}, follow_redirects=False)
    assert forged.status_code == 400


@pytest.mark.anyio
async def test_cancel_sends_access_denied_to_the_app(provider):
    http = browser(provider)
    _, resp = consent(http, await provider.authorize(make_client(), make_params()), action="deny")
    query = parse_qs(urlparse(resp.headers["location"]).query)
    assert query["error"] == ["access_denied"] and query["state"] == ["client-state"]


@pytest.mark.anyio
async def test_full_flow(provider):
    client = make_client()
    http, state = await start_login(provider, client, scopes=["study"])
    resp = callback(provider, http, code="github-code", state=state)
    assert resp.status_code == 302
    location = urlparse(resp.headers["location"])
    assert f"{location.scheme}://{location.netloc}{location.path}" == REDIRECT
    query = parse_qs(location.query)
    assert query["state"] == ["client-state"]

    auth_code = await provider.load_authorization_code(client, query["code"][0])
    assert auth_code.subject == "gh-12345"
    assert auth_code.code_challenge == "challenge"
    assert auth_code.resource == PUBLIC_URL + "/mcp"

    tokens = await provider.exchange_authorization_code(client, auth_code)
    assert tokens.expires_in == 3600 and tokens.scope == "study"
    access = await provider.load_access_token(tokens.access_token)
    assert access.subject == "gh-12345"
    assert access.client_id == "client-a"
    assert access.scopes == ["study"]
    assert access.token == tokens.access_token


@pytest.mark.anyio
async def test_no_scopes_gives_none_scope(provider):
    tokens = await full_tokens(provider, make_client())
    assert tokens.scope is None


@pytest.mark.anyio
async def test_code_is_single_use_and_bound_to_client(provider):
    client_a, client_b = make_client("client-a"), make_client("client-b")
    code = await login(provider, client_a)
    assert await provider.load_authorization_code(client_b, code) is None
    auth_code = await provider.load_authorization_code(client_a, code)
    await provider.exchange_authorization_code(client_a, auth_code)
    assert await provider.load_authorization_code(client_a, code) is None
    # Two requests racing with the same code: the second one fails.
    with pytest.raises(TokenError):
        await provider.exchange_authorization_code(client_a, auth_code)


@pytest.mark.anyio
async def test_expired_code_is_refused(provider, monkeypatch):
    code = await login(provider, make_client())
    later = github_auth._now() + 6 * 60
    monkeypatch.setattr(github_auth, "_now", lambda: later)
    assert await provider.load_authorization_code(make_client(), code) is None


def test_unknown_state_is_400(provider):
    resp = callback(provider, code="github-code", state="made-up")
    assert resp.status_code == 400
    assert "Login failed" in resp.text


@pytest.mark.anyio
async def test_state_cannot_be_reused(provider):
    http, state = await start_login(provider, make_client())
    assert callback(provider, http, code="c", state=state).status_code == 302
    assert callback(provider, http, code="c", state=state).status_code == 400


@pytest.mark.anyio
async def test_github_error_param_is_400(provider):
    http, state = await start_login(provider, make_client())
    resp = callback(provider, http, error="access_denied", state=state)
    assert resp.status_code == 400


@pytest.mark.anyio
async def test_github_failure_issues_no_code(provider):
    provider.github_fails = True
    http, state = await start_login(provider, make_client())
    resp = callback(provider, http, code="github-code", state=state)
    assert resp.status_code == 502
    assert provider._run("SELECT COUNT(*) AS n FROM codes")[0]["n"] == 0


@pytest.mark.anyio
async def test_expired_access_token(provider, monkeypatch):
    tokens = await full_tokens(provider, make_client())
    later = github_auth._now() + 3601
    monkeypatch.setattr(github_auth, "_now", lambda: later)
    assert await provider.load_access_token(tokens.access_token) is None


@pytest.mark.anyio
async def test_refresh_rotation(provider):
    client = make_client()
    tokens = await full_tokens(provider, client, scopes=["study"])
    old = await provider.load_refresh_token(client, tokens.refresh_token)
    assert old.subject == "gh-12345"
    assert await provider.load_refresh_token(make_client("client-b"), tokens.refresh_token) is None

    new = await provider.exchange_refresh_token(client, old, ["study"])
    with pytest.raises(TokenError):  # the old refresh token can't be used a second time
        await provider.exchange_refresh_token(client, old, ["study"])
    assert await provider.load_refresh_token(client, tokens.refresh_token) is None
    assert await provider.load_access_token(tokens.access_token) is None
    access = await provider.load_access_token(new.access_token)
    assert access.subject == "gh-12345" and access.scopes == ["study"]
    assert await provider.load_refresh_token(client, new.refresh_token) is not None


@pytest.mark.anyio
async def test_revoke(provider):
    client = make_client()
    tokens = await full_tokens(provider, client)
    access = await provider.load_access_token(tokens.access_token)
    await provider.revoke_token(access)
    assert await provider.load_access_token(tokens.access_token) is None
    # Its refresh token goes with it, and revoking twice is harmless.
    assert await provider.load_refresh_token(client, tokens.refresh_token) is None
    await provider.revoke_token(access)


@pytest.mark.anyio
async def test_survives_restart(provider, db_path):
    client = make_client()
    await provider.register_client(client)
    tokens = await full_tokens(provider, client)
    fresh = GitHubOAuthProvider(db_path, PUBLIC_URL, "gh-client-id", "gh-secret")
    assert (await fresh.load_access_token(tokens.access_token)).subject == "gh-12345"
    assert await fresh.get_client("client-a") is not None


@pytest.mark.anyio
async def test_secrets_not_stored_in_clear(provider, db_path):
    client = make_client()
    code = await login(provider, client)
    assert code.encode() not in db_path.read_bytes()
    auth_code = await provider.load_authorization_code(client, code)
    tokens = await provider.exchange_authorization_code(client, auth_code)
    data = db_path.read_bytes()
    assert tokens.access_token.encode() not in data
    assert tokens.refresh_token.encode() not in data
