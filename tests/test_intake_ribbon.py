"""9710 的介面與模型切換，只用本機暫存設定和假回覆。"""
from __future__ import annotations

import io
import json
import sys
import threading
import urllib.error
import urllib.request
from pathlib import Path
from unittest.mock import Mock

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import intake  # noqa: E402
import intake_models as models  # noqa: E402
from intake_profiles import CLOUD, FLASH, LOCAL, QWEN, measured_on, reader_updates  # noqa: E402
from mineru_common import load_env  # noqa: E402


@pytest.fixture
def repo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    for field in (*models.FIELDS.values(), *models.READER_FIELDS):
        monkeypatch.delenv(field, raising=False)
    raw = (ROOT / ".env.example").read_text(encoding="utf-8")
    raw = raw.replace("INTAKE_LLM_MODEL_OPTIONS=", "INTAKE_LLM_MODEL_OPTIONS=test-reader,")
    raw = raw.replace("INTAKE_PP_EYE_C_MODEL_OPTIONS=", "INTAKE_PP_EYE_C_MODEL_OPTIONS=qwen4-35b-a3b-ud-iq4_xs,qwen-test,gpt-test")
    raw = raw.replace("INTAKE_PP_EYE_A_MODEL_OPTIONS=", "INTAKE_PP_EYE_A_MODEL_OPTIONS=deepseek-flash,deepseek-test")
    (tmp_path / ".env").write_bytes(raw.replace("\n", "\r\n").encode("utf-8"))
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests/model-observations.json").write_bytes((ROOT / "tests/model-observations.json").read_bytes())
    monkeypatch.setattr(models, "probe", Mock())
    monkeypatch.setattr(models, "recreate", Mock())
    return tmp_path


def change(repo: Path, **changes: str) -> dict[str, object]:
    orig = {k: v[0] for k, v in models.menu(load_env(repo)).items()}
    return {"original": orig, "changes": changes}


def test_hold_selects_first_and_never_invites_admission() -> None:
    job = {"job_id": "abc", "filename": "<doc>.pdf", "status": "planned",
           "confirm_hold": "請確認段落", "decision": "clean"}
    page = intake.render_html({"sections": {"review": [job], "completed": [{"filename": "other.pdf"}]}})
    assert "確認這份文件" in page and "請確認段落" in page
    assert "沒有需要你決定" not in page and "data-act='admit'" not in page
    assert "&lt;doc&gt;.pdf" in page and "id='catalog-search'" in page
    assert page.count("data-step='") == 5
    assert "fetch('/api/intake-counts')" in page


def test_settings_show_only_model_ids_and_lock_unconfigured_roles() -> None:
    page = intake.render_settings({"LLM_MODEL": "reader", "LLM_BINDING_API_KEY": "never-display",
                                   "INTAKE_LLM_MODEL_OPTIONS": "other,unapproved"}, False)
    assert "never-display" not in page and "unapproved" not in page
    assert "data-current='reader' disabled" in page
    assert "class='go' disabled" in page


@pytest.mark.parametrize("role", ["read", "a", "b", "c"])
def test_probe_uses_configured_model_and_requires_correct_reply(role: str, monkeypatch: pytest.MonkeyPatch) -> None:
    env = models.parse_env_text((ROOT / ".env.example").read_text(encoding="utf-8"))
    monkeypatch.setattr(models.secrets, "token_hex", lambda _: "123abc")
    monkeypatch.setattr(models.secrets, "choice", lambda colors: colors[0])
    fake = Mock()
    monkeypatch.setattr(models.urllib.request, "build_opener", lambda *_: fake)

    def response(answer: str) -> io.BytesIO:
        choice = {"message": {"content": answer}, "finish_reason": "stop"}
        return io.BytesIO(json.dumps({"choices": [choice]}).encode("utf-8"))

    fake.open.side_effect = [response("123abc" if role == "read" else "Red"), response("wrong")]
    models.probe(role, env)
    request = fake.open.call_args.args[0]
    data = json.loads(request.data)
    assert data["model"] == env[models.FIELDS[role]]
    assert request.full_url.endswith("/chat/completions")
    assert ("data:image/png;base64," in str(data["messages"])) == (role != "read")
    with pytest.raises(models.ModelError, match="答案不符"):
        models.probe(role, env)


def test_qwen4_round_trip_keeps_tables_on_deepseek(repo: Path) -> None:
    path = repo / ".env"
    old = path.read_bytes()
    original = load_env(repo)
    app = intake.IntakeApp(intake.DataPaths(repo / "data"), "demo", [], environment=original, repo=repo)
    for model, host in [(QWEN, LOCAL), (FLASH, CLOUD)]:
        app.client.request = Mock(return_value={"pipeline_busy": False, "configuration": {"llm_model": model}})
        result = app.save_models(change(repo, read=model))
        saved = load_env(repo)
        assert original["LLM_BINDING_API_KEY"] not in result + intake.render_settings(saved, False)
        for config in [saved, app.environment, app.runner.environment]:
            assert config["LLM_MODEL"] == model and config["LLM_BINDING_HOST"] == host
            assert models.eyes.eyes_from_env(config) == models.eyes.eyes_from_env(original)
            assert models.eyes.eye_c_from_env(config) == models.eyes.eye_c_from_env(original)
            if model == QWEN:
                assert config["LLM_BINDING_API_KEY"] == "none"
                assert json.loads(config["OPENAI_LLM_EXTRA_BODY"]) == {"chat_template_kwargs": {"enable_thinking": False}}
    assert path.read_bytes() == old
    assert models.recreate.call_count == 2


def test_local_probe_never_sends_cloud_credentials(monkeypatch: pytest.MonkeyPatch) -> None:
    env = models.parse_env_text((ROOT / ".env.example").read_text(encoding="utf-8"))
    target = env | reader_updates(env, QWEN) | {"LLM_MODEL": QWEN}
    fake = Mock()
    fake.open.return_value = io.BytesIO(b'{"choices":[{"finish_reason":"stop","message":{"content":"123abc"}}]}')
    monkeypatch.setattr(models.secrets, "token_hex", lambda _: "123abc")
    monkeypatch.setattr(models.urllib.request, "build_opener", lambda *_: fake)
    models.probe("read", target)
    request = fake.open.call_args.args[0]
    assert request.full_url == LOCAL + "/chat/completions"
    assert not request.has_header("Authorization")
    assert env["LLM_BINDING_API_KEY"].encode() not in request.data
    with pytest.raises(models.ModelError, match="驗證設定"):
        models.probe("read", target | {"LLM_BINDING_API_KEY": "other-key"})
    fake.open.assert_called_once()


@pytest.mark.parametrize("field", ["PP_EYE_A_API_KEY", "PP_EYE_A_HOST", "LLM_BINDING_HOST", "OPENAI_LLM_EXTRA_BODY"])
def test_custom_reader_configuration_is_not_overwritten(repo: Path, field: str) -> None:
    with pytest.raises(models.ModelError):
        reader_updates(load_env(repo) | {field: "custom"}, QWEN)


def test_reader_recovery_restores_entire_profile(repo: Path) -> None:
    old = (repo / ".env").read_bytes()
    models.recreate.side_effect = [OSError(), None]
    verify = Mock()
    with pytest.raises(models.ModelError, match="已還原"):
        models.apply(repo, change(repo, read=QWEN), Mock(), verify)
    verify.assert_called_once_with(FLASH)
    assert (repo / ".env").read_bytes() == old


def test_luna_both_measured_pairs_are_selectable(repo: Path) -> None:
    assert measured_on(repo, "deepseek-flash", "gpt-5.6-luna") == "2026-12-16"
    assert measured_on(repo, "deepseek-flash", "gpt-6-luna") == "2026-12-17"
    assert measured_on(repo, "deepseek-v4-flash", "gpt-6-luna") is None
    for model in ["gpt-5.6-luna", "gpt-6-luna"]:
        result = models.apply(repo, change(repo, b=model), Mock(), Mock())
        assert result == {"PP_EYE_B_MODEL": model}
        assert load_env(repo)["PP_EYE_B_MODEL"] == model
    models.recreate.assert_not_called()


def test_eye_switch_preserves_other_lines_and_does_not_restart(repo: Path) -> None:
    path = repo / ".env"
    old = path.read_bytes()
    idle = Mock()
    result = models.apply(repo, change(repo, c="qwen-test"), idle, Mock())
    assert path.read_bytes() == old.replace(b"PP_EYE_C_MODEL=qwen4-35b-a3b-ud-iq4_xs\r\n", b"PP_EYE_C_MODEL=qwen-test\r\n")
    assert result == {"PP_EYE_C_MODEL": "qwen-test"}
    assert idle.call_count == 2
    models.probe.assert_called_once()
    models.recreate.assert_not_called()
    assert "qwen4-35b-a3b-ud-iq4_xs" in models.menu(load_env(repo))["c"]


@pytest.mark.parametrize(("role", "model", "why"), [
    ("a", "deepseek-test", "A-23"), ("c", "gpt-test", "不同家族"),
    ("read", "new\nKEY=abc", "清單"), ("unknown", "test-reader", "清單")])
def test_reject_before_probe(repo: Path, role: str, model: str, why: str) -> None:
    old = (repo / ".env").read_bytes()
    with pytest.raises(models.ModelError, match=why):
        models.apply(repo, change(repo, **{role: model}), Mock(), Mock())
    assert (repo / ".env").read_bytes() == old
    models.probe.assert_not_called()


def test_failed_probe_hides_service_errors_and_keeps_both_models(repo: Path) -> None:
    old = (repo / ".env").read_bytes()
    models.probe.side_effect = [None, ValueError("private-response")]
    with pytest.raises(models.ModelError, match="第三票測試失敗") as err:
        models.apply(repo, change(repo, read="test-reader", c="qwen-test"), Mock(), Mock())
    assert "private-response" not in str(err.value)
    assert (repo / ".env").read_bytes() == old
    models.recreate.assert_not_called()


def test_restart_rolls_back_exact_file(repo: Path) -> None:
    old = (repo / ".env").read_bytes()
    models.recreate.side_effect = [OSError(), None]
    with pytest.raises(models.ModelError, match="已還原"):
        models.apply(repo, change(repo, read="test-reader"), Mock(), Mock())
    assert models.recreate.call_count == 2 and (repo / ".env").read_bytes() == old


def test_does_not_clobber_external_change_during_probe(repo: Path) -> None:
    path = repo / ".env"
    newer = path.read_bytes() + b"# changed\r\n"
    models.probe.side_effect = lambda *_: path.write_bytes(newer)
    with pytest.raises(models.ModelError, match="其他程序"):
        models.apply(repo, change(repo, read="test-reader"), Mock(), Mock())
    assert path.read_bytes() == newer and not list(repo.glob(".intake-models-*"))


def test_busy_and_stale_models_cannot_write(repo: Path) -> None:
    app = intake.IntakeApp(intake.DataPaths(repo / "data"), "demo", [], environment=load_env(repo), repo=repo)
    app.client.request = Mock(return_value={"pipeline_busy": False, "configuration": {"llm_model": "test-reader"}})
    payload = change(repo, read="test-reader")
    app._running["job"] = "parse"
    with pytest.raises(intake.IntakeError, match="正在處理"):
        app.save_models(payload)
    app._running.clear()
    app.client.request.return_value = {}
    with pytest.raises(intake.IntakeError, match="忙碌或不明"):
        app.save_models(payload)
    models.probe.assert_not_called()
    app.client.request.return_value = {"pipeline_busy": False, "configuration": {"llm_model": "test-reader"}}
    app.save_models(payload)
    assert app.environment["LLM_MODEL"] == app.runner.environment["LLM_MODEL"] == "test-reader"
    with pytest.raises(intake.IntakeError, match="已不同"):
        app.save_models(payload)
    models.recreate.assert_called_once_with(repo)


def test_healthy_reader_with_wrong_id_triggers_rollback(repo: Path) -> None:
    app = intake.IntakeApp(intake.DataPaths(repo / "data"), "demo", [], environment=load_env(repo), repo=repo)
    old = (repo / ".env").read_bytes()
    app.client.request = Mock(return_value={"pipeline_busy": False, "configuration": {"llm_model": "deepseek-v4-flash"}})
    with pytest.raises(intake.IntakeError, match="已還原"):
        app.save_models(change(repo, read="test-reader"))
    assert (repo / ".env").read_bytes() == old
    assert models.recreate.call_count == 2
    assert app.environment["LLM_MODEL"] == "deepseek-v4-flash"


def test_http_settings_and_origin_check(repo: Path) -> None:
    app = intake.IntakeApp(intake.DataPaths(repo / "data"), "demo", [], environment=load_env(repo), repo=repo)
    app.client.request = Mock(return_value={"pipeline_busy": False, "configuration": {"llm_model": "test-reader"}})
    app.state = Mock(return_value={"health": {"running": True}, "sections": {"completed": [{"filename": "private"}]}})
    with intake.make_server("127.0.0.1", 0, app) as server:
        thread = threading.Thread(target=server.serve_forever)
        thread.start()
        try:
            url = f"http://127.0.0.1:{server.server_port}"
            with urllib.request.urlopen(url + "/settings", timeout=3) as resp:
                assert b"test-reader" in resp.read()
            with urllib.request.urlopen(url + "/api/intake-counts", timeout=3) as resp:
                assert json.load(resp) == {"health": {"running": True}, "sections": {"completed": 1}}
            body = json.dumps(change(repo, read="test-reader")).encode("utf-8")
            req = urllib.request.Request(url + "/api/models", data=body, headers={"Content-Type": "application/json"})
            with pytest.raises(urllib.error.HTTPError) as exc:
                urllib.request.urlopen(req, timeout=3)
            assert exc.value.code == 403
            models.probe.assert_not_called()
            req.add_header("Origin", url)
            with urllib.request.urlopen(req, timeout=3) as resp:
                assert json.load(resp)["status"] == "ok"
        finally:
            server.shutdown()
            thread.join(timeout=5)
