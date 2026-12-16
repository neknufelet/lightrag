"""換 MinerU token：驗證、寫 `.env`、審核台端點、解析錯誤、A-21。

一律用假 token 與本機的假 MinerU；不碰真的 `.env`。
"""
from __future__ import annotations

import base64
import json
import logging
import os
import shutil
import stat
import subprocess
import sys
import threading
import urllib.error
import urllib.request
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest
from _scripts import load

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import intake  # noqa: E402
import mineru_token as mt  # noqa: E402
from pp.paths import DataPaths  # noqa: E402

OLD = "old-token-0000000000000000"
NEW = "new-token-1111111111111111"
ENV_BYTES = (b"# comment MINERU_API_TOKEN=not-this\r\n"
             b"LIGHTRAG_PARSER=a;b\n"
             b"MINERU_API_TOKEN=" + OLD.encode() + b"\r\n"
             b"LAST=no-newline")


class FakeMinerU:
    """本機的假 MinerU。`answers` 是 token → (HTTP 狀態, 回應)。"""

    def __init__(self) -> None:
        self.answers: dict[str, tuple[int, object]] = {
            NEW: (200, {"code": -60012, "msg": "task not found"})}
        self.requests: list[tuple[str, str]] = []
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self) -> None:  # noqa: N802
                token = self.headers.get("Authorization", "").removeprefix("Bearer ")
                fake.requests.append(("GET", self.path))
                status, body = fake.answers.get(
                    token, (401, {"msgCode": "A0211", "msg": "user token expired"}))
                raw = json.dumps(body).encode()
                self.send_response(status)
                if status in {301, 302}:
                    self.send_header("Location", "/elsewhere")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def log_message(self, *args: object) -> None:
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"


@pytest.fixture
def mineru() -> Iterator[FakeMinerU]:
    fake = FakeMinerU()
    threading.Thread(target=fake.server.serve_forever, daemon=True).start()
    yield fake
    fake.server.shutdown()
    fake.server.server_close()


def _repo(tmp_path: Path, endpoint: str = "") -> Path:
    """仿正式環境：repo 裡的 `.env` 是指到 stack 目錄的 symlink。"""
    stack, repo = tmp_path / "stack", tmp_path / "repo"
    stack.mkdir()
    repo.mkdir()
    extra = f"MINERU_OFFICIAL_ENDPOINT={endpoint}\n".encode() if endpoint else b""
    (stack / ".env").write_bytes(extra + ENV_BYTES)
    (stack / ".env").chmod(0o600)
    (repo / ".env").symlink_to(stack / ".env")
    return repo


# ── 驗證 ──────────────────────────────────────────────────────────────


def test_probe_accepts_task_not_found_and_only_reads(mineru: FakeMinerU) -> None:
    assert mt.probe(NEW, mineru.url).status is mt.Status.VALID
    assert mineru.requests == [("GET", mt.PROBE_PATH)]


@pytest.mark.parametrize(("answer", "status"), [
    ((401, {"msgCode": "A0211"}), mt.Status.REJECTED),
    ((401, {"msgCode": "A0202"}), mt.Status.REJECTED),
    ((200, {"code": "A0211"}), mt.Status.REJECTED),
    ((500, {"code": -10001}), mt.Status.UNEXPECTED),
    ((200, {"code": 0}), mt.Status.UNEXPECTED),
    ((200, ["not", "a", "dict"]), mt.Status.UNEXPECTED),
    ((302, {}), mt.Status.UNEXPECTED),
])
def test_probe_separates_rejection_from_strange_answers(
    mineru: FakeMinerU, answer: tuple[int, object], status: mt.Status,
) -> None:
    mineru.answers[NEW] = answer
    assert mt.probe(NEW, mineru.url).status is status
    assert len(mineru.requests) == 1, "跟著轉址走會把 token 帶到別的網址"


def test_probe_reports_unreachable_without_the_token(caplog: pytest.LogCaptureFixture) -> None:
    result = mt.probe(NEW, "http://127.0.0.1:1", timeout=2)
    assert result.status is mt.Status.UNREACHABLE
    bad = mt.probe("abc\nsecret-in-header", "http://127.0.0.1:1", timeout=2)
    assert bad.status is mt.Status.UNREACHABLE
    assert "secret-in-header" not in bad.message + caplog.text + result.message


def test_probe_never_sends_the_token_over_plain_http() -> None:
    assert mt.probe(NEW, "http://example.invalid").status is mt.Status.UNREACHABLE


# ── 寫檔 ──────────────────────────────────────────────────────────────


@pytest.mark.parametrize("raw", [
    "", "short", "abcdefghij1234567890\nEVIL=1", "abcdefghij 1234567890",
    "abcdefghij1234567890$HOME", "abcdefghij1234567890#x", "abcdefghij1234567890'",
    "abcdefghij1234567890\\", "abcdefghij1234567890\x00",
])
def test_clean_rejects_anything_that_could_change_other_settings(raw: str) -> None:
    assert mt.clean(raw) is None


def test_write_changes_one_value_and_nothing_else(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    real = (repo / ".env").resolve()
    mt.write_env_token(repo / ".env", NEW)
    assert real.read_bytes() == ENV_BYTES.replace(OLD.encode(), NEW.encode())
    assert stat.S_IMODE(real.stat().st_mode) == 0o600
    assert (repo / ".env").is_symlink()
    assert sorted(p.name for p in real.parent.iterdir()) == [".env"]


@pytest.mark.parametrize("content", [
    b"A=1\n", b"MINERU_API_TOKEN=a\nMINERU_API_TOKEN=b\n"])
def test_write_refuses_when_there_is_not_exactly_one_line(
    tmp_path: Path, content: bytes,
) -> None:
    env = tmp_path / ".env"
    env.write_bytes(content)
    with pytest.raises(mt.EnvWriteError):
        mt.write_env_token(env, NEW)
    assert env.read_bytes() == content


def test_a_failed_replace_leaves_the_old_file_and_no_temp(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    repo = _repo(tmp_path)

    def boom(self: Path, target: Path) -> Path:
        raise OSError("disk full")

    monkeypatch.setattr(Path, "replace", boom)
    with pytest.raises(OSError):
        mt.write_env_token(repo / ".env", NEW)
    assert (tmp_path / "stack" / ".env").read_bytes() == ENV_BYTES
    assert sorted(p.name for p in (tmp_path / "stack").iterdir()) == [".env"]


def test_sops_hint_follows_modification_times(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    assert not mt.sops_is_stale(repo / ".env"), "沒有加密副本就不喊"
    sealed = tmp_path / "stack" / ".env.sops"
    sealed.write_text("x", encoding="utf-8")
    os.utime(sealed, (1, 1))
    assert mt.sops_is_stale(repo / ".env")
    os.utime(sealed)
    assert not mt.sops_is_stale(repo / ".env")


# ── 審核台 ────────────────────────────────────────────────────────────


@pytest.fixture
def desk(tmp_path: Path, mineru: FakeMinerU) -> Iterator[tuple[intake.IntakeApp, str]]:
    app = intake.IntakeApp(DataPaths(tmp_path / "data"), "test", [],
                           repo=_repo(tmp_path, mineru.url))
    server = intake.make_server("127.0.0.1", 0, app)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield app, f"127.0.0.1:{server.server_address[1]}"
    server.shutdown()
    server.server_close()


def _post(host: str, body: object, **headers: str) -> tuple[int, str]:
    sent = {"Content-Type": "application/json", "Origin": f"http://{host}", **headers}
    request = urllib.request.Request(
        f"http://{host}/api/mineru-token", data=json.dumps(body).encode(), headers=sent)
    try:
        with urllib.request.urlopen(request, timeout=10) as response:
            return response.status, response.read().decode()
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read().decode()


def _get(host: str, path: str) -> str:
    with urllib.request.urlopen(f"http://{host}{path}", timeout=10) as response:
        return response.read().decode()


def _env(app: intake.IntakeApp) -> str:
    return (app.repo / ".env").read_text(encoding="utf-8")


def test_a_good_token_is_saved_and_never_comes_back(
    desk: tuple[intake.IntakeApp, str], caplog: pytest.LogCaptureFixture,
) -> None:
    app, host = desk
    caplog.set_level(logging.DEBUG)
    status, body = _post(host, {"token": f"  {NEW}\n"})
    assert status == 200, body
    assert f"MINERU_API_TOKEN={NEW}\n" in _env(app).replace("\r\n", "\n")
    page = _get(host, "/")
    assert "id='mineru-token'" in page
    seen = body + page + _get(host, "/api/state") + _get(host, "/api/jobs") + caplog.text
    assert NEW not in seen and OLD not in seen


@pytest.mark.parametrize(("token", "answer", "status", "words"), [
    ("expired-token-22222222222", None, 400, "過期或無效"),
    (NEW, (500, {}), 502, "看不懂"),
])
def test_a_rejected_token_keeps_the_old_one(
    desk: tuple[intake.IntakeApp, str], mineru: FakeMinerU,
    caplog: pytest.LogCaptureFixture, token: str,
    answer: tuple[int, object] | None, status: int, words: str,
) -> None:
    app, host = desk
    if answer:
        mineru.answers[token] = answer
    before = _env(app)
    got, body = _post(host, {"token": token})
    assert got == status and words in body and "沒有存" in body, body
    assert _env(app) == before
    assert token not in body + caplog.text


def test_unreachable_mineru_keeps_the_old_one(desk: tuple[intake.IntakeApp, str]) -> None:
    app, host = desk
    app.token_probe = lambda token, endpoint: mt.probe(token, "http://127.0.0.1:1")
    before = _env(app)
    status, body = _post(host, {"token": NEW})
    assert status == 502 and "連不上" in body
    assert _env(app) == before


@pytest.mark.parametrize("payload", [
    {"token": "abcdefghij1234567890\nLLM_MODEL=evil"}, {"token": 5}, {}])
def test_bad_input_is_refused_before_anything_is_sent(
    desk: tuple[intake.IntakeApp, str], mineru: FakeMinerU, payload: dict[str, object],
) -> None:
    app, host = desk
    before = _env(app)
    assert _post(host, payload)[0] == 400
    assert _env(app) == before and mineru.requests == []


@pytest.mark.parametrize("headers", [
    {"Origin": "http://evil.example"},
    {"Origin": "null"},
    {"Origin": ""},
    {"Content-Type": "text/plain"},
    {"Sec-Fetch-Site": "cross-site"},
    {"Host": "evil.example:9710", "Origin": "http://evil.example:9710"},
])
def test_cross_site_requests_are_refused(
    desk: tuple[intake.IntakeApp, str], mineru: FakeMinerU, headers: dict[str, str],
) -> None:
    app, host = desk
    before = _env(app)
    assert _post(host, {"token": NEW}, **headers)[0] == 403
    assert _env(app) == before and mineru.requests == []


@pytest.mark.parametrize("name", ["florian-dker", "florian-dker.tail1.ts.net", "[::1]"])
def test_the_names_people_really_use_are_accepted(
    desk: tuple[intake.IntakeApp, str], name: str,
) -> None:
    _, host = desk
    as_typed = f"{name}:9710"
    assert _post(host, {"token": NEW}, Host=as_typed, Origin=f"http://{as_typed}")[0] == 200


def test_the_page_warns_when_the_sealed_copy_is_behind(
    desk: tuple[intake.IntakeApp, str], tmp_path: Path,
) -> None:
    _, host = desk
    assert "secrets.sh seal" not in _get(host, "/")
    sealed = tmp_path / "stack" / ".env.sops"
    sealed.write_text("x", encoding="utf-8")
    os.utime(sealed, (1, 1))
    assert "secrets.sh seal" in _get(host, "/")
    assert "還沒跟上" in _post(host, {"token": NEW})[1]


# ── 解析 ──────────────────────────────────────────────────────────────


@pytest.mark.parametrize(("output", "rejected"), [
    ("✗ RuntimeError: MinerU official upload URL request failed: HTTP 401 "
     "{\"msgCode\":\"A0211\"}", True),
    ("MinerU official batch poll failed: code=A0211 msg='user token expired'", True),
    ("MinerU official file upload failed: HTTP 401 signature", False),
    ("MinerU official upload URL request failed: HTTP 500", False),
    ("A0211 Handbook.pdf 解析失敗", False),
])
def test_only_token_rejections_are_recognised(output: str, rejected: bool) -> None:
    assert mt.is_parse_rejection(output) is rejected


def test_a_rejected_parse_points_at_the_token_box(tmp_path: Path) -> None:
    from test_intake import FakeRunner, _source, _wait_for

    class Rejected(FakeRunner):
        def parse(self, job: intake.Job, source_pdf: Path) -> intake.OperationResult:
            return intake.OperationResult(
                False, "MinerU official upload URL request failed: HTTP 401", "exit 2")

    source = _source(tmp_path)
    app = intake.IntakeApp(DataPaths(tmp_path / "data"), "test", [source],
                           runner=Rejected(tmp_path / "data"), repo=_repo(tmp_path))
    os.utime(tmp_path / "stack" / ".env", (1, 1))
    app.start()
    try:
        job = app.submit_parse([app.state()["sections"]["selection"][0]["candidate_id"]])[0]
        _wait_for(app, job.job_id, "failed_parse")
        page = intake.render_html(app.state())
        assert "MinerU token 過期或無效，請更換" in page
        assert "href='#mineru-token'" in page
        os.utime(tmp_path / "stack" / ".env")
        assert app.state()["mineru_token"]["rejected"] is False, "換過之後橫幅要收掉"
    finally:
        app.stop()


def test_parse_only_sends_the_current_env_token_into_the_container(tmp_path: Path) -> None:
    """容器建立時的舊值要被蓋掉，而且 token 不上指令列、不出現在輸出。"""
    repo = tmp_path / "repo"
    (repo / "scripts").mkdir(parents=True)
    # 要用複製的：parse-only 用 resolve() 找 repo 根，symlink 會找回真的 repo。
    for name in ("parse-only.py", "mineru_common.py", "mineru_token.py"):
        shutil.copy(ROOT / "scripts" / name, repo / "scripts" / name)
    shutil.copytree(ROOT / "scripts" / "pp", repo / "scripts" / "pp")
    (repo / ".env").write_text(
        f"MINERU_API_TOKEN={NEW}\nWORKSPACE=test\n", encoding="utf-8")
    parsed = DataPaths(tmp_path / "data").parsed_dir
    parsed.mkdir(parents=True)
    (parsed / "a.pdf").write_bytes(b"%PDF-1.4")
    docker = tmp_path / "bin" / "docker"
    docker.parent.mkdir()
    docker.write_text(f"""#!{sys.executable}
import pathlib, sys
args = sys.argv[1:]
env_file = pathlib.Path(args[args.index('--env-file') + 1])
pathlib.Path({str(tmp_path / 'sent')!r}).write_text(env_file.read_text())
pathlib.Path({str(tmp_path / 'argv')!r}).write_text(' '.join(args))
print('{{"ok": false, "error": "boom {NEW}"}}')
""", encoding="utf-8")
    docker.chmod(0o755)
    env = {**os.environ, "PATH": f"{docker.parent}:{os.environ['PATH']}",
           "PP_DATA_ROOT": str(tmp_path / "data"), "MINERU_API_TOKEN": OLD}

    done = subprocess.run(
        [sys.executable, str(repo / "scripts" / "parse-only.py"),
         "--workspace", "test", "--source-kind", "parsed"],
        capture_output=True, text=True, env=env, timeout=60, check=False)

    assert done.returncode == 2, done.stdout + done.stderr
    assert (tmp_path / "sent").read_text(encoding="utf-8") == f"MINERU_API_TOKEN={NEW}\n"
    assert NEW not in (tmp_path / "argv").read_text(encoding="utf-8")
    assert NEW not in done.stdout + done.stderr


# ── A-21 與每日檢查 ───────────────────────────────────────────────────


def _jwt(exp: float) -> str:
    body = base64.urlsafe_b64encode(json.dumps({"exp": exp}).encode()).decode().rstrip("=")
    return f"head.{body}.sig"


def _no_probe(token: str, endpoint: str) -> mt.Check:
    raise AssertionError("JWT 不該實打")


@pytest.mark.parametrize(("days", "ok", "words"), [
    (30, True, "剩 30 天"), (5, False, "中途過期"), (-1, False, "過期或無效")])
def test_a21_still_counts_days_for_a_jwt(days: int, ok: bool, words: str) -> None:
    got, detail, _ = mt.assess({mt.KEY: _jwt(1_000_000 + days * 86400)},
                               soft_fail_days=14, check=_no_probe, now=1_000_000)
    assert got is ok and words in detail


@pytest.mark.parametrize(("status", "ok"), [
    (mt.Status.VALID, True), (mt.Status.REJECTED, False),
    (mt.Status.UNREACHABLE, None), (mt.Status.UNEXPECTED, None)])
def test_a21_probes_when_the_token_is_not_a_jwt(status: mt.Status, ok: bool | None) -> None:
    got, _, data = mt.assess({mt.KEY: NEW}, soft_fail_days=14,
                             check=lambda token, endpoint: mt.Check(status, "x"))
    assert got is ok and data == {"probe": status.value}


def test_a21_fails_without_a_token() -> None:
    assert mt.assess({}, soft_fail_days=14, check=_no_probe)[0] is False


def test_the_daily_banner_names_the_token(tmp_path: Path) -> None:
    levels = load("check_levels", "check-levels.py")
    report = tmp_path / "compat.json"
    # 形狀從 compat-check 自己的 Result 來（它的 `--json` 就是 `__dict__` 清單）。
    compat = load("compat_check", "compat-check.py")
    row = compat.Result("A-21", "soft", "token", False, mt.REJECTED_TEXT)
    report.write_text(json.dumps([row.__dict__]), encoding="utf-8")
    done = subprocess.run(
        [sys.executable, str(ROOT / "scripts" / "check-levels.py"), "--at", "now",
         "--commit", "c", "--rc", "compat=5", "--report", f"compat={report}"],
        capture_output=True, text=True, check=False)
    assert mt.REJECTED_TEXT in json.loads(done.stdout)["labels"]["compat_rc"]
    assert levels.token_note(str(tmp_path / "missing.json")) == ""
