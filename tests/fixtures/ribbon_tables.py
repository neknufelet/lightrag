"""建立 A-23 的三張合成表與標準答案。只寫入指定的新目錄，沒有網路操作。"""
from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

import pymupdf

TABLES = [
    [["Band (Hz)", "Panel A", "Board B", "Fabric C"],
     ["125", "0.15", "0.22", "0.31"], ["250", "0.28", "0.45", "0.53"],
     ["500", "0.61", "0.73", "0.88"]],
    [["Room", "Level (dB)", "Change (dB)", "Time (s)"],
     ["I", "72.4", "-1.25", "1.04"], ["II", "69.0", "+0.05", "0.98"],
     ["III", "66.8", "-12.10", "1.20"]],
    [["Sample", "Thickness (mm)", "Gap (mm)", "Peak (Hz)"],
     ["A-01", "12.5", "0", "1080"], ["A-10", "12.5", "10", "895"],
     ["B-01", "25.0", "5", "650"], ["B-10", "25.0", "15", "505"]],
]


def create(root: Path) -> None:
    root.mkdir(exist_ok=False)
    pdf = root / "work" / "parsed" / "Ribbon-test.pdf"
    raw = pdf.parent / "Ribbon-test.pdf.mineru_raw"
    raw.mkdir(parents=True)
    items = []
    with pymupdf.open() as doc:
        for index, table in enumerate(TABLES):
            page = doc.new_page(width=500, height=400)
            for i, row in enumerate(table):
                for j, cell in enumerate(row):
                    x, y = 50 + j * 100, 50 + i * 26
                    page.draw_rect((x, y, x + 100, y + 26), width=0.5)
                    page.insert_text((x + 6, y + 17), cell, fontname="hebo" if not i else "helv", fontsize=10)
            items.append({"type": "table", "page_idx": index,
                          "bbox": [100, 125, 900, 125 + len(table) * 65]})
        doc.save(pdf, no_new_id=True)
    layout = {"pdf_info": [{"page_idx": i, "page_size": [500, 400]} for i in range(len(TABLES))]}
    manifest = {"source_content_hash": "sha256:" + hashlib.sha256(pdf.read_bytes()).hexdigest()}
    for key, data in [("_manifest", manifest), ("layout", layout), ("content_list", items)]:
        (raw / f"{key}.json").write_text(json.dumps(data), encoding="utf-8")
    (root / "answers.json").write_text(json.dumps(TABLES), encoding="utf-8")


if __name__ == "__main__":
    create(Path(sys.argv[1]))
