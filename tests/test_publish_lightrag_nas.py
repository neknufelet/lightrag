"""NAS 冷備份發布程式（deploy/nas/publish_lightrag_nas.py）看得到的行為。

全部用 tmp 目錄與假的 findmnt／CIFS 回應，不碰真的 /data、NAS 或 findmnt。
真的會跑 tar／gzip（本機工具，寫在 tmp 裡）。
"""
from __future__ import annotations

import importlib.util
import json
import pathlib
import subprocess
import sys
from collections.abc import Callable
from types import ModuleType

import pytest

ROOT = pathlib.Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "deploy/nas/publish_lightrag_nas.py"

CIFS = json.dumps(
    {"filesystems": [{"target": "/data/Learning_DB", "source": "//grs-nas/Learning_DB",
                      "fstype": "cifs"}]}
)
NOT_CIFS = json.dumps(
    {"filesystems": [{"target": "/data", "source": "/dev/sda1", "fstype": "ext4"}]}
)


@pytest.fixture
def mod(tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch) -> ModuleType:
    # 每個測試載一份新的 module，monkeypatch 不會漏到別的測試。
    spec = importlib.util.spec_from_file_location("publish_lightrag_nas", SCRIPT)
    assert spec is not None and spec.loader is not None
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    stage = tmp_path / "stage"
    (stage / "postgres").mkdir(parents=True)
    (stage / "postgres/PG_VERSION").write_text("16\n", encoding="utf-8")
    (stage / "postgres/data.bin").write_bytes(b"x" * 1000)
    nas = tmp_path / "nas"
    (nas / "lightrag-coldstage").mkdir(parents=True)
    monkeypatch.setattr(m, "STAGE_PATH", stage)
    monkeypatch.setattr(m, "NAS_ROOT", nas)
    monkeypatch.setattr(m, "EXPORT_DIR", tmp_path / "export")
    return m


def fake_findmnt(monkeypatch: pytest.MonkeyPatch, mod: ModuleType, out: str) -> list[list[str]]:
    calls: list[list[str]] = []

    def fake(cmd: list[str], **_kw: object) -> str:
        calls.append(cmd)
        return out

    monkeypatch.setattr(mod.subprocess, "check_output", fake)
    return calls


def dest(mod: ModuleType) -> pathlib.Path:
    return mod.NAS_ROOT / "lightrag-coldstage"


def test_wrong_stage_refused(mod: ModuleType, tmp_path: pathlib.Path,
                             monkeypatch: pytest.MonkeyPatch) -> None:
    calls = fake_findmnt(monkeypatch, mod, CIFS)
    with pytest.raises(RuntimeError, match="Unexpected local stage"):
        mod.publish(tmp_path / "elsewhere", "T1", "")
    assert calls == []  # 路徑不對時連 findmnt 都沒問
    assert list(dest(mod).iterdir()) == []


def test_no_cifs_mount_refused(mod: ModuleType, monkeypatch: pytest.MonkeyPatch) -> None:
    fake_findmnt(monkeypatch, mod, NOT_CIFS)
    with pytest.raises(RuntimeError, match="NAS CIFS mount missing"):
        mod.publish(mod.STAGE_PATH, "T1", "")
    assert list(dest(mod).iterdir()) == []


def test_postmaster_pid_refused(mod: ModuleType, monkeypatch: pytest.MonkeyPatch) -> None:
    fake_findmnt(monkeypatch, mod, CIFS)
    (mod.STAGE_PATH / "postgres/postmaster.pid").write_text("1\n", encoding="utf-8")
    with pytest.raises(RuntimeError, match="running-server pid file"):
        mod.publish(mod.STAGE_PATH, "T1", "")
    assert list(dest(mod).iterdir()) == []


def test_missing_pg_version_refused(mod: ModuleType, monkeypatch: pytest.MonkeyPatch) -> None:
    fake_findmnt(monkeypatch, mod, CIFS)
    (mod.STAGE_PATH / "postgres/PG_VERSION").unlink()
    with pytest.raises(RuntimeError, match="Destination or staged PostgreSQL missing"):
        mod.publish(mod.STAGE_PATH, "T1", "")


def test_existing_backup_not_overwritten(mod: ModuleType, monkeypatch: pytest.MonkeyPatch) -> None:
    fake_findmnt(monkeypatch, mod, CIFS)
    (dest(mod) / "lightrag-cold-T1").mkdir()
    with pytest.raises(RuntimeError, match="Refusing to overwrite"):
        mod.publish(mod.STAGE_PATH, "T1", "")


def test_stale_export_refused(mod: ModuleType, monkeypatch: pytest.MonkeyPatch) -> None:
    fake_findmnt(monkeypatch, mod, CIFS)
    mod.EXPORT_DIR.mkdir()
    (mod.EXPORT_DIR / "lightrag-cold-T1.tar.gz").write_bytes(b"old")
    with pytest.raises(RuntimeError, match="Stale export exists"):
        mod.publish(mod.STAGE_PATH, "T1", "")
    assert not (dest(mod) / ".incoming-lightrag-cold-T1").exists()


def test_success_publishes_and_prints_receipt(
    mod: ModuleType, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    fake_findmnt(monkeypatch, mod, CIFS)
    mod.publish(mod.STAGE_PATH, "T1", "FP1")
    out = capsys.readouterr().out
    assert out.startswith("NAS_VERIFIED ")
    receipt = json.loads(out[len("NAS_VERIFIED "):])
    final = dest(mod) / "lightrag-cold-T1"
    assert receipt["backup_dir"] == "lightrag-cold-T1"
    assert receipt["fingerprint"] == "FP1"
    assert receipt["sha256"] == mod.digest(final / "backup.tar.gz")
    assert receipt["bytes"] == (final / "backup.tar.gz").stat().st_size
    assert json.loads((dest(mod) / "latest-completed.json").read_text(encoding="utf-8")) == receipt
    manifest = json.loads((final / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["format"] == "lightrag-cold-tar-v1"
    assert manifest["database_major"] == "16"
    assert manifest["cloud_sync_verified"] is False
    assert (final / "SHA256SUMS").read_text(encoding="utf-8") == receipt["sha256"] + "  backup.tar.gz\n"
    assert not (mod.EXPORT_DIR / "lightrag-cold-T1.tar.gz").exists()  # 本機匯出檔已清
    assert not (dest(mod) / ".incoming-lightrag-cold-T1").exists()
    assert (mod.STAGE_PATH / "postgres/PG_VERSION").exists()  # 本機暫存不動


def test_readback_mismatch_keeps_incoming_and_reports(
    mod: ModuleType, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    fake_findmnt(monkeypatch, mod, CIFS)
    real: Callable[[pathlib.Path], str] = mod.digest

    def lying(p: pathlib.Path) -> str:
        return "0" * 64 if p.parent.name.startswith(".incoming-") else real(p)

    monkeypatch.setattr(mod, "digest", lying)
    with pytest.raises(RuntimeError, match="NAS readback checksum mismatch"):
        mod.publish(mod.STAGE_PATH, "T1", "")
    incoming = dest(mod) / ".incoming-lightrag-cold-T1"
    assert "Export failed; local coldstage retained; incomplete NAS path: " + str(incoming) in (
        capsys.readouterr().out
    )
    assert not (dest(mod) / "lightrag-cold-T1").exists()
    assert not (dest(mod) / "latest-completed.json").exists()


def test_cli_requires_stage_and_timestamp() -> None:
    r = subprocess.run([sys.executable, str(SCRIPT)], capture_output=True, text=True, check=False)
    assert r.returncode == 2
    assert "--stage" in r.stderr
