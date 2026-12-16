"""9710 指定的兩個讀取端點。只接受固定搭配，表格辨識沿用原本的 DeepSeek 金鑰。"""
from __future__ import annotations

import json
import re
from collections.abc import Mapping
from pathlib import Path

QWEN = "qwen4-35b-a3b-ud-iq4_xs"
LOCAL = "https://florian-12th.pleco-acoustic.ts.net/v1"
FLASH = "deepseek-v4-flash"
CLOUD = "https://api.deepseek.com"
LOCAL_BODY = '{"chat_template_kwargs":{"enable_thinking":false}}'
CLOUD_BODY = '{"thinking": {"type": "disabled"}}'
READER_FIELDS = ("LLM_BINDING_HOST", "LLM_BINDING_API_KEY", "PP_EYE_A_API_KEY", "OPENAI_LLM_EXTRA_BODY")


class ModelError(RuntimeError):
    """只含可以給操作人看的訊息。"""


def reader_updates(env: Mapping[str, str], model: str) -> dict[str, str]:
    """從原先共用金鑰的設定來回切換。拒絕覆寫個別設定或跨站傳送憑證。"""
    current = env.get("LLM_MODEL")
    if QWEN not in (model, current) and env.get("LLM_BINDING_HOST") != LOCAL:
        return {}
    local = model == QWEN
    if {current, model} != {FLASH, QWEN} or env.get("LLM_BINDING") != "openai":
        raise ModelError("本機 Qwen4 只能與現有 DeepSeek 讀論文設定互換。")
    if (env.get("PP_EYE_A_HOST") != CLOUD or env.get("PP_EYE_A_MODEL") != "deepseek-flash"
            or env.get("LLM_BINDING_HOST") != (CLOUD if local else LOCAL)
            or env.get("OPENAI_LLM_EXTRA_BODY") != (CLOUD_BODY if local else LOCAL_BODY)):
        raise ModelError("讀論文或表格辨識的端點與參數有變，請先核對設定。")
    reader_key = env.get("LLM_BINDING_API_KEY", "")
    table_key = env.get("PP_EYE_A_API_KEY", "")
    secret = reader_key if local else table_key
    if (not re.fullmatch(r"[a-zA-Z0-9_.-]+", secret) or secret == "none"
            or (local and table_key) or (not local and reader_key != "none")):
        raise ModelError("金鑰配置與預期不同，為避免覆寫，原設定未變更。")
    # 12th 沒有 API 金鑰。用非機密佔位值，避免用戶端從環境取到其他供應商金鑰。
    return {"LLM_BINDING_HOST": LOCAL if local else CLOUD,
            "LLM_BINDING_API_KEY": "none" if local else secret,
            "PP_EYE_A_API_KEY": secret if local else "",
            "OPENAI_LLM_EXTRA_BODY": LOCAL_BODY if local else CLOUD_BODY}


def measured_on(repo: Path, eye_a: str, eye_b: str) -> str | None:
    """供 9710 和 A-23 共用，只有成對實測過、附日期與觀察的組合可用。"""
    try:
        record = json.loads((repo / "tests/model-observations.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(record, dict):
        return None
    extra = record.get("additional_measurements", [])
    if not isinstance(extra, list):
        return None
    for row in [record, *extra]:
        if not isinstance(row, dict) or (row.get("eye_a"), row.get("eye_b")) != (eye_a, eye_b):
            continue
        date = row.get("measured_on")
        if isinstance(date, str) and date and isinstance(row.get("observations"), list) and row["observations"]:
            return date
    return None
