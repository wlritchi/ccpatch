"""The stock wrapper's `--thinking-display summarized` for `-p` runs."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import threading
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

ROOT = Path(__file__).parents[2]
SCRIPT = ROOT / "nix/thinking-display.sh"
SUMMARIZED = ["--thinking-display", "summarized"]


def _added_args(args: list[str], env: dict[str, str] | None = None) -> list[str]:
    bash = shutil.which("bash")
    assert bash is not None
    result = subprocess.run(  # noqa: S603 - Run the wrapper's shell function.
        [
            bash,
            "-c",
            'set -euo pipefail; source "$0"; ccpatch_thinking_display_args "$@";'
            ' printf "%s\\n" "${ccpatch_thinking_args[@]}"',
            str(SCRIPT),
            *args,
        ],
        env={"PATH": os.environ["PATH"], **(env or {})},
        capture_output=True,
        text=True,
        check=True,
    )
    return [line for line in result.stdout.splitlines() if line]


@pytest.mark.parametrize(
    "args",
    [
        ["-p", "hello"],
        ["--print", "hello"],
        ["hello", "-p"],
        ["-cp", "hello"],
        ["--model", "opus", "-p", "--output-format", "json", "hello"],
    ],
)
def test_print_runs_request_summaries(args: list[str]) -> None:
    assert _added_args(args) == SUMMARIZED


@pytest.mark.parametrize(
    "args",
    [
        [],
        ["hello"],
        ["-c"],
        ["--permission-mode", "plan"],
        ["-p", "--thinking-display", "omitted", "hello"],
        ["--thinking-display=updates", "-p", "hello"],
        ["--", "-p"],
        ["--append-system-prompt", "x-p"],
        ["-p5"],
    ],
)
def test_other_runs_are_unchanged(args: list[str]) -> None:
    assert _added_args(args) == []


def test_environment_turns_summaries_off() -> None:
    assert _added_args(["-p", "hello"], {"CCPATCH_THINKING_SUMMARIES": "0"}) == []
    assert _added_args(["-p", "hello"], {"CCPATCH_THINKING_SUMMARIES": "1"}) == (
        SUMMARIZED
    )


def test_stock_build_checks_for_the_flag() -> None:
    stock = (ROOT / "nix/claude-code-stock.nix").read_text()
    assert "grep -qaF -- '--thinking-display <display>'" in stock
    assert "thinkingDisplay = true;" in stock


# --- host check against a stock executable ---------------------------------


def _sse(event: str, data: dict[str, object]) -> bytes:
    return f"event: {event}\ndata: {json.dumps(data)}\n\n".encode()


def _stream(model: str) -> bytes:
    usage = {"input_tokens": 10, "output_tokens": 5}
    return b"".join(
        [
            _sse(
                "message_start",
                {
                    "type": "message_start",
                    "message": {
                        "id": "msg_test",
                        "type": "message",
                        "role": "assistant",
                        "model": model,
                        "content": [],
                        "stop_reason": None,
                        "usage": usage,
                    },
                },
            ),
            _sse(
                "content_block_start",
                {
                    "type": "content_block_start",
                    "index": 0,
                    "content_block": {"type": "text", "text": ""},
                },
            ),
            _sse(
                "content_block_delta",
                {
                    "type": "content_block_delta",
                    "index": 0,
                    "delta": {"type": "text_delta", "text": "mock reply"},
                },
            ),
            _sse("content_block_stop", {"type": "content_block_stop", "index": 0}),
            _sse(
                "message_delta",
                {
                    "type": "message_delta",
                    "delta": {"stop_reason": "end_turn"},
                    "usage": {"output_tokens": 5},
                },
            ),
            _sse("message_stop", {"type": "message_stop"}),
        ]
    )


@pytest.fixture
def recording_server() -> Iterator[tuple[str, list[dict[str, object]]]]:
    bodies: list[dict[str, object]] = []

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, format: str, *args: object) -> None:
            pass

        def _send(self, payload: bytes, content_type: str) -> None:
            self.send_response(200)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def do_GET(self) -> None:
            self._send(b"{}", "application/json")

        def do_POST(self) -> None:
            raw = self.rfile.read(int(self.headers.get("Content-Length") or 0))
            body = json.loads(raw) if raw else {}
            if not self.path.startswith("/v1/messages") or "count_tokens" in self.path:
                self._send(b'{"input_tokens": 10}', "application/json")
                return
            bodies.append(body)
            model = str(body.get("model", "mock"))
            if body.get("stream"):
                self._send(_stream(model), "text/event-stream")
                return
            message = {
                "id": "msg_test",
                "type": "message",
                "role": "assistant",
                "model": model,
                "content": [{"type": "text", "text": "mock reply"}],
                "stop_reason": "end_turn",
                "usage": {"input_tokens": 10, "output_tokens": 5},
            }
            self._send(json.dumps(message).encode(), "application/json")

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}", bodies
    finally:
        server.shutdown()
        server.server_close()


@pytest.mark.parametrize(
    ("args", "env", "expected"),
    [
        (["-p", "hello"], {}, "summarized"),
        (["-p", "--output-format", "json", "hello"], {}, "summarized"),
        (["-p", "hello"], {"CCPATCH_THINKING_SUMMARIES": "0"}, "omitted"),
        (["-p", "--thinking-display", "omitted", "hello"], {}, "omitted"),
    ],
)
def test_stock_wrapper_request_body(
    tmp_path: Path,
    recording_server: tuple[str, list[dict[str, object]]],
    args: list[str],
    env: dict[str, str],
    expected: str,
) -> None:
    wrapper = os.environ.get("CCPATCH_STOCK_CLAUDE")
    if wrapper is None:
        pytest.skip("set CCPATCH_STOCK_CLAUDE to the stock `claude` wrapper")
    url, bodies = recording_server
    config = tmp_path / "config"
    config.mkdir()
    subprocess.run(  # noqa: S603 - Run the stock wrapper under test.
        [wrapper, *args],
        env={
            "PATH": os.environ["PATH"],
            "HOME": str(tmp_path),
            "CLAUDE_CONFIG_DIR": str(config),
            "ANTHROPIC_BASE_URL": url,
            "ANTHROPIC_API_KEY": "sk-ant-test-not-a-real-key",
            **env,
        },
        cwd=tmp_path,
        capture_output=True,
        text=True,
        timeout=120,
        check=True,
    )
    displays = [
        thinking.get("display")
        for body in bodies
        if isinstance(thinking := body.get("thinking"), dict)
    ]
    assert displays, f"no request with thinking in {bodies!r}"
    assert set(displays) == {expected}
