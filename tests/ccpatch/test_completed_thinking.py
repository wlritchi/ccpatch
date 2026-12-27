"""Exercise the real terminal renderer with an isolated, loopback Messages stream."""

import json
import os
import shutil
import subprocess
import time
import uuid
from collections.abc import Callable, Sequence
from pathlib import Path

import pytest

# Group consecutive reads across thinking, then follow with an ordinary
# tool group and a standalone block. No fixture text appears in the prompt.
STEPS: list[list[int | str]] = [
    ["idea1", 0, 1],
    ["idea2", 2, 3],
    ["idea3", "interlude", 4, 5],
    ["plain", 6, 7],
    ["idea4", "done-marker"],
]
PROMPT = "fixture-prompt"


def _stream(model: object, step: int, blocks: Sequence[int | str], work: Path) -> bytes:
    events = []

    def emit(event: str, **data: object) -> None:
        payload = json.dumps({"type": event, **data})
        events.append(f"event: {event}\ndata: {payload}\n\n")

    emit(
        "message_start",
        message={
            "id": f"msg_mock{step}",
            "type": "message",
            "role": "assistant",
            "model": model,
            "content": [],
            "stop_reason": None,
            "usage": {"input_tokens": 10, "output_tokens": 5},
        },
    )
    for i, value in enumerate(blocks):
        if isinstance(value, int):
            block = {
                "type": "tool_use",
                "id": f"toolu_mock{value}",
                "name": "Read",
                "input": {},
            }
            args = {"file_path": str(work / f"book{value}.txt")}
            delta = {"type": "input_json_delta", "partial_json": json.dumps(args)}
        elif value.startswith("idea"):
            block = {"type": "thinking", "thinking": ""}
            delta = {
                "type": "thinking_delta",
                "thinking": f"{value} **bold**\n\nSecond paragraph\n\nend-{value}",
            }
        else:
            block = {"type": "text", "text": ""}
            delta = {"type": "text_delta", "text": value}
        emit("content_block_start", index=i, content_block=block)
        emit("content_block_delta", index=i, delta=delta)
        if block["type"] == "thinking":
            emit(
                "content_block_delta",
                index=i,
                delta={"type": "signature_delta", "signature": "mockSignature"},
            )
        emit("content_block_stop", index=i)
    reason = "tool_use" if isinstance(blocks[-1], int) else "end_turn"
    emit("message_delta", delta={"stop_reason": reason}, usage={"output_tokens": 10})
    emit("message_stop")
    return "".join(events).encode()


@pytest.fixture
def message_stream(tmp_path: Path) -> Callable[[dict[str, object]], bytes]:
    steps = iter(enumerate(STEPS))

    def reply(body: dict[str, object]) -> bytes:
        step, blocks = (-1, ["other"])
        if PROMPT + "-standalone" in str(body.get("messages")):
            return _stream(
                body["model"], 0, ["idea1", "done-marker"], tmp_path / "work"
            )
        if body.get("tools") and PROMPT in str(body.get("messages")):
            step, blocks = next(steps, (step, blocks))
        return _stream(body["model"], step, blocks, tmp_path / "work")

    return reply


@pytest.mark.parametrize("mode", ["scrollback", "fullscreen", "standalone", "print"])
def test_completed_thinking(
    tmp_path: Path, recording_server: tuple[str, list[dict[str, object]]], mode: str
) -> None:
    wrapper = os.environ.get("CCPATCH_STOCK_CLAUDE")
    if not wrapper:
        pytest.skip("set CCPATCH_STOCK_CLAUDE to the built wrapper")
    url, bodies = recording_server
    config, work, runtime = (tmp_path / name for name in ("config", "work", "run"))
    for directory in (config, work, runtime):
        directory.mkdir(mode=0o700)
    for i in range(8):
        (work / f"book{i}.txt").write_text(f"fixture-result-{i}")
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
    (config / "settings.json").write_text(
        '{"showThinkingSummaries":true,"skipAutoPermissionPrompt":true}'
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
        "LANG": "C.UTF-8",
        "CLAUDE_CODE_NO_FLICKER": "1" if mode == "fullscreen" else "0",
    }

    def run(*args: str, check: bool = True) -> str:
        return subprocess.run(  # noqa: S603 - opt-in executable, isolated home
            args,
            env=env,
            cwd=work,
            capture_output=True,
            text=True,
            timeout=90,
            check=check,
            stdin=subprocess.DEVNULL,
        ).stdout

    args = [
        str(Path(wrapper).resolve()),
        "--model",
        "opus",
        "--allowedTools",
        "Read",
        "--",
        PROMPT,
    ]
    if mode == "print":
        args.insert(1, "-p")
        assert run(*args).strip() == "done-marker"
    else:
        tmux = shutil.which("tmux")
        if not tmux:
            pytest.skip("tmux is required to check terminal rendering")
        server = [tmux, "-L", f"ccpatch-thinking-{uuid.uuid4().hex}", "-f", "/dev/null"]

        def screen(marker: str) -> str:
            deadline = time.monotonic() + 45
            while True:
                pane = run(*server, "capture-pane", "-p", "-S", "-")
                if marker in pane and "done-marker" in pane:
                    return pane
                assert time.monotonic() < deadline, pane
                time.sleep(0.1)

        if mode == "standalone":
            args[-1] += "-standalone"
        run(*server, "new-session", "-d", "-x", "120", "-y", "85", *args)
        try:
            main = screen("done-marker")
            if mode == "standalone":
                assert main.count("∴ idea1 bold") == main.count("end-idea1") == 1, main
                assert "Thought for" not in main, main
                return
            assert "Read 4 files" in main, main
            run(*server, "send-keys", "C-o")
            detail = screen("Showing detailed transcript")
            run(*server, "send-keys", "C-o")
            restored = screen("Read 4 files")
        finally:
            run(*server, "kill-server", check=False)

        for pane in (main, restored, detail):
            for i in range(1, 5):
                assert pane.count(f"∴ idea{i} bold") == 1, pane
                assert pane.count(f"end-idea{i}") == 1, pane
        for pane in (main, restored):
            assert "Read(" not in pane and "Thought for" not in pane, pane
            assert pane.count("Read 2 files") == 2, pane
            rows = [
                "idea1 bold",
                "Read 4 files",
                "idea2 bold",
                "idea3 bold",
                "interlude",
                "Read 2 files",
                "plain",
                "idea4 bold",
                "done-marker",
            ]
            positions = [pane.index(row) for row in rows]
            assert sorted(positions) == positions, pane
        assert detail.count("Read(") == 8, detail
        for i in range(8):
            assert detail.count(f"book{i}.txt") == 1, detail

    messages = json.dumps([body.get("messages") for body in bodies])
    for i in range(8):
        assert f"fixture-result-{i}" in messages
