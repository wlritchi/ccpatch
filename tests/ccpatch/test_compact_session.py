"""Real tool dispatch, native summary, and continuation on a single prompt."""

import json
import os
import shutil
import subprocess
import threading
import time
import uuid
from collections.abc import Callable
from itertools import count
from pathlib import Path
from typing import Any

import pytest
from conftest import stream_reply

PROMPT = "compact-fixture-start"
SUMMARY = "compact-fixture-summary"
DONE = "compact-fixture-done"
CHILD = "compact-fixture-child"
FOLLOW_UP = "compact-fixture-follow-up"


@pytest.fixture
def hold_summary() -> threading.Event:
    return threading.Event()


@pytest.fixture(params=["CCPATCH_STOCK_CLAUDE", "CCPATCH_COMPACT_BASELINE"])
def executable(request: pytest.FixtureRequest) -> tuple[str, str]:
    path = os.environ.get(request.param)
    if not path:
        pytest.skip(f"set {request.param} to exercise this build")
    prefix = "" if request.param == "CCPATCH_COMPACT_BASELINE" else "mcp__ccpatch__"
    return str(Path(path).resolve()), prefix + "compact_session"


@pytest.fixture
def message_stream(
    tmp_path: Path,
    executable: tuple[str, str],
    mode: str,
    hold_summary: threading.Event,
) -> Callable[[dict[str, Any]], bytes]:
    _, tool = executable
    path = tmp_path / "work" / "fixture"

    def reply(body: dict[str, Any]) -> dict[str, Any]:
        text = json.dumps(body.get("messages"))
        names = [t.get("name") for t in body.get("tools", [])]
        if FOLLOW_UP in text:
            return {"type": "text", "text": DONE}
        if mode == "subagent":
            if tool in names and PROMPT in text and "toolu_agent" not in text:
                return {
                    "type": "tool_use",
                    "name": "Agent",
                    "id": "toolu_agent",
                    "input": {
                        "description": "compact fixture",
                        "prompt": CHILD,
                        "subagent_type": "general-purpose",
                    },
                }
            if CHILD in str(body["messages"][0]) and "toolu_child" not in text:
                # Simulate a model that calls the tool even though it is hidden.
                return {
                    "type": "tool_use",
                    "name": tool,
                    "id": "toolu_child",
                    "input": {},
                }
            return {"type": "text", "text": DONE}
        if PROMPT in text and "<summary>" in text:
            if mode == "interrupt":
                hold_summary.wait(30)
            return {"type": "text", "text": f"<summary>{SUMMARY}</summary>"}
        if tool in names and PROMPT in text and "toolu_compact" not in text:
            # The reactive compactor keeps the newest tool pair. Give it
            # older assistant messages to summarize, as on patched 2.1.337.
            for i in range(2):
                if f"toolu_read{i}" not in text:
                    return {
                        "type": "tool_use",
                        "name": "Read",
                        "id": f"toolu_read{i}",
                        "input": {"file_path": str(path)},
                    }
            return {
                "type": "tool_use",
                "name": tool,
                "id": "toolu_compact",
                "input": {},
            }
        if tool in names and SUMMARY in text and "toolu_again" not in text:
            return {"type": "tool_use", "name": tool, "id": "toolu_again", "input": {}}
        return {"type": "text", "text": DONE}

    numbers = count(1)

    def stream(body: dict[str, Any]) -> bytes:
        block = reply(body)
        start: dict[str, object]
        delta: dict[str, object]
        if block["type"] == "tool_use":
            start = {**block, "input": {}}
            delta = {
                "type": "input_json_delta",
                "partial_json": json.dumps(block["input"]),
            }
        else:
            start = {"type": "text", "text": ""}
            delta = {"type": "text_delta", "text": block["text"]}
        return stream_reply(str(body["model"]), [(start, [delta])], next(numbers))

    return stream


def _check_round_trip(
    bodies: list[dict[str, Any]], rows: list[dict[str, Any]], tool: str
) -> None:
    requests = [b for b in bodies if b.get("tools") and b.get("stream")]
    assert all(tool in [t.get("name") for t in b["tools"]] for b in requests)
    messages = [json.dumps(b["messages"]) for b in requests]
    assert len(messages) == 6
    start, read, second, compact, resumed, again = messages
    assert (
        PROMPT in start and "fixture-file-content" in read and "toolu_read1" in second
    )
    assert (
        "<summary>" in compact
        and PROMPT in compact
        and "fixture-file-content" in compact
    )
    assert SUMMARY in resumed and PROMPT not in resumed and "toolu_read0" not in resumed
    assert "toolu_compact" in resumed and "Compaction scheduled" in resumed
    assert "toolu_again" in again and "300s cooldown" in again

    # Inspect actual conversation records, excluding debug copies of API requests.
    users = [r for r in rows if r["type"] == "user"]
    assert len({r["promptId"] for r in users}) == 1
    assert [
        r["message"]["content"]
        for r in users
        if isinstance(r["message"]["content"], str) and not r.get("isCompactSummary")
    ] == [PROMPT]
    (boundary,) = [r for r in rows if r.get("subtype") == "compact_boundary"]
    (summary,) = [r for r in users if r.get("isCompactSummary")]
    assert SUMMARY in summary["message"]["content"]
    assert boundary["compactMetadata"]["trigger"] == "auto"
    assert not any(r.get("subtype") == "ccpatch.retracted" for r in rows)
    calls = {}
    results = {}
    for row in rows:
        if row["type"] not in {"user", "assistant"}:
            continue
        content = row["message"]["content"]
        if not isinstance(content, list):
            continue
        for block in content:
            if not isinstance(block, dict):
                continue
            if block["type"] == "tool_use":
                assert block["id"] not in calls
                calls[block["id"]] = row["uuid"]
            if block["type"] == "tool_result":
                key = block["tool_use_id"]
                assert key not in results and not block.get("is_error")
                assert row["parentUuid"] == calls[key]
                results[key] = row["uuid"]
    assert (
        calls.keys()
        == results.keys()
        == {"toolu_read0", "toolu_read1", "toolu_compact", "toolu_again"}
    )
    kept = boundary["compactMetadata"]["preservedMessages"]
    assert kept["anchorUuid"] == summary["uuid"]
    assert kept["uuids"] == [calls["toolu_compact"], results["toolu_compact"]]


@pytest.mark.parametrize(
    "mode", ["print", "interactive", "background", "subagent", "disabled", "interrupt"]
)
def test_compact_session(
    tmp_path: Path,
    recording_server: tuple[str, list[dict[str, Any]]],
    executable: tuple[str, str],
    mode: str,
    hold_summary: threading.Event,
) -> None:
    binary, tool = executable
    url, bodies = recording_server
    work = tmp_path / "work"
    config = tmp_path / "config"
    runtime = tmp_path / "run"
    for directory in (work, config, runtime):
        directory.mkdir(mode=0o700)
    (work / "fixture").write_text("fixture-file-content")
    (config / ".claude.json").write_text(
        json.dumps(
            {
                "hasCompletedOnboarding": True,
                "theme": "dark",
                "customApiKeyResponses": {"approved": ["local-test-key"]},
                "projects": {str(work): {"hasTrustDialogAccepted": True}},
            }
        )
    )
    env = {
        "PATH": os.environ["PATH"],
        "HOME": str(tmp_path),
        "TMPDIR": str(tmp_path),
        "XDG_RUNTIME_DIR": str(runtime),
        "CLAUDE_CONFIG_DIR": str(config),
        "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1",
        "CLAUDE_CODE_DISABLE_OFFICIAL_MARKETPLACE_AUTOINSTALL": "1",
        "ANTHROPIC_API_KEY": "local-test-key",
        "ANTHROPIC_BASE_URL": url,
        "TERM": "xterm-256color",
    }

    if mode == "disabled":
        env["DISABLE_AUTO_COMPACT"] = "1"

    def run(*args: str) -> str:
        result = subprocess.run(  # noqa: S603 - isolated CLI or private tmux
            args,
            env=env,
            cwd=work,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=45,
            check=False,
        )
        assert result.returncode == 0, result.stdout + result.stderr
        return result.stdout

    tmux = [
        shutil.which("tmux") or "tmux",
        "-L",
        f"compact-{uuid.uuid4().hex}",
        "-f",
        "/dev/null",
    ]
    terminal = mode in {"interactive", "interrupt"}
    try:
        if terminal:
            run(*tmux, "new-session", "-d", "-x", "120", "-y", "40", binary, PROMPT)
        elif mode == "background":
            assert "backgrounded" in run(binary, "--bg", "--", PROMPT)
        else:
            assert DONE in run(binary, "-p", PROMPT)

        deadline = time.monotonic() + 30
        if mode == "interrupt":
            while not any("<summary>" in str(b.get("messages")) for b in bodies):
                assert time.monotonic() < deadline, "summary request never started"
                time.sleep(0.05)
            run(*tmux, "send-keys", "Escape")
            time.sleep(0.5)
            hold_summary.set()
            run(*tmux, "send-keys", "-l", FOLLOW_UP)
            time.sleep(0.2)
            run(*tmux, "send-keys", "Enter")

        while True:
            rows = [
                json.loads(line)
                for file in config.glob("projects/*/*.jsonl")
                for line in file.read_text().splitlines(keepends=True)
                if line.endswith("\n")
            ]
            if any(
                r["type"] == "assistant" and DONE in str(r["message"]) for r in rows
            ):
                break
            assert time.monotonic() < deadline, (
                run(*tmux, "capture-pane", "-p") if terminal else "no final reply"
            )
            time.sleep(0.1)
        if terminal or mode == "background":
            # The old mod submitted another prompt after turn.complete.
            time.sleep(1)
        if mode in {"disabled", "interrupt", "subagent"}:
            assert not any(r.get("subtype") == "compact_boundary" for r in rows)
            messages = [
                b["messages"] for b in bodies if b.get("tools") and b.get("stream")
            ]
            if mode == "subagent":
                child = [b for b in bodies if CHILD in str(b["messages"][0])]
                assert len(child) == 2
                assert all(
                    tool not in [t.get("name") for t in b["tools"]] for b in child
                )
                assert any(
                    block.get("tool_use_id") == "toolu_child" and block.get("is_error")
                    for message in child[1]["messages"]
                    for block in message["content"]
                    if isinstance(block, dict)
                )
            else:
                assert len(messages) == (5 if mode == "interrupt" else 4)
                assert "Compaction scheduled" in str(messages[-1])
                assert SUMMARY not in str(messages[-1])
                if mode == "interrupt":
                    assert FOLLOW_UP in str(messages[-1])
        else:
            _check_round_trip(bodies, rows, tool)
            if mode == "print":
                (transcript,) = config.glob("projects/*/*.jsonl")
                before = len(bodies)
                assert DONE in run(binary, "-p", "--resume", transcript.stem, FOLLOW_UP)
                (restored,) = [
                    str(b["messages"])
                    for b in bodies[before:]
                    if b.get("tools") and b.get("stream")
                ]
                assert (
                    SUMMARY in restored
                    and FOLLOW_UP in restored
                    and PROMPT not in restored
                )
                assert "toolu_compact" in restored and "300s cooldown" in restored
    finally:
        hold_summary.set()
        if terminal:
            run(*tmux, "kill-server")
        if (config / "daemon.lock").exists():
            run(binary, "daemon", "stop", "--any")
