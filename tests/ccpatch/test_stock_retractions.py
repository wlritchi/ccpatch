"""Opt-in regression checks for real writer and live transcript evictions."""

import json
import os
import subprocess
import threading
import uuid
from collections.abc import Callable
from pathlib import Path

import conftest
import pytest
from test_stock_background import test_background_mods_and_resume as _background

Server = tuple[str, list[dict[str, object]]]
MARKER = "RETRACTED_FIXTURE_"
STREAM = conftest._stream


def _malformed(model: str, attempt: int) -> bytes:
    """Two separate assistant rows. No tool block despite stop_reason."""
    reply = STREAM(model).replace(b"msg_test", f"msg_bad_{attempt}".encode())
    start = reply.index(b"event: content_block_start")
    end = reply.index(b"event: message_delta")
    second = reply[start:end].replace(b'"index": 0', b'"index": 1')
    marker = f"{MARKER}{attempt}".encode()
    first = (
        reply[:end]
        .replace(b'"type": "text"', b'"type": "thinking"')
        .replace(b'"text_delta"', b'"thinking_delta"')
        .replace(b'"text":', b'"thinking":')
        .replace(b"mock reply", marker + b"_first")
        .replace(
            b"event: content_block_stop",
            conftest._sse(
                "content_block_delta",
                {
                    "type": "content_block_delta",
                    "index": 0,
                    "delta": {
                        "type": "signature_delta",
                        "signature": "fixture-signature",
                    },
                },
            )
            + b"event: content_block_stop",
        )
    )
    return (
        first
        + second.replace(b"mock reply", marker + b"_last")
        + reply[end:].replace(b"end_turn", b"tool_use")
    )


@pytest.fixture
def stock(
    tmp_path: Path, recording_server: Server
) -> Callable[..., subprocess.Popen[str]]:
    wrapper = os.getenv("CCPATCH_STOCK_CLAUDE")
    if not wrapper:
        pytest.skip("set CCPATCH_STOCK_CLAUDE to the stock wrapper")
    home = tmp_path / "home"
    work = tmp_path / "work"
    runtime = tmp_path / "run"
    for directory in (home, work, runtime):
        directory.mkdir(mode=0o700)
    env = {
        "PATH": os.environ["PATH"],
        "HOME": str(home),
        "TMPDIR": str(tmp_path),
        "XDG_RUNTIME_DIR": str(runtime),
        "CLAUDE_CONFIG_DIR": str(tmp_path / "config"),
        "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1",
        "CLAUDE_CODE_DISABLE_OFFICIAL_MARKETPLACE_AUTOINSTALL": "1",
        "ANTHROPIC_API_KEY": "local-test-key",
        "ANTHROPIC_BASE_URL": recording_server[0],
    }

    def launch(
        *args: str, purge: bool = False, prompt: str = "print-marker"
    ) -> subprocess.Popen[str]:
        return subprocess.Popen(  # noqa: S603 - isolated home and loopback API
            [
                str(Path(wrapper).resolve()),
                *(
                    ["purge", "--yes", str(work)]
                    if purge
                    else [
                        "-p",
                        "--model",
                        "claude-sonnet-4-6",
                        "--tools",
                        "",
                        *args,
                        "--",
                        prompt,
                    ]
                ),
            ],
            env=env,
            cwd=work,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )

    return launch


def _records(transcript: Path, count: int) -> list[dict]:
    folder = transcript.with_suffix("") / "ccpatch-retracted"
    files = list(folder.glob("*.json"))
    assert len(files) == count
    assert folder.stat().st_mode & 0o077 == 0
    entries = []
    for file in files:
        assert file.stat().st_mode & 0o077 == 0
        entry = json.loads(file.read_text())
        assert entry["type"] == "ccpatch-retracted"
        assert entry["sessionId"] == transcript.stem
        assert entry["originalUuid"] == file.stem
        assert entry["origin"]["kind"] == "model"
        assert "uuid" not in entry and "message" not in entry
        assert json.loads(entry["payloadJson"])["uuid"] == file.stem
        entries.append(entry)
    entries.sort(key=lambda e: e["placement"]["index"])
    return entries


def _check(transcript: Path, bodies: list[dict[str, object]], count: int) -> list[dict]:
    text = transcript.read_text()
    assert MARKER not in text
    assert MARKER not in json.dumps(bodies)
    assert "ccpatch.retracted" not in text
    entries = _records(transcript, count)
    removed = [
        uid
        for line in text.splitlines()
        for uid in json.loads(line).get("retractedMessageUuids", [])
    ]
    assert [entry["originalUuid"] for entry in entries] == removed
    assert len(set(removed)) == count
    for first, second in zip(entries[::2], entries[1::2], strict=True):
        assert first["placement"]["nextUuid"] == second["originalUuid"]
        assert second["placement"]["previousUuid"] == first["originalUuid"]
        assert first["retractedWith"] == [second["originalUuid"]]
        block = json.loads(first["payloadJson"])["message"]["content"][0]
        assert block["type"] == "thinking" and "_first" in block["thinking"]
        assert block["signature"] == "fixture-signature"
        assert "_last" in second["payloadJson"]
    return entries


def test_print_retries_and_resume(
    tmp_path: Path,
    stock: Callable[..., subprocess.Popen[str]],
    recording_server: Server,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    attempts = iter([1, 2, 0, 3, 0])

    def stream(model: str) -> bytes:
        attempt = next(attempts, 0)
        return _malformed(model, attempt) if attempt else STREAM(model)

    monkeypatch.setattr(conftest, "_stream", stream)
    sid = str(uuid.uuid4())
    old = []
    for option, count in [("--session-id", 4), ("--resume", 6)]:
        with stock(option, sid) as process:
            out, err = process.communicate(timeout=45)
            assert process.returncode == 0, err
            assert "mock reply" in out
        transcript = next(tmp_path.glob(f"config/projects/*/{sid}.jsonl"))
        entries = _check(transcript, recording_server[1], count)
        assert entries[: len(old)] == old
        old = entries
        for entry in entries:
            row = json.loads(entry["payloadJson"])
            assert row["timestamp"] and row["requestRef"] and row["version"]
            assert row["message"]["id"].startswith("msg_bad_")
            assert row["message"]["usage"]["input_tokens"] == 10
            assert entry["placement"]["parentUuid"] == row["parentUuid"]
            assert entry["placement"]["diskIndex"] >= entry["placement"]["index"]
            live = json.loads(entry.get("livePayloadJson", entry["payloadJson"]))
            assert live["message"]["content"] == row["message"]["content"]

    with stock("--resume", sid, prompt="/compact") as process:
        _, err = process.communicate(timeout=45)
        assert process.returncode == 0, err
    assert any(
        json.loads(line).get("subtype") == "compact_boundary"
        for line in transcript.read_text().splitlines()
    )
    assert _records(transcript, 6) == old
    assert MARKER not in json.dumps(recording_server[1])

    # Purge this test's throwaway project only. Sidecars must share its lifetime.
    with stock(purge=True) as process:
        _, err = process.communicate(timeout=45)
        assert process.returncode == 0, err
    assert not transcript.exists()
    assert not list(tmp_path.rglob("ccpatch-retracted"))


def test_exit_during_retry(
    tmp_path: Path,
    stock: Callable[..., subprocess.Popen[str]],
    recording_server: Server,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """No completed turn, no follow-up assistant, no one-second grace period."""
    retry = threading.Event()
    release = threading.Event()

    def stream(model: str) -> bytes:
        if len(recording_server[1]) == 1:
            return _malformed(model, 1)
        retry.set()
        release.wait(timeout=30)
        return STREAM(model)

    monkeypatch.setattr(conftest, "_stream", stream)
    with stock() as process:
        try:
            assert retry.wait(timeout=20)
            transcript = next(tmp_path.glob("config/projects/*/*.jsonl"))
            _records(transcript, 2)
        finally:
            process.terminate()
            release.set()
            process.communicate(timeout=20)
    assert MARKER not in json.dumps(recording_server[1])
    _records(transcript, 2)


def test_no_persistence(
    tmp_path: Path,
    stock: Callable[..., subprocess.Popen[str]],
    recording_server: Server,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        conftest,
        "_stream",
        lambda model: (
            _malformed(model, 1) if len(recording_server[1]) == 1 else STREAM(model)
        ),
    )
    with stock("--no-session-persistence") as process:
        out, err = process.communicate(timeout=45)
        assert process.returncode == 0, err
        assert "mock reply" in out and len(recording_server[1]) >= 2
    assert not list(tmp_path.rglob("ccpatch-retracted"))


def test_background_retries_and_resume(
    tmp_path: Path, recording_server: Server, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Use the same isolated launch/stop/resume and second plugin as the stock
    # smoke test. Auxiliary title requests must not consume a malformed reply.
    sent = set()

    def stream(model: str) -> bytes:
        body = recording_server[1][-1]
        if body.get("tools"):
            messages = json.dumps(body["messages"])
            marker = "resume-marker" if "resume-marker" in messages else "launch-marker"
            if marker in messages and marker not in sent:
                sent.add(marker)
                return _malformed(model, len(sent))
        return STREAM(model)

    monkeypatch.setattr(conftest, "_stream", stream)
    _background(tmp_path, recording_server)
    assert len(sent) == 2
    transcript = next(tmp_path.glob("config/projects/*/*.jsonl"))
    _check(transcript, recording_server[1], 4)
