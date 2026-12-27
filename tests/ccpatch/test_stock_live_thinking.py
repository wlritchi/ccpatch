"""Exercise the packaged plugin in tmux with the response held open at each check."""

import json
import os
import re
import shutil
import subprocess
import threading
import time
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from io import BufferedIOBase
from pathlib import Path
from queue import Empty, Queue
from uuid import uuid4

import pytest


class Stream:
    def __init__(self, output: BufferedIOBase) -> None:
        self.output = output
        self.closed = threading.Event()
        self.index = 0

    def send(self, event: str, **data: object) -> None:
        frame = json.dumps({"type": event, **data})
        self.output.write(f"event: {event}\ndata: {frame}\n\n".encode())
        self.output.flush()

    def start(self, kind: str, **fields: object) -> None:
        self.send(
            "content_block_start",
            index=self.index,
            content_block={"type": kind, **fields},
        )

    def delta(self, kind: str, **fields: str) -> None:
        self.send(
            "content_block_delta", index=self.index, delta={"type": kind, **fields}
        )

    def stop(self) -> None:
        self.send("content_block_stop", index=self.index)
        self.index += 1

    def think(self, text: str) -> None:
        self.start("thinking", thinking="", signature="")
        self.delta("thinking_delta", thinking=text)

    def finish_thinking(self) -> None:
        self.delta("signature_delta", signature="TEST_SIGNATURE")
        self.stop()

    def end(self, reason: str) -> None:
        self.send(
            "message_delta",
            delta={"stop_reason": reason, "stop_sequence": None},
            usage={"output_tokens": 30},
        )
        self.send("message_stop")
        self.closed.set()


class Terminal:
    def __init__(self, home: Path, env: dict[str, str], tmux: str) -> None:
        self.home = home
        self.env = env
        self.command = [tmux, "-L", f"ccpatch-live-{uuid4().hex}", "-f", "/dev/null"]
        self.requests: Queue[tuple[str, Stream]] = Queue()

    def tmux(self, *args: str) -> str:
        return subprocess.check_output(  # noqa: S603 - Private test server.
            [*self.command, *args], env=self.env, cwd=self.home, text=True, timeout=10
        )

    def press(self, key: str) -> None:
        self.tmux("send-keys", key)

    def screen(self, marker: str, *absent: str) -> str:
        deadline = time.monotonic() + 15
        while True:
            pane = self.tmux("capture-pane", "-p")
            if marker in pane and all(s not in pane for s in absent):
                return pane
            assert time.monotonic() < deadline, (marker, absent, pane)
            time.sleep(0.08)

    def request(self) -> tuple[str, Stream]:
        try:
            return self.requests.get(timeout=20)
        except Empty:
            pytest.fail(
                "No model request. Terminal shows\n" + self.tmux("capture-pane", "-p")
            )


@pytest.fixture
def terminal(tmp_path: Path) -> Iterator[Terminal]:
    wrapper = os.environ.get("CCPATCH_STOCK_CLAUDE")
    if not wrapper:
        pytest.skip("set CCPATCH_STOCK_CLAUDE to the built stock wrapper")
    tmux = shutil.which("tmux")
    assert tmux, "the live thinking host checks require tmux"
    home = tmp_path.resolve()
    config = home / "config"
    config.mkdir()
    (config / ".claude.json").write_text(
        json.dumps(
            {
                "hasCompletedOnboarding": True,
                "theme": "dark",
                "projects": {str(home): {"hasTrustDialogAccepted": True}},
                "customApiKeyResponses": {"approved": ["local-test-key"]},
            }
        )
    )
    (config / "settings.json").write_text('{"showThinkingSummaries":true}')
    streams: list[Stream] = []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: object) -> None:
            pass

        def do_POST(self) -> None:
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            message = {
                "id": f"msg_{uuid4().hex}",
                "type": "message",
                "role": "assistant",
                "model": "claude-sonnet-4-6",
                "content": [],
                "stop_reason": None,
                "stop_sequence": None,
                "usage": {"input_tokens": 30, "output_tokens": 0},
            }
            self.send_response(200)
            if not body.get("stream"):
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                message.update(
                    content=[{"type": "text", "text": "title"}], stop_reason="end_turn"
                )
                self.wfile.write(json.dumps(message).encode())
                return
            self.send_header("Content-Type", "text/event-stream")
            self.end_headers()
            stream = Stream(self.wfile)
            streams.append(stream)
            stream.send("message_start", message=message)
            if "Agent" not in {t["name"] for t in body.get("tools", [])}:
                # Side requests such as title generation.
                stream.start("text", text="")
                stream.delta("text_delta", text="title")
                stream.stop()
                stream.end("end_turn")
                return
            ui.requests.put((json.dumps(body["messages"][-1]), stream))
            stream.closed.wait(120)

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    ui = Terminal(
        home,
        {
            "PATH": os.environ["PATH"],
            "TERM": "xterm-256color",
            "SHELL": "/bin/bash",
            "HOME": str(home),
            "TMPDIR": str(home),
            "XDG_RUNTIME_DIR": str(home),
            "CLAUDE_CONFIG_DIR": str(config),
            "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1",
            "CLAUDE_CODE_DISABLE_OFFICIAL_MARKETPLACE_AUTOINSTALL": "1",
            "DISABLE_AUTOUPDATER": "1",
            "ANTHROPIC_API_KEY": "local-test-key",
            "ANTHROPIC_BASE_URL": f"http://127.0.0.1:{server.server_port}",
        },
        tmux,
    )
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        ui.tmux(
            "new-session",
            "-d",
            "-x",
            "110",
            "-y",
            "40",
            str(Path(wrapper).resolve()),
            "--model",
            "claude-sonnet-4-6",
            "--permission-mode",
            "default",
            "--tools",
            "Agent,Read",
            "--allowedTools",
            "Agent",
            "--",
            "test live thinking",
        )
        yield ui
    finally:
        for stream in streams:
            stream.closed.set()
        server.shutdown()
        thread.join()
        server.server_close()
        ui.tmux("kill-server")


def test_live_markdown(terminal: Terminal) -> None:
    ui = terminal
    _, main = ui.request()
    main.start("redacted_thinking", data="OPAQUE_DATA")
    main.stop()
    main.think("**EARLY_MARK**")
    ui.screen("∴ EARLY_MARK", "**EARLY_MARK**", "OPAQUE_DATA")
    assert re.search(r"\x1b\[1m[^\n]*EARLY_MARK", ui.tmux("capture-pane", "-pe"))
    main.delta("thinking_delta", thinking="\n\nSECOND_MARK")
    assert "EARLY_MARK" in ui.screen("SECOND_MARK")
    ui.press("C-o")
    ui.screen("Showing detailed transcript", "EARLY_MARK")
    ui.press("C-o")
    ui.screen("SECOND_MARK")
    main.delta("thinking_delta", thinking="\n\nparagraph" * 50 + "\n\nLAST_MARK")
    ui.screen("LAST_MARK", "EARLY_MARK")
    ui.press("C-Home")
    ui.screen("EARLY_MARK", "LAST_MARK")
    ui.press("C-End")
    ui.screen("LAST_MARK")
    main.finish_thinking()
    main.start("text", text="")
    main.delta("text_delta", text="ANSWER_MARK")
    main.stop()
    main.end("end_turn")
    assert ui.screen("ANSWER_MARK", "TEST_SIGNATURE").count("LAST_MARK") == 1


def test_interrupt(terminal: Terminal) -> None:
    ui = terminal
    _, main = ui.request()
    main.think("INTERRUPTED_MARK")
    ui.screen("INTERRUPTED_MARK")
    ui.press("Escape")
    ui.screen("manual mode", "INTERRUPTED_MARK", "esc to interrupt")
    ui.press("C-u")
    ui.press("retry")
    time.sleep(0.3)
    ui.press("Enter")
    _, new = ui.request()
    new.think("FRESH_MARK")
    ui.screen("FRESH_MARK", "INTERRUPTED_MARK")


def test_parallel_views(terminal: Terminal) -> None:
    ui = terminal
    _, first = ui.request()
    for name in ("A", "B"):
        first.start("tool_use", name="Agent", id=f"toolu_{name}", input={})
        args = {
            "description": f"Agent {name}",
            "prompt": f"Child {name}",
            "run_in_background": True,
        }
        first.delta("input_json_delta", partial_json=json.dumps(args))
        first.stop()
    first.end("tool_use")
    streams = {}
    for _ in range(3):
        prompt, stream = ui.request()
        name = next((n for n in ("A", "B") if f"Child {n}" in prompt), "main")
        streams[name] = stream
        stream.think(f"**LIVE_{name}**")
    assert streams.keys() == {"main", "A", "B"}
    ui.screen("∴ LIVE_main", "LIVE_A", "LIVE_B")
    ui.press("Down")
    ui.screen("to select")
    ui.press("Down")
    ui.screen("enter to view")
    ui.press("Enter")
    ui.screen("∴ LIVE_A", "LIVE_B", "LIVE_main")
    ui.press("Down")
    ui.screen("enter to view")
    ui.press("Enter")
    ui.screen("∴ LIVE_B", "LIVE_A", "LIVE_main")
    streams["A"].delta("thinking_delta", thinking=" A_MORE")
    streams["B"].delta("thinking_delta", thinking=" B_MORE")
    ui.screen("B_MORE", "A_MORE", "LIVE_main")
    ui.press("Up")
    ui.screen("enter to view")
    ui.press("Enter")
    ui.screen("A_MORE", "B_MORE", "LIVE_main")
    ui.press("Up")
    ui.screen("enter to view")
    ui.press("Enter")
    ui.screen("∴ LIVE_main", "LIVE_A", "LIVE_B")


def test_oversized_preview(terminal: Terminal) -> None:
    ui = terminal
    _, main = ui.request()
    main.think("FIRST_PAGE " + "abcde " * 17000 + "LAST_PAGE")
    screen = ui.screen("Thinking 2/2", "FIRST_PAGE")
    assert "LAST_PAGE" in screen

    # Fullscreen tmux passes a click as an SGR button press and release.
    def click(label: str, screen: str) -> None:
        for y, row in enumerate(screen.splitlines(), 1):
            if label in row:
                x = row.index(label) + 1
                ui.tmux("send-keys", "-l", f"\x1b[<0;{x};{y}M\x1b[<0;{x};{y}m")
                return
        pytest.fail(f"missing {label} on screen")

    click("Earlier", screen)
    screen = ui.screen("Thinking 1/2", "LAST_PAGE")
    ui.press("C-Home")
    ui.screen("FIRST_PAGE")
    ui.press("C-End")
    click("Later", ui.screen("Thinking 1/2"))
    ui.screen("LAST_PAGE", "FIRST_PAGE")
