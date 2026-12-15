#!/usr/bin/env python3
"""Publish a completed local cold stage to NAS, never live database files."""
from __future__ import annotations

import argparse
import datetime
import hashlib
import json
import os
import pathlib
import shutil
import subprocess
import tarfile

# 路徑與常數放在模組層，測試才能換成 tmp 目錄；正式值與原檔逐字相同。
STAGE_PATH = pathlib.Path("/data/lightrag-coldstage")
NAS_ROOT = pathlib.Path("/data/Learning_DB")
EXPORT_DIR = pathlib.Path("/data/lightrag-export")
BLOCK = 8 * 1024 * 1024


def digest(p: pathlib.Path) -> str:
    h = hashlib.sha256()
    with p.open("rb") as f:
        for block in iter(lambda: f.read(BLOCK), b""):
            h.update(block)
    return h.hexdigest()


def now_iso() -> str:
    return datetime.datetime.now().astimezone().isoformat()


def check_preconditions(stage: pathlib.Path, dest: pathlib.Path) -> None:
    if stage != STAGE_PATH:
        raise RuntimeError("Unexpected local stage")
    mount = subprocess.check_output(
        ["findmnt", "-J", "-t", "cifs", "-T", str(dest), "-o", "TARGET,SOURCE,FSTYPE"],
        text=True,
    )
    fs = json.loads(mount)["filesystems"][0]
    if fs["fstype"] != "cifs" or "Learning_DB" not in fs["source"]:
        raise RuntimeError("NAS CIFS mount missing; refusing local fallback")
    if not dest.is_dir() or not (stage / "postgres/PG_VERSION").is_file():
        raise RuntimeError("Destination or staged PostgreSQL missing")
    if (stage / "postgres/postmaster.pid").exists():
        raise RuntimeError("Staged DB has running-server pid file")


def pack_and_verify(stage: pathlib.Path, archive: pathlib.Path) -> None:
    subprocess.run(
        ["tar", "--numeric-owner", "-czf", str(archive), "-C", str(stage), "."],
        check=True,
        env={**os.environ, "GZIP": "-1"},
    )
    # Verify the entire gzip stream plus its tar structure before transfer.
    subprocess.run(["gzip", "-t", str(archive)], check=True)
    with tarfile.open(archive, "r:gz") as tf:
        if not any(m.name.lstrip("./") == "postgres/PG_VERSION" for m in tf):
            raise RuntimeError("Archive lacks database")


def copy_to_nas(archive: pathlib.Path, remote: pathlib.Path) -> str:
    sha = digest(archive)
    with archive.open("rb") as src, remote.open("xb") as out:
        shutil.copyfileobj(src, out, BLOCK)
        out.flush()
        os.fsync(out.fileno())
    if digest(remote) != sha:
        raise RuntimeError("NAS readback checksum mismatch")
    return sha


def write_manifest(
    incoming: pathlib.Path,
    stage: pathlib.Path,
    remote: pathlib.Path,
    sha: str,
    fingerprint: str,
) -> dict[str, object]:
    manifest: dict[str, object] = {
        "format": "lightrag-cold-tar-v1",
        "created_at": now_iso(),
        "source_host": "florian-dker",
        "data_root": "/data/lightrag",
        "excluded": ["models/"],
        "database": "rag_acoustic",
        "database_major": (stage / "postgres/PG_VERSION").read_text(encoding="utf-8").strip(),
        "fingerprint": fingerprint,
        "archive": "backup.tar.gz",
        "bytes": remote.stat().st_size,
        "sha256": sha,
        "verification": "local gzip/tar verified; NAS file reread and SHA256 matched",
        "cloud_sync_verified": False,
    }
    (incoming / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    (incoming / "SHA256SUMS").write_text(sha + "  backup.tar.gz\n", encoding="utf-8")
    return manifest


def publish(stage: pathlib.Path, timestamp: str, fingerprint: str) -> None:
    dest = NAS_ROOT / "lightrag-coldstage"
    check_preconditions(stage, dest)
    name = "lightrag-cold-" + timestamp
    final = dest / name
    if final.exists():
        raise RuntimeError("Refusing to overwrite existing backup")
    EXPORT_DIR.mkdir(mode=0o700, exist_ok=True)
    archive = EXPORT_DIR / (name + ".tar.gz")
    incoming = dest / (".incoming-" + name)
    if archive.exists() or incoming.exists():
        raise RuntimeError("Stale export exists; inspect before retry")
    incoming.mkdir()
    try:
        pack_and_verify(stage, archive)
        remote = incoming / "backup.tar.gz"
        sha = copy_to_nas(archive, remote)
        manifest = write_manifest(incoming, stage, remote, sha, fingerprint)
        incoming.rename(final)
        receipt = {
            "backup_dir": name,
            "fingerprint": fingerprint,
            "sha256": sha,
            "bytes": manifest["bytes"],
            "completed_at": now_iso(),
        }
        tmp = dest / ".latest-completed.tmp"
        tmp.write_text(json.dumps(receipt, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        tmp.replace(dest / "latest-completed.json")
        archive.unlink()
        # backup-cold.sh 讀這一行（輸出層，允許 print）。
        print("NAS_VERIFIED " + json.dumps(receipt, ensure_ascii=False), flush=True)
    except Exception:
        print(
            "Export failed; local coldstage retained; incomplete NAS path: " + str(incoming),
            flush=True,
        )
        raise


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--stage", required=True)
    ap.add_argument("--timestamp", required=True)
    ap.add_argument("--fingerprint", default="")
    args = ap.parse_args()
    publish(pathlib.Path(args.stage).resolve(), args.timestamp, args.fingerprint)


if __name__ == "__main__":
    main()
