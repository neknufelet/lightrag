"""審核台模型切換。只選預先核准的 ID，絕不接受網址、金鑰或命令。"""
from __future__ import annotations

import base64
import json
import os
import re
import secrets
import struct
import subprocess
import tempfile
import urllib.request
import zlib
from collections.abc import Callable, Mapping
from pathlib import Path

from intake_profiles import LOCAL, QWEN, READER_FIELDS, ModelError, measured_on, reader_updates
from mineru_common import parse_env_text
from pp import eyes

FIELDS = {"read": "LLM_MODEL", "a": "PP_EYE_A_MODEL", "b": "PP_EYE_B_MODEL", "c": "PP_EYE_C_MODEL"}
LABELS = {"read": "讀論文", "a": "表格辨識", "b": "交叉比對", "c": "第三票"}
MODEL_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:/+-]{0,159}")


def menu(env: Mapping[str, str]) -> dict[str, list[str]]:
    """原值排第一。白名單須含原值，確保可以換回。沒有清單時只顯示現值。"""
    options = {}
    for role, key in FIELDS.items():
        current = env.get(key, "")
        allowed = [s.strip() for s in env.get(f"INTAKE_{key}_OPTIONS", "").split(",")]
        if not MODEL_ID.fullmatch(current):
            options[role] = []
            continue
        options[role] = [current]
        if current in allowed and all(MODEL_ID.fullmatch(s) for s in allowed):
            options[role].extend(dict.fromkeys(s for s in allowed if s != current))
    return options


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args: object, **kwargs: object) -> None:
        return None


def _test_image() -> tuple[str, str]:
    """隨機色塊。測試不讀論文，只有能讀圖的端點才看得到答案。"""
    name, rgb = secrets.choice([("red", b"\xff\0\0"), ("green", b"\0\xff\0"), ("blue", b"\0\0\xff")])

    def chunk(tag: bytes, payload: bytes) -> bytes:
        return (struct.pack(">I", len(payload)) + tag + payload
                + struct.pack(">I", zlib.crc32(tag + payload)))

    header = struct.pack(">IIBBBBB", 96, 96, 8, 2, 0, 0, 0)
    image = (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header)
             + chunk(b"IDAT", zlib.compress((b"\0" + rgb * 96) * 96)) + chunk(b"IEND", b""))
    return name, "data:image/png;base64," + base64.b64encode(image).decode("ascii")


def probe(role: str, env: dict[str, str]) -> None:
    """只測有變動的角色。拒絕轉址，錯誤不回傳任何供應商訊息。"""
    content: object
    if role == "read":
        if env.get("LLM_BINDING") != "openai":
            raise ModelError("這個讀論文端點不支援自動測試。")
        host, key = env["LLM_BINDING_HOST"], env["LLM_BINDING_API_KEY"]
        if ((host == LOCAL or env["LLM_MODEL"] == QWEN)
                and (host, key, env["LLM_MODEL"]) != (LOCAL, "none", QWEN)):
            raise ModelError("本機端點或驗證設定不符。")
        params = json.loads(env.get("OPENAI_LLM_EXTRA_BODY") or "{}")
        answer = secrets.token_hex(3)
        content = f"Reply with exactly {answer} and nothing else."
    else:
        a, b = eyes.eyes_from_env(env)
        eye = {"a": a, "b": b, "c": eyes.eye_c_from_env(env)}[role]
        if eye is None:
            raise ModelError("看圖模型尚未完整設定。")
        host, key = eye.host, eye.api_key
        params = dict(eye.extra or {})
        if eye.provider:
            params["provider"] = {"order": [eye.provider], "allow_fallbacks": False}
        params["max_completion_tokens" if eye.reasoning else "max_tokens"] = eye.max_out
        answer, url = _test_image()
        content = [{"type": "text", "text": "Name the solid color. Reply only red, green or blue."},
                   {"type": "image_url", "image_url": {"url": url}}]
    if not host.startswith("https://"):
        raise ModelError("模型測試只接受已設定的 HTTPS 端點。")
    body = {**params, "model": env[FIELDS[role]], "messages": [{"role": "user", "content": content}]}
    headers = {"Content-Type": "application/json"}
    if key and key != "none":
        headers["Authorization"] = "Bearer " + key
    req = urllib.request.Request(host.rstrip("/") + "/chat/completions",
                                 data=json.dumps(body).encode("utf-8"), headers=headers)
    with urllib.request.build_opener(NoRedirect()).open(req, timeout=45) as response:
        choice = json.loads(response.read(65536))["choices"][0]
    if choice.get("finish_reason") != "stop" or choice["message"]["content"].strip().lower() != answer:
        raise ModelError(f"{LABELS[role]}測試答案不符，原設定未變更。")


def _replace(path: Path, old: bytes, new: bytes) -> None:
    fd, name = tempfile.mkstemp(dir=path.parent, prefix=".intake-models-")
    tmp = Path(name)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(new)
            stream.flush()
            os.fsync(stream.fileno())
        if path.read_bytes() != old:
            raise ModelError("設定已被其他程序修改，請重新載入。")
        tmp.replace(path)
    finally:
        tmp.unlink(missing_ok=True)


def recreate(stack: Path) -> None:
    """僅更新抽取服務，不碰資料庫和相依服務。等容器健康檢查通過。"""
    if not (stack / "compose.yaml").is_file():
        raise ModelError("找不到部署設定。")
    subprocess.run(
        ["docker", "compose", "up", "-d", "--no-deps", "--pull", "never",
         "--force-recreate", "--wait", "--wait-timeout", "120", "lightrag"],
        cwd=stack, timeout=165, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )


def _prepare(env: dict[str, str], payload: Mapping[str, object]) -> dict[str, str]:
    updates, original = payload.get("changes"), payload.get("original")
    choices = menu(env)
    current = {role: values[0] if values else "" for role, values in choices.items()}
    if original != current:
        raise ModelError("目前設定已不同，請重新載入。")
    if not isinstance(updates, dict) or not updates:
        raise ModelError("請先選擇模型。")
    result = {}
    for role, model in updates.items():
        if role not in choices or model not in choices[role] or model == current[role]:
            raise ModelError("模型不在可切換清單內，原設定未變更。")
        if FIELDS[role] in os.environ:
            raise ModelError("服務環境已固定這個模型，無法切換。")
        result[FIELDS[role]] = model
    if "read" in updates and not env.get("PP_EYE_A_MODEL"):
        raise ModelError("請先獨立設定表格辨識模型。")
    return result


def apply(repo: Path, payload: Mapping[str, object], check_idle: Callable[[], None],
          check_reader: Callable[[str], None]) -> dict[str, str]:
    """由呼叫者持有設定寫入鎖與工作鎖。成功回傳已變更的非機密鍵值。"""
    path = (repo / ".env").resolve(strict=True)
    old = path.read_bytes()
    env = parse_env_text(old.decode("utf-8"))
    changes = _prepare(env, payload)
    profile = reader_updates(env, changes["LLM_MODEL"]) if "LLM_MODEL" in changes else {}
    if profile and any(key in os.environ for key in READER_FIELDS):
        raise ModelError("服務環境已固定讀論文參數，無法切換。")
    target = env | changes | profile
    try:
        pair = eyes.eyes_from_env(target)
        third = eyes.eye_c_from_env(target)
        eyes.assert_distinct([*pair, third] if third else list(pair))
    except (RuntimeError, ValueError) as exc:
        raise ModelError("看圖模型須來自不同家族，請檢查模型設定。") from exc
    # 與 compat-check A-23 相同。單張色塊只測通訊，不能替代量測。
    if (("PP_EYE_A_MODEL" in changes or "PP_EYE_B_MODEL" in changes)
            and not measured_on(repo, pair[0].model, pair[1].model)):
        raise ModelError("這組辨識與核對模型尚未完成 A-23 量測，原設定未變更。")
    new = old
    for key, model in (changes | profile).items():
        pattern = rb"(?m)^([ \t]*" + key.encode() + rb"[ \t]*=[ \t]*)[^\r\n]*(?=\r?$)"
        new, n = re.subn(pattern, lambda m, value=model: m[1] + value.encode("ascii"), new)
        if n != 1:
            raise ModelError("模型設定缺少或重複，原設定未變更。")
    check_idle()
    for role, field in FIELDS.items():
        if field in changes:
            try:
                probe(role, target)
            except Exception:
                raise ModelError(f"{LABELS[role]}測試失敗，原設定未變更。") from None
    check_idle()
    _replace(path, old, new)
    if "LLM_MODEL" in changes:
        try:
            recreate(path.parent)
            check_reader(target["LLM_MODEL"])
        except Exception:
            try:
                _replace(path, new, old)
                recreate(path.parent)
                check_reader(env["LLM_MODEL"])
            except Exception:
                raise ModelError("切換與復原未能完成，請停止進料並檢查服務。") from None
            raise ModelError("服務未通過健康檢查，已還原原設定與服務。") from None
    return changes
