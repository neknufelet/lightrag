"""9710 頁首、流程導覽、模型設定。字體和腳本均由本機提供。"""
from __future__ import annotations

import base64
from collections.abc import Mapping
from html import escape
from pathlib import Path

from intake_models import LABELS
from intake_profiles import QWEN

UI = Path(__file__).parent / "intake_ui"


def _font(family: str, slug: str) -> str:
    data = base64.b64encode((UI / f"{slug}.woff2").read_bytes()).decode("ascii")
    return (f"@font-face{{font-family:'{family}';font-weight:400 700;font-display:swap;"
            f"src:url(data:font/woff2;base64,{data}) format('woff2')}}")


CSS = (UI / "ribbon.css").read_text(encoding="utf-8") + _font(
    "Instrument Sans", "instrument-sans") + _font("Figtree", "figtree")
JS = (UI / "ribbon.js").read_text(encoding="utf-8")
STEPS = {
    "selection": ("收件匣", "M3 13l3-9h12l3 9v7H3z M3 13h5l2 3h4l2-3h5"),
    "parsing": ("解析中", "M8 3H3v5m13-5h5v5M3 16v5h5m13-5v5h-5M4 12h16M8 8h8m-8 8h6"),
    "review": ("待審核", "M5 3h14v18H5z M9 8h6M9 12h3M10 16l2 2 4-4"),
    "in_progress": ("處理中", "M12 3l10 5-10 5L2 8zM2 12l10 5 10-5M2 16l10 5 10-5"),
    "completed": ("已入庫", "M3 4h4v16H3zM10 4v16M14 5l4-1 4 15-4 1z"),
}


def mast(settings: bool = False) -> str:
    home, models = ("", "active") if settings else ("active", "")
    return (
        "<header class='mast'><a class='identity' href='/'>"
        "<svg viewBox='0 0 36 36' aria-hidden='true'><path fill='none' stroke='currentColor' "
        "stroke-linecap='round' stroke-width='2.5' "
        "d='M3 15v6m5-11v16m5-21v26m5-18v10m5-15v20m5-16v12m5-8v4'/></svg>聲學知識庫</a>"
        f"<nav aria-label='工作區'><a class='{home}' href='/'>進料台</a>"
        f"<a href='{'/' if settings else ''}#catalog'>入庫清單</a>"
        f"<a class='{models}' href='/settings'>模型設定</a></nav></header>"
    )


def lead(counts: Mapping[str, int], pending: int, unknown: bool) -> str:
    items = []
    for key, (label, path) in STEPS.items():
        tone = "need" if counts[key] and key == "review" else ""
        value = "—" if unknown and key == "completed" else str(counts[key])
        items.append(
            f"<button type='button' class='{tone}' data-step='{key}' aria-pressed='false'>"
            "<svg viewBox='0 0 24 24' aria-hidden='true' fill='none' stroke='currentColor' "
            f"stroke-linejoin='round' stroke-width='1.6'><path d='{path}'/></svg>"
            f"<b>{value}</b>{label}</button>")
    if pending or counts["review"]:
        title = f"{pending or counts['review']} 份等你確認"
    elif counts["failed"]:
        title = f"{counts['failed']} 份需要處理"
    elif counts["selection"]:
        title = f"{counts['selection']} 份可以開始解析"
    elif counts["parsing"] or counts["in_progress"]:
        title = "正在處理這批文件"
    else:
        title = "文獻進料"
    return (
        f"<section class='lead'><div><h1>{title}</h1>"
        "<p>沒有疑點就自動入庫，有疑點才停下來等你確認。</p>"
        "<div class='upload-actions'><button type='button' class='go' id='pick-pdf'>"
        "＋ 加入 PDF</button><span>或拖到這一頁</span>"
        "<input id='picker' type='file' aria-label='選擇檔案' accept='application/pdf' multiple>"
        "</div></div><div class='stage-strip' role='group' aria-label='前往處理階段'>"
        + "".join(items) + "</div></section><div id='uplog' role='status'></div>")


def _option(name: str) -> str:
    label = "本機 Qwen4 · 12th" if name == QWEN else name
    return f"<option value='{escape(name)}'>{escape(label)}</option>"


def settings_body(options: dict[str, list[str]], busy: bool) -> str:
    hints = {"read": "抽取實體和關係。切換會短暫重啟 LightRAG。選本機時，12th 需要保持開機。",
             "a": "補回解析後空白的表格。", "b": "逐格核對表格辨識結果，只能套用已實測的組合。",
             "c": "比對有分歧時提供另一票。"}
    fields = []
    available = False
    for role, names in options.items():
        available |= len(names) > 1
        choices = "".join(_option(n) for n in names)
        value = escape(names[0]) if names else ""
        disabled = " disabled" if busy or len(names) < 2 else ""
        fields.append(
            f"<label><span>{LABELS[role]}<small>{hints[role]}</small></span>"
            f"<select name='{role}' data-current='{value}'{disabled}>"
            f"{choices or '<option value=\"\">未設定</option>'}</select></label>")
    message = "有工作執行中，完成後請重新整理。" if busy else (
        "只會測試有改動的模型，不會送出論文內容。" if available
        else "目前各欄只有原設定。加入已核准的候選型號後才可切換。")
    disabled = " disabled" if busy or not available else ""
    return (mast(True) + "<form id='model-form' class='models'><h1>模型設定</h1>"
            "<p>只列出伺服器已設定的型號。看圖模型須來自不同家族。</p>"
            + "".join(fields) + f"<p>{message}</p><div class='tool-row'>"
            f"<button type='submit' class='go'{disabled}>測試並套用</button>"
            "<a class='btn' href='/settings'>重新載入設定</a></div>"
            "<p id='model-result' role='status'></p></form>")
