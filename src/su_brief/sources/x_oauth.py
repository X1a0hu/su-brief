"""X OAuth 2.0 用户授权、令牌缓存与刷新。"""

import base64
import hashlib
import os
import secrets
import sys
import tempfile
import webbrowser
from collections.abc import Callable, Sequence
from contextlib import nullcontext
from datetime import UTC, datetime, timedelta
from getpass import getpass
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from queue import Empty, Queue
from threading import Thread
from urllib.parse import parse_qs, urlsplit

import httpx
from pydantic import BaseModel, ConfigDict, Field, field_validator

AUTHORIZE_URL = "https://x.com/i/oauth2/authorize"
DEFAULT_TOKEN_URL = "https://api.x.com/2/oauth2/token"
DEFAULT_ME_URL = "https://api.x.com/2/users/me"
DEFAULT_REDIRECT_URI = "http://127.0.0.1:8765/callback"
DEFAULT_SCOPES = ("tweet.read", "users.read", "bookmark.read", "list.read", "offline.access")


class XOAuthToken(BaseModel):
    model_config = ConfigDict(hide_input_in_errors=True)

    access_token: str = Field(repr=False, pattern=r"^[!-~]+$")
    refresh_token: str | None = Field(default=None, repr=False)
    token_type: str = "bearer"
    scope: str = ""
    expires_at: str
    user_id: str | None = None
    username: str | None = None

    @field_validator("expires_at")
    @classmethod
    def _utc_timestamp(cls, value: str) -> str:
        timestamp = datetime.fromisoformat(value)
        if timestamp.tzinfo is None:
            raise ValueError("令牌有效期缺少时区")
        return timestamp.astimezone(UTC).isoformat()


def read_client_id(env_name: str) -> str:
    value = os.environ.get(env_name)
    if not value:
        raise ValueError(f"缺少环境变量 {env_name}")
    if not value.isascii() or not value.isprintable() or not value.strip():
        raise ValueError(f"环境变量 {env_name} 的客户端 ID 格式无效")
    return value


def generate_pkce_pair() -> tuple[str, str]:
    verifier = secrets.token_urlsafe(48)
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    return verifier, base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")


def build_authorize_url(client_id: str, redirect_uri: str, state: str, code_challenge: str,
                        scopes: Sequence[str] = DEFAULT_SCOPES, authorize_url: str = AUTHORIZE_URL) -> str:
    params = dict(response_type="code", client_id=client_id, redirect_uri=redirect_uri, scope=" ".join(scopes),
                  state=state, code_challenge=code_challenge, code_challenge_method="S256")
    return str(httpx.URL(authorize_url).copy_merge_params(params))


def save_oauth_token(path: Path, token: XOAuthToken) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    # mkstemp 在 POSIX 上以 0600 创建，Windows 上先关闭再替换。
    fd, temp_name = tempfile.mkstemp(dir=path.parent)
    temp_path = Path(temp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            stream.write(token.model_dump_json(indent=2) + "\n")
        os.replace(temp_path, path)
    finally:
        temp_path.unlink(missing_ok=True)


def load_oauth_token(path: Path) -> XOAuthToken:
    try:
        return XOAuthToken.model_validate_json(path.read_bytes())
    except (OSError, ValueError):
        raise ValueError("无法读取 X 授权令牌或文件格式无效，请运行 su x-auth") from None


def _oauth_json(client: httpx.Client, method: str, url: str, **kwargs) -> dict:
    try:
        response = client.request(method, url, **kwargs)
    except (httpx.HTTPError, httpx.InvalidURL, UnicodeError):
        raise ValueError("X 授权请求失败，请检查网络和接口地址") from None
    if not response.is_success:
        raise ValueError(f"X 授权请求失败（HTTP {response.status_code}）")
    try:
        data = response.json()
    except ValueError:
        data = None
    if not isinstance(data, dict):
        raise ValueError("X 授权响应格式无效")
    return data


def _request_token(client: httpx.Client, form: dict[str, str], client_id: str, client_secret: str | None,
                   token_url: str, now: datetime | None, previous: XOAuthToken | None = None) -> XOAuthToken:
    auth = (client_id, client_secret) if client_secret else None
    if auth is None:
        form["client_id"] = client_id
    data = _oauth_json(client, "POST", token_url, data=form, auth=auth)
    try:
        expires = (now or datetime.now(UTC)) + timedelta(seconds=int(data["expires_in"]))
        return XOAuthToken(access_token=data["access_token"], expires_at=expires.isoformat(),
                           token_type=data.get("token_type", "bearer"),
                           refresh_token=data.get("refresh_token") or (previous.refresh_token if previous else None),
                           scope=data.get("scope", previous.scope if previous else ""),
                           user_id=previous.user_id if previous else None, username=previous.username if previous else None)
    except (KeyError, TypeError, ValueError, OverflowError):
        raise ValueError("X 令牌响应缺少有效令牌或有效期") from None


def exchange_code_for_token(client: httpx.Client, *, client_id: str, code: str, redirect_uri: str,
                            code_verifier: str, client_secret: str | None = None, token_url: str = DEFAULT_TOKEN_URL,
                            now: datetime | None = None) -> XOAuthToken:
    form = dict(grant_type="authorization_code", code=code, redirect_uri=redirect_uri, code_verifier=code_verifier)
    return _request_token(client, form, client_id, client_secret, token_url, now)


def refresh_access_token(client: httpx.Client, *, client_id: str, token: XOAuthToken, client_secret: str | None = None,
                         token_url: str = DEFAULT_TOKEN_URL, now: datetime | None = None) -> XOAuthToken:
    if not token.refresh_token:
        raise ValueError("X 令牌无法刷新，请重新运行 su x-auth")
    form = dict(grant_type="refresh_token", refresh_token=token.refresh_token)
    return _request_token(client, form, client_id, client_secret, token_url, now, token)


def fetch_authenticated_user(client: httpx.Client, access_token: str, *, me_url: str = DEFAULT_ME_URL) -> tuple[str, str]:
    data = _oauth_json(client, "GET", me_url, headers={"Authorization": f"Bearer {access_token}"}).get("data")
    if not isinstance(data, dict) or not all(isinstance(data.get(k), str) and data[k] for k in ("id", "username")):
        raise ValueError("X 用户响应缺少用户 ID 或用户名")
    return data["id"], data["username"]


def get_valid_oauth_token(path: Path, *, client: httpx.Client, client_id: str, client_secret: str | None = None,
                          token_url: str = DEFAULT_TOKEN_URL, leeway_seconds: int = 60, force_refresh: bool = False,
                          now: datetime | None = None) -> XOAuthToken:
    token = load_oauth_token(path)
    now = now or datetime.now(UTC)
    if not force_refresh and datetime.fromisoformat(token.expires_at) - now > timedelta(seconds=leeway_seconds):
        return token
    token = refresh_access_token(client, client_id=client_id, client_secret=client_secret, token_url=token_url,
                                 token=token, now=now)
    save_oauth_token(path, token)
    return token


def parse_callback_input(raw: str, *, expected_state: str) -> str:
    try:
        parts = urlsplit(raw.strip())
        params = parse_qs(parts.query, keep_blank_values=True)
    except ValueError:
        raise ValueError("X 回调地址格式无效") from None
    if not parts.scheme or not parts.netloc:
        raise ValueError("请粘贴完整的 X 回调地址")
    if "error" in params:
        raise ValueError("X 授权被拒绝或取消")
    state = params.get("state", [])
    if len(state) != 1 or not state[0] or not secrets.compare_digest(state[0].encode(), expected_state.encode()):
        raise ValueError("X 回调状态缺失或不匹配")
    codes = params.get("code", [])
    if len(codes) != 1 or not codes[0]:
        raise ValueError("X 回调缺少有效授权码")
    return codes[0]


def _local_callback(redirect_uri: str, state: str, timeout: int, show_url: Callable[[], None]) -> str:
    try:
        parts = urlsplit(redirect_uri)
        if parts.scheme != "http" or parts.hostname not in ("localhost", "127.0.0.1") or not parts.port:
            raise ValueError
    except ValueError:
        raise ValueError("本地回调需要带明确端口的 HTTP 回环地址，其他地址请使用 --manual") from None
    results = Queue()

    class CallbackHandler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass  # 默认日志包含完整请求路径和授权码。

        def do_GET(self):
            path, _, query = self.path.partition("?")
            if path != (parts.path or "/"):
                self.send_error(404)
                return
            try:
                result = parse_callback_input(f"http://localhost{path}?{query}", expected_state=state)
            except ValueError as exc:
                result = exc
            results.put(result)
            ok = isinstance(result, str)
            self.send_response(200 if ok else 400)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(("回调已收到，可关闭此标签页。" if ok else "回调无效，可关闭此标签页。").encode())

    try:
        server = ThreadingHTTPServer(("127.0.0.1", parts.port), CallbackHandler)
    except OSError:
        raise ValueError("无法监听 X 本地回调端口，请检查端口或使用 --manual") from None
    with server:
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            show_url()
            result = results.get(timeout=max(0, timeout))
        except Empty:
            raise ValueError("等待 X 授权回调超时，请重新运行 su x-auth") from None
        finally:
            server.shutdown()
            thread.join()
    if isinstance(result, ValueError):
        raise result
    return result


def run_interactive_auth(*, client_id: str, token_path: Path, redirect_uri: str = DEFAULT_REDIRECT_URI,
                         client_secret: str | None = None, scopes: Sequence[str] = DEFAULT_SCOPES, manual: bool = False,
                         open_browser: bool = True, timeout_seconds: int = 180, client: httpx.Client | None = None) -> XOAuthToken:
    state = secrets.token_urlsafe(32)
    verifier, challenge = generate_pkce_pair()
    url = build_authorize_url(client_id, redirect_uri, state, challenge, scopes)

    def show_url():
        print(f"请打开 X 授权链接：{url}", flush=True)
        if open_browser:
            try:
                webbrowser.open(url)
            except (OSError, webbrowser.Error):
                pass  # 可手动打开已显示的链接。

    if manual:
        show_url()
        read_url = getpass if sys.stdin.isatty() else input
        code = parse_callback_input(read_url("授权后请粘贴完整回调 URL："), expected_state=state)
    else:
        code = _local_callback(redirect_uri, state, timeout_seconds, show_url)
    with (nullcontext(client) if client is not None else httpx.Client()) as http:
        token = exchange_code_for_token(http, client_id=client_id, code=code, redirect_uri=redirect_uri,
                                        code_verifier=verifier, client_secret=client_secret)
        token.user_id, token.username = fetch_authenticated_user(http, token.access_token)
    save_oauth_token(token_path, token)
    return token
