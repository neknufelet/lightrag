"""換看圖模型：可設定的請求欄位、免金鑰的第三隻眼、端點關著時的行為。"""
from __future__ import annotations

import io
import json
import logging
import sys
import urllib.request
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

from mineru_common import parse_env_text  # noqa: E402
from pp import eyes, judge, vlm  # noqa: E402


def _example() -> dict[str, str]:
    env = parse_env_text((ROOT / ".env.example").read_text(encoding="utf-8"))
    return env | {"PP_EYE_B_API_KEY": "b-key-not-a-real-secret",
                  "LLM_BINDING_API_KEY": "ds-key-not-a-real-secret"}


def _capture(monkeypatch: pytest.MonkeyPatch) -> list[urllib.request.Request]:
    sent: list[urllib.request.Request] = []

    def fake(request: urllib.request.Request, timeout: float = 0) -> io.BytesIO:
        sent.append(request)
        return io.BytesIO(json.dumps({"choices": [{
            "message": {"content": '{"verdict":"same","confidence":1}'},
            "finish_reason": "stop"}]}).encode())

    monkeypatch.setattr(urllib.request, "urlopen", fake)
    return sent


def _send(eye: eyes.Eye, png: Path) -> None:
    vlm.transcribe(png, eye.host, eye.api_key, eye.model, reasoning=eye.reasoning,
                   max_out=eye.max_out, provider=eye.provider, extra=eye.extra)


def test_the_example_config_sends_what_was_measured(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    png = tmp_path / "t.png"
    png.write_bytes(b"png")
    env = _example()
    a, b = eyes.eyes_from_env(env)
    c = eyes.eye_c_from_env(env)
    assert c is not None
    eyes.assert_distinct([a, b, c])
    sent = _capture(monkeypatch)
    for eye in (a, b, c):
        _send(eye, png)
    bodies = [json.loads(r.data) for r in sent]

    assert bodies[0]["model"] == "deepseek-flash"
    assert bodies[0]["thinking"] == {"type": "disabled"}
    assert sent[0].get_header("Authorization") == "Bearer ds-key-not-a-real-secret"
    # 眼睛 B 一個欄位都不能多。
    assert set(bodies[1]) == {"model", "max_completion_tokens", "messages"}
    assert sent[1].get_header("Authorization") == "Bearer b-key-not-a-real-secret"
    assert bodies[2]["chat_template_kwargs"] == {"enable_thinking": False}
    assert sent[2].get_header("Authorization") is None


def test_an_eye_without_extra_body_sends_the_same_fields_as_before(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    png = tmp_path / "t.png"
    png.write_bytes(b"png")
    sent = _capture(monkeypatch)
    vlm.transcribe(png, "http://h/v1", "k", "m")
    assert set(json.loads(sent[0].data)) == {"model", "temperature", "max_tokens", "messages"}


@pytest.mark.parametrize("bad", ["{thinking", "[1]", '{"model":"x"}'])
def test_a_broken_extra_body_stops_instead_of_being_ignored(bad: str) -> None:
    with pytest.raises(RuntimeError, match="PP_EYE_A_EXTRA_BODY"):
        eyes.eyes_from_env(_example() | {"PP_EYE_A_EXTRA_BODY": bad})


def test_an_empty_key_still_means_there_is_no_third_eye() -> None:
    assert eyes.eye_c_from_env(_example() | {"PP_EYE_C_API_KEY": ""}) is None


def test_a_switched_off_local_eye_is_skipped_with_a_message(
    caplog: pytest.LogCaptureFixture,
) -> None:
    env = _example() | {"PP_EYE_C_HOST": "http://127.0.0.1:1/v1"}
    with caplog.at_level(logging.WARNING):
        assert eyes.available_eye_c(env, timeout=2) is None
    assert "沒有第三票" in caplog.text


def test_a_cloud_eye_is_not_probed(monkeypatch: pytest.MonkeyPatch) -> None:
    sent = _capture(monkeypatch)
    assert eyes.available_eye_c(_example() | {"PP_EYE_C_API_KEY": "or-key"}) is not None
    assert sent == []


@pytest.mark.parametrize(("key", "header"), [("", None), (None, "Bearer judge-key")])
def test_the_judge_never_sends_its_own_key_to_a_keyless_endpoint(
    monkeypatch: pytest.MonkeyPatch, key: str | None, header: str | None,
) -> None:
    monkeypatch.setattr(judge, "_api_key", lambda: "judge-key")
    sent = _capture(monkeypatch)
    judge.ask_json("s", "u", model="m", host="http://h/v1", api_key=key,
                   extra={"chat_template_kwargs": {"enable_thinking": False}})
    assert sent[0].get_header("Authorization") == header
    assert "reasoning_effort" not in json.loads(sent[0].data)
