import base64
import hashlib
import os
from datetime import UTC, datetime, timedelta
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest

from su_brief import cli
from su_brief.models import SourceConfig, load_settings
from su_brief.sources import x_api, x_oauth as oauth


NOW = datetime(2026, 1, 1, tzinfo=UTC)


def cached_token(now=NOW, seconds=3600):
    return oauth.XOAuthToken(access_token="old-access", refresh_token="old-refresh", scope="users.read",
                            expires_at=(now + timedelta(seconds=seconds)).isoformat(), user_id="42", username="reader")


def test_pkce_authorize_url():
    verifier, challenge = oauth.generate_pkce_pair()
    expected = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
    assert 43 <= len(verifier) <= 128 and "=" not in challenge and challenge == expected
    url = oauth.build_authorize_url("client", oauth.DEFAULT_REDIRECT_URI, "state", challenge)
    assert url.split("?")[0] == oauth.AUTHORIZE_URL
    assert parse_qs(urlsplit(url).query) == dict(client_id=["client"], response_type=["code"], state=["state"],
        redirect_uri=[oauth.DEFAULT_REDIRECT_URI], scope=[" ".join(oauth.DEFAULT_SCOPES)],
        code_challenge=[challenge], code_challenge_method=["S256"])


@pytest.mark.parametrize("secret", [None, "client-secret"])
def test_exchange_client_auth(secret):
    def respond(request):
        fields = dict(grant_type=["authorization_code"], code=["test-code"], code_verifier=["verifier"],
                      redirect_uri=[oauth.DEFAULT_REDIRECT_URI])
        if secret:
            assert request.headers["Authorization"] == "Basic " + base64.b64encode(b"public:client-secret").decode()
        else:
            fields["client_id"] = ["public"]
            assert "Authorization" not in request.headers
        assert request.method == "POST" and str(request.url) == oauth.DEFAULT_TOKEN_URL
        assert parse_qs(request.content.decode()) == fields
        return httpx.Response(200, json={"access_token": "access", "expires_in": 60})

    with httpx.Client(transport=httpx.MockTransport(respond)) as client:
        result = oauth.exchange_code_for_token(client, client_id="public", client_secret=secret, code="test-code",
            code_verifier="verifier", redirect_uri=oauth.DEFAULT_REDIRECT_URI, now=NOW)
    assert result.expires_at == (NOW + timedelta(minutes=1)).isoformat()


@pytest.mark.parametrize("status", [400, 200])
def test_exchange_failure_redacts_response(status):
    values = ("secret-value", "code-value", "verifier-value", "refresh-value")
    body = {"error": " ".join(values), "refresh_token": values[3], "expires_in": 3600}
    with httpx.Client(transport=httpx.MockTransport(lambda _: httpx.Response(status, json=body))) as client:
        with pytest.raises(ValueError) as error:
            oauth.exchange_code_for_token(client, client_id="public", client_secret=values[0], code=values[1],
                                          code_verifier=values[2], redirect_uri=oauth.DEFAULT_REDIRECT_URI)
    assert all(value not in str(error.value) for value in values)


def test_cache_hit(tmp_path):
    path = tmp_path / "nested" / "token.json"
    token = cached_token()
    oauth.save_oauth_token(path, token)
    if os.name != "nt":
        assert path.stat().st_mode & 0o777 == 0o600
    with httpx.Client(transport=httpx.MockTransport(lambda _: pytest.fail("有效缓存不应发请求"))) as client:
        assert oauth.get_valid_oauth_token(path, client=client, client_id="public", now=NOW) == token


@pytest.mark.parametrize(("seconds", "force", "rotation"), [(60, False, True), (3600, True, True), (0, False, False)])
def test_refresh_persists(tmp_path, seconds, force, rotation):
    path = tmp_path / "token.json"
    oauth.save_oauth_token(path, cached_token(seconds=seconds))

    def respond(request):
        assert request.headers["Authorization"].startswith("Basic ")
        assert parse_qs(request.content.decode()) == dict(grant_type=["refresh_token"], refresh_token=["old-refresh"])
        data = {"access_token": "new-access", "expires_in": 7200}
        if rotation:
            data["refresh_token"] = "new-refresh"
        return httpx.Response(200, json=data)

    with httpx.Client(transport=httpx.MockTransport(respond)) as client:
        result = oauth.get_valid_oauth_token(path, client=client, client_id="client", client_secret="secret",
                                            force_refresh=force, now=NOW)
    assert result == oauth.load_oauth_token(path)
    assert result.refresh_token == ("new-refresh" if rotation else "old-refresh")
    assert (result.access_token, result.user_id, result.username, result.scope) == ("new-access", "42", "reader", "users.read")


@pytest.mark.parametrize(("feed", "second_status"), [("timeline", 200), ("bookmarks", 200), ("timeline", 401)])
def test_feed_retries_once(tmp_path, monkeypatch, feed, second_status):
    path = tmp_path / "data" / "x_oauth.json"
    oauth.save_oauth_token(path, cached_token(datetime.now(UTC)))
    monkeypatch.setattr(x_api, "find_project_root", lambda: tmp_path)
    monkeypatch.setenv("X_CLIENT_ID", "client")
    monkeypatch.delenv("X_CLIENT_SECRET", raising=False)
    options = {"auth": "oauth2", "feed_type": feed}
    source = SourceConfig(id="x", name="X", adapter="x", options=options, url="https://example.test/2")
    requests = []

    def respond(request):
        requests.append(request)
        if request.method == "POST":
            assert str(request.url) == "https://example.test/2/oauth2/token"
            assert parse_qs(request.content.decode()) == dict(grant_type=["refresh_token"], refresh_token=["old-refresh"],
                                                             client_id=["client"])
            return httpx.Response(200, json=dict(access_token="new-access", refresh_token="new-refresh", expires_in=3600))
        if len(requests) == 1:
            assert request.headers["Authorization"] == "Bearer old-access"
            return httpx.Response(401)
        assert request.headers["Authorization"] == "Bearer new-access"
        assert request.url == requests[0].url
        return httpx.Response(second_status, json={"data": [{"id": "123", "text": "test"}]})

    with httpx.Client(transport=httpx.MockTransport(respond)) as client:
        if second_status == 401:
            with pytest.raises(ValueError, match="鉴权失效"):
                x_api.fetch_x_items(source, fetched_at=NOW.isoformat(), stale_days=7, client=client)
        else:
            items, _, _ = x_api.fetch_x_items(source, fetched_at=NOW.isoformat(), stale_days=7, client=client)
            assert [item.external_id for item in items] == ["123"]
    assert [req.method for req in requests] == ["GET", "POST", "GET"]
    suffix = "timelines/reverse_chronological" if feed == "timeline" else "bookmarks"
    assert requests[0].url.path == f"/2/users/42/{suffix}"
    assert oauth.load_oauth_token(path).refresh_token == "new-refresh"


def test_callback():
    url = oauth.DEFAULT_REDIRECT_URI + "?code=hidden-code&state=expected"
    assert oauth.parse_callback_input(url, expected_state="expected") == "hidden-code"
    with pytest.raises(ValueError, match="状态") as error:
        oauth.parse_callback_input(url, expected_state="other")
    assert "hidden-code" not in str(error.value)
    with pytest.raises(ValueError, match="拒绝") as error:
        oauth.parse_callback_input(url + "&error=hidden-error", expected_state="expected")
    assert "hidden-error" not in str(error.value)


def test_local_callback(tmp_path, monkeypatch, capsys):
    # 由系统分配测试端口，避免占用用户配置的 8765。
    def bind_server(address, handler):
        nonlocal port
        server = ThreadingHTTPServer((address[0], 0), handler)
        port = server.server_port
        return server

    def visit_callback(url):
        state = parse_qs(urlsplit(url).query)["state"][0]
        browser = HTTPConnection("127.0.0.1", port, timeout=3)
        try:
            browser.request("GET", f"/callback?state={state}&code=private-code")
            reply = browser.getresponse()
            assert reply.status == 200 and "关闭" in reply.read().decode()
        finally:
            browser.close()

    def respond(request):
        if request.method == "POST":
            assert parse_qs(request.content.decode())["code"] == ["private-code"]
            return httpx.Response(200, json={"access_token": "private-access", "expires_in": 3600})
        return httpx.Response(200, json={"data": {"id": "42", "username": "reader"}})

    port = None
    monkeypatch.setattr(oauth, "ThreadingHTTPServer", bind_server)
    monkeypatch.setattr(oauth.webbrowser, "open", visit_callback)
    with httpx.Client(transport=httpx.MockTransport(respond)) as client:
        token = oauth.run_interactive_auth(client_id="public", token_path=tmp_path / "token.json", client=client)
    assert token.user_id == "42"
    output = capsys.readouterr()
    assert "private-" not in output.out + output.err


def test_interactive_manual(tmp_path, monkeypatch, capsys):
    opened = []
    monkeypatch.setattr(oauth.webbrowser, "open", opened.append)
    monkeypatch.setattr(oauth.sys.stdin, "isatty", lambda: False)

    def paste(_prompt):
        state = parse_qs(urlsplit(opened[0]).query)["state"][0]
        return f"{oauth.DEFAULT_REDIRECT_URI}?code=hidden-code&state={state}"

    monkeypatch.setattr("builtins.input", paste)

    def respond(request):
        if request.method == "POST":
            assert parse_qs(request.content.decode())["code"] == ["hidden-code"]
            return httpx.Response(200, json=dict(access_token="hidden-access", refresh_token="hidden-refresh", expires_in=3600))
        assert str(request.url) == oauth.DEFAULT_ME_URL and request.headers["Authorization"] == "Bearer hidden-access"
        return httpx.Response(200, json={"data": {"id": "42", "username": "reader"}})

    path = tmp_path / "token.json"
    with httpx.Client(transport=httpx.MockTransport(respond)) as client:
        token = oauth.run_interactive_auth(client_id="public", token_path=path, manual=True, client=client)
    assert oauth.load_oauth_token(path) == token and (token.user_id, token.username) == ("42", "reader")
    output = capsys.readouterr()
    assert "hidden-" not in output.out + output.err


def test_cli_missing_client_id(tmp_path, monkeypatch, capsys):
    monkeypatch.delenv("X_CLIENT_ID", raising=False)
    monkeypatch.setattr(cli, "load_settings", lambda: load_settings(tmp_path))
    assert cli.main(["x-auth"]) == 1
    assert "缺少环境变量 X_CLIENT_ID" in capsys.readouterr().err
