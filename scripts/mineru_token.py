"""MinerU token：驗證、寫回 `.env`、認出「token 被拒」的解析錯誤。

審核台（`intake.py`）與每日檢查（`compat-check.py` 的 A-21）共用這一份，
兩邊各判一次的話遲早會講不一樣的話。

⚠ **token 只進不出。** 這裡回傳的任何訊息都是固定句子或狀態碼，不得帶上
token、也不得帶上例外原文 —— `http.client` 對不合法的標頭值會把整個值寫進
`ValueError` 訊息裡。
"""
from __future__ import annotations

import base64
import binascii
import http.client
import ipaddress
import json
import logging
import os
import re
import tempfile
import time
import urllib.error
import urllib.request
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from enum import Enum
from pathlib import Path
from urllib.parse import urlsplit

LOGGER = logging.getLogger(__name__)

KEY = "MINERU_API_TOKEN"
DEFAULT_ENDPOINT = "https://mineru.net"
# 查一個不存在的批次：只驗身分，**不建立工作、不耗額度**。
# 2026-12-16 實打：有效 token 回 HTTP 200、code -60012（task not found）；
# 過期與亂編的 token 都回 401 —— 兩者從回應分不出來。
PROBE_PATH = "/api/v4/extract-results/batch/00000000-0000-0000-0000-000000000000"
TASK_NOT_FOUND = "-60012"
_REJECT_CODES = frozenset({"A0202", "A0211"})

REJECTED_TEXT = "MinerU token 過期或無效，請更換"

# 只收不會讓 `.env` 多長一行、也不會被 compose 插值的字元。
_TOKEN = re.compile(r"[A-Za-z0-9._~+/=:-]{16,4096}")
_ASSIGN = re.compile(rb"^([ \t]*" + KEY.encode() + rb"[ \t]*=)[^\r\n]*")
_SAFE_CODE = re.compile(r"-?[A-Za-z0-9]{1,16}")
_PARSE_REJECTED = re.compile(
    r"MinerU official (?:upload URL request|batch poll) failed: "
    r"[^\n]*?(?:HTTP 401|A0211|A0202)")


class Status(Enum):
    VALID = "valid"
    REJECTED = "rejected"        # 過期或無效
    UNREACHABLE = "unreachable"  # 連不上
    UNEXPECTED = "unexpected"    # 看不懂的回應


@dataclass(frozen=True)
class Check:
    status: Status
    message: str


Probe = Callable[[str, str], Check]


class EnvWriteError(RuntimeError):
    """`.env` 的形狀不是我們敢改的樣子。訊息可以直接給使用者看。"""


def clean(raw: str) -> str | None:
    """去掉貼上時帶到的頭尾空白；剩下的不像 token 就回 `None`。"""
    token = raw.strip()
    return token if _TOKEN.fullmatch(token) else None


def is_parse_rejection(output: str) -> bool:
    """解析的輸出是不是「MinerU 不認這把 token」。

    只認兩個帶 token 的呼叫；上傳檔案與下載結果用的是簽名網址，那裡的 401
    跟 token 無關。
    """
    return _PARSE_REJECTED.search(output) is not None


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """不跟轉址：urllib 會把 `Authorization` 一起帶到新的網址。"""

    def redirect_request(self, *args: object, **kwargs: object) -> None:
        return None


def _response_code(body: bytes) -> str:
    try:
        payload = json.loads(body)
    except ValueError:
        return ""
    if not isinstance(payload, dict):
        return ""
    for key in ("msgCode", "code"):
        value = str(payload.get(key, ""))
        if _SAFE_CODE.fullmatch(value):
            return value
    return ""


def _classify(http_status: int, code: str) -> Check:
    if http_status == 401 or code in _REJECT_CODES:
        return Check(Status.REJECTED, REJECTED_TEXT)
    if http_status == 200 and code == TASK_NOT_FOUND:
        return Check(Status.VALID, "MinerU 接受這組 token")
    return Check(Status.UNEXPECTED,
                 f"MinerU 回了看不懂的內容（HTTP {http_status}，代碼 {code or '無'}），"
                 "驗不了這組 token")


def _is_loopback(hostname: str) -> bool:
    """只有本機的假 MinerU（測試）可以用 http。"""
    try:
        return ipaddress.ip_address(hostname).is_loopback
    except ValueError:
        return False


def probe(token: str, endpoint: str = "", *, timeout: float = 15.0) -> Check:
    """拿 `token` 實打一次 MinerU。任何失敗都回 `Check`，不丟例外。"""
    base = (endpoint or DEFAULT_ENDPOINT).rstrip("/")
    parts = urlsplit(base)
    if parts.scheme != "https" and not _is_loopback(parts.hostname or ""):
        return Check(Status.UNREACHABLE,
                     "MINERU_OFFICIAL_ENDPOINT 不是 https，不送出 token（驗不了）")
    opener = urllib.request.build_opener(_NoRedirect)
    try:
        request = urllib.request.Request(
            base + PROBE_PATH, headers={"Authorization": f"Bearer {token}"})
        try:
            with opener.open(request, timeout=timeout) as response:
                return _classify(response.status, _response_code(response.read(65536)))
        except urllib.error.HTTPError as exc:
            return _classify(exc.code, _response_code(exc.read(65536)))
    except (OSError, ValueError, http.client.HTTPException) as exc:
        # 只記型別：例外原文可能帶著標頭值。
        LOGGER.warning("MinerU token 驗證連線失敗：%s", type(exc).__name__)
        return Check(Status.UNREACHABLE, "連不上 MinerU，驗不了這組 token")


def write_env_token(env_path: Path, token: str) -> None:
    """把 `.env` 那一行的值換掉，其他位元組一個不動；原子寫入、權限 600。

    `env_path` 是 symlink 時改的是它指到的那個檔，連結本身不動。
    """
    if clean(token) != token:
        raise EnvWriteError("token 格式不對，沒有寫入")
    real = env_path.resolve(strict=True)
    lines = real.read_bytes().splitlines(keepends=True)
    hits = [i for i, line in enumerate(lines) if _ASSIGN.match(line)]
    if len(hits) != 1:
        raise EnvWriteError(
            f".env 裡的 {KEY} 有 {len(hits)} 行（要剛好 1 行），不敢自動改")
    lines[hits[0]] = _ASSIGN.sub(
        lambda match: match.group(1) + token.encode("ascii"), lines[hits[0]])
    # mkstemp 建出來就是 600，不會有一段大家都讀得到的時間。
    fd, name = tempfile.mkstemp(prefix=".env.tmp-", dir=real.parent)
    temp = Path(name)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(b"".join(lines))
            handle.flush()
            os.fsync(handle.fileno())
        temp.chmod(0o600)
        temp.replace(real)
    finally:
        temp.unlink(missing_ok=True)


def sops_is_stale(env_path: Path) -> bool:
    """同層的加密副本 `.env.sops` 是不是比 `.env` 舊。看修改時間，只當提醒。"""
    try:
        real = env_path.resolve(strict=True)
        sealed = real.with_name(".env.sops")
        return sealed.is_file() and real.stat().st_mtime > sealed.stat().st_mtime
    except OSError:
        return False


def _jwt_expiry(token: str) -> float | None:
    """是 JWT 就回到期時間，不是就回 `None`。"""
    parts = token.split(".")
    if len(parts) != 3:
        return None
    try:
        payload = json.loads(base64.urlsafe_b64decode(parts[1] + "=" * (-len(parts[1]) % 4)))
        return float(payload["exp"])
    except (binascii.Error, ValueError, KeyError, TypeError):
        return None


def assess(
    env: Mapping[str, str], *, soft_fail_days: int,
    check: Probe = probe, now: float | None = None,
) -> tuple[bool | None, str, dict[str, object]]:
    """A-21 的判準。回傳 (通過／失敗／驗不了, 一句話, 細節)。"""
    token = env.get(KEY, "")
    if not token:
        return False, f"`.env` 沒有 {KEY}", {}
    expires = _jwt_expiry(token)
    if expires is not None:
        days = (expires - (time.time() if now is None else now)) / 86400
        date = time.strftime("%Y-%m-%d", time.localtime(expires))
        data: dict[str, object] = {
            "days": days, "soft_fail_below_days": soft_fail_days, "expires_at": expires}
        if days < 0:
            return False, f"{REJECTED_TEXT}（{date} 已到期）", data
        ok = days >= soft_fail_days
        return ok, (f"{date}，剩 {days:.0f} 天" + (
            "" if ok else " —— 整批解析要 6–10 小時，中途過期會讓後半批全滅")), data
    result = check(token, env.get("MINERU_OFFICIAL_ENDPOINT", ""))
    data = {"probe": result.status.value}
    if result.status is Status.VALID:
        return True, "實打一次 MinerU：這組 token 現在可用（到期日看不出來）", data
    if result.status is Status.REJECTED:
        return False, result.message, data
    return None, result.message, data
