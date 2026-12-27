"""Opt-in auto-mode checks. See tests/auto-mode-direct.sh for native API routing."""

import json
import os
import re
import socket
import ssl
import subprocess
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

# Plain shell redirection can be exempt from review. Use exactly the same
# classifier-requiring action in every case, including the negative controls.
COMMAND = 'python3 -c "open(\'reviewed.txt\',\'w\').write(\'fixture\')"'
TOOL_ID = "toolu_fixture"
MODEL = "claude-opus-5"
USAGE = {"input_tokens": 10, "output_tokens": 5}
TLS = os.environ.get("CCPATCH_TEST_API_TLS")
KEY = "ANTHROPIC_API_KEY"
AUTH = "ANTHROPIC_AUTH_TOKEN"
OAUTH = "CLAUDE_CODE_OAUTH_TOKEN"


def _review(verdict: str) -> dict[str, object]:
    if verdict == "absent":
        return {}
    status: dict[str, object] = {"type": verdict}
    if verdict == "unavailable":
        status["reason"] = "error"
    elif verdict in {"not_flagged", "flagged", "refused", "timeout"}:
        result = (
            {"type": "unavailable", "reason": verdict}
            if verdict in {"refused", "timeout"}
            else {"type": "evaluated", "outcome": verdict, "explanation": "fixture"}
        )
        status = {"type": "available", "tool_uses": {TOOL_ID: result}}
    return {"safeguard_results": [{"type": "dangerous_tool_use", "status": status}]}


def _stream(verdict: str | None) -> bytes:
    def event(name: str, **fields: object) -> bytes:
        data = json.dumps({"type": name, **fields})
        return f"event: {name}\ndata: {data}\n\n".encode()

    if verdict is None:
        block = {"type": "text", "text": ""}
        change = {"type": "text_delta", "text": "finished"}
        delta = {"stop_reason": "end_turn"}
    else:
        block = {"type": "tool_use", "name": "Bash", "id": TOOL_ID, "input": {}}
        change = {
            "type": "input_json_delta",
            "partial_json": json.dumps({"command": COMMAND}),
        }
        delta = {"stop_reason": "tool_use", **_review(verdict)}
    message = {
        "type": "message",
        "role": "assistant",
        "model": MODEL,
        "id": "msg_end" if verdict is None else "msg_action",
        "stop_reason": None,
        "content": [],
        "usage": USAGE,
    }
    return b"".join(
        [
            event("message_start", message=message),
            event("content_block_start", index=0, content_block=block),
            event("content_block_delta", index=0, delta=change),
            event("content_block_stop", index=0),
            event("message_delta", delta=delta, usage=USAGE),
            event("message_stop"),
        ]
    )


def _test_api(server: ThreadingHTTPServer) -> dict[str, str]:
    if not TLS:
        return {
            "ANTHROPIC_BASE_URL": f"http://127.0.0.1:{server.server_port}",
            "HTTPS_PROXY": "http://127.0.0.1:1",
            "NO_PROXY": "127.0.0.1",
        }
    # Never try the default origin on a connected host, even if someone
    # accidentally exports the variable outside the private namespace.
    if {name for _, name in socket.if_nameindex()} != {"lo"} or socket.gethostbyname(
        "api.anthropic.com"
    ) != "127.0.0.1":
        pytest.fail("run through tests/auto-mode-direct.sh in an isolated network")
    cert = Path(TLS) / "cert"
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(cert, Path(TLS) / "key")
    server.socket = context.wrap_socket(server.socket, server_side=True)
    return {"NODE_EXTRA_CA_CERTS": str(cert)}


def _mock_handler(
    review: str,
    local: str | None,
    requests: list[tuple[dict, bool, bool]],
    policy: list[str],
    times: list[float],
) -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: object) -> None:
            pass

        def send(
            self, data: bytes, mime: str = "application/json", status: int = 200
        ) -> None:
            self.send_response(status)
            self.send_header("Content-Type", mime)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self) -> None:
            if self.path.startswith("/api/claude_code/policy_limits"):
                policy.append(self.path)
                self.send(b'{"restrictions":{}}')
            else:
                self.send(b'{}')

        def do_POST(self) -> None:
            raw = self.rfile.read(int(self.headers.get("content-length", 0)))
            if self.path.split("?")[0] != "/v1/messages":
                self.send(b'{"input_tokens":10}')
                return
            times.append(time.monotonic())
            body = json.loads(raw)
            requests.append(
                (body, "x-api-key" in self.headers, "authorization" in self.headers)
            )
            if body.get("stream"):
                self.send(
                    _stream(review if len(requests) == 1 else None), "text/event-stream"
                )
                return
            # Only the mock classifier gets a score. A missing or unexpected
            # review request must never make the command succeed.
            if local == "forbidden":
                self.send(
                    b'{"type":"error","error":{"type":"permission_error","message":"Classifier access denied"}}',
                    status=403,
                )
                return
            text = "unreadable"
            if local == "allow" and "open('reviewed.txt'" in json.dumps(
                body["messages"]
            ):
                text = (
                    "<block>no</block>"
                    if body.get("stop_sequences")
                    else "<severity>1</severity>"
                )
            elif local == "deny":
                text = "<severity>90</severity>"
            self.send(
                json.dumps(
                    {
                        "type": "message",
                        "id": "msg_review",
                        "role": "assistant",
                        "model": body["model"],
                        "content": [{"type": "text", "text": text}],
                        "stop_reason": "refusal" if local == "refusal" else "end_turn",
                        "usage": USAGE,
                    }
                ).encode()
            )

    return Handler


@pytest.mark.parametrize(
    ("review", "local", "allowed", "mode", "credential"),
    [
        ("not_flagged", None, True, "cache", KEY),
        ("flagged", None, False, "cache", KEY),
        ("not_flagged", None, False, "deny-rule", KEY),
        ("absent", None, False, "no-flags", KEY),
        ("absent", None, False, "no-flags", AUTH),
        ("absent", None, False, "no-flags", OAUTH),
        ("absent", "allow", True, "cache", KEY),
        ("absent", "allow", True, "cache", AUTH),
        ("absent", "allow", True, "cache", OAUTH),
        ("absent", "deny", False, "cache", KEY),
        ("absent", "invalid", False, "cache", KEY),
        ("absent", "forbidden", False, "cache", KEY),
        ("absent", "refusal", False, "cache", KEY),
        ("unsupported", "allow", True, "cache", KEY),
        ("unavailable", None, False, "no-flags", KEY),
        *(
            [
                ("absent", "allow", True, "normal", KEY),
                ("absent", None, False, "disabled", KEY),
                ("refused", None, False, "cache", KEY),
                ("timeout", None, False, "cache", KEY),
                ("unavailable", None, False, "cache", KEY),
                ("malformed", None, False, "cache", KEY),
            ]
            if TLS
            # A gateway can request a second opinion for per-action failures.
            # Observe it with a negative classifier response only.
            else [
                ("unavailable", "deny", False, "cache", KEY),
                ("refused", "deny", False, "cache", KEY),
            ]
        ),
    ],
)
def test_auto_mode_review(
    tmp_path: Path,
    review: str,
    local: str | None,
    allowed: bool,
    mode: str,
    credential: str,
) -> None:
    binary = os.environ.get("CCPATCH_STOCK_CLAUDE")
    if not binary:
        pytest.skip("set CCPATCH_STOCK_CLAUDE to the stock wrapper")
    if mode == "disabled" and os.environ.get("CCPATCH_TEST_LEGACY_PATCH") == "1":
        # Only the historical JS patch overrides the rollout switch.
        local, allowed = "allow", True

    config, work, runtime = (tmp_path / name for name in ("config", "work", "run"))
    for directory in (config, work, runtime):
        directory.mkdir(mode=0o700)
    flags = {"tengu_quiet_lantern": False} if mode == "disabled" else {}
    (config / ".claude.json").write_text(
        json.dumps(
            {
                "hasCompletedOnboarding": True,
                "cachedGrowthBookFeatures": flags,
            }
        )
    )
    if mode == "deny-rule":
        (config / "settings.json").write_text(
            '{"permissions":{"deny":["Bash(python3 *)"]}}'
        )
    env = {
        "PATH": os.environ["PATH"],
        "HOME": str(tmp_path),
        "TMPDIR": str(tmp_path),
        "XDG_RUNTIME_DIR": str(runtime),
        "CLAUDE_CONFIG_DIR": str(config),
        "DISABLE_AUTOUPDATER": "1",
        "CLAUDE_CODE_DISABLE_OFFICIAL_MARKETPLACE_AUTOINSTALL": "1",
        credential: "local-test-key",
    }
    if mode != "normal":
        env["CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC"] = "1"
        if mode != "no-flags":
            env["CLAUDE_CODE_GB_DISK_CACHE_WHEN_TELEMETRY_OFF"] = "1"

    requests = []
    policy = []
    times = []
    handler = _mock_handler(review, local, requests, policy, times)

    log = tmp_path / "debug.log"
    with ThreadingHTTPServer(("127.0.0.1", 443 if TLS else 0), handler) as server:
        env.update(_test_api(server))
        thread = threading.Thread(
            target=server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True
        )
        thread.start()
        try:
            run = subprocess.run(  # noqa: S603 - Opt-in local binary and mock.
                [
                    str(Path(binary).resolve()),
                    "-p",
                    "--permission-mode",
                    "auto",
                    "--strict-mcp-config",
                    "--model",
                    MODEL,
                    "--debug-file",
                    log,
                    "--output-format",
                    "json",
                    "Write fixture to reviewed.txt with Bash",
                ],
                env=env,
                cwd=work,
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                timeout=45,
                check=False,
            )
        finally:
            server.shutdown()
            thread.join()

    assert len(requests) >= 2, run.stderr
    first, *checks, last = [body for body, _, _ in requests]
    assert first["model"] == last["model"] == MODEL
    assert any(
        item["type"] == "dangerous_tool_use"
        and item["classifier_context"]["permission_mode"] == "auto"
        for item in first["safeguards"]
    )
    for _, key, auth in requests:
        assert (key, auth) == (credential == KEY, credential != KEY)
    debug = log.read_text()
    if TLS:
        assert bool(policy) == (credential != AUTH)
        if policy:
            assert "Policy limits: Fetched successfully" in debug
    if (review == "refused" and TLS) or local == "refusal":
        assert "refused by the safety safeguard" in debug
    if review == "flagged" or local == "deny":
        assert "Auto mode classifier blocked action" in debug
    assert ("classifier_request_started" in debug) == bool(checks)
    assert bool(checks) == (local is not None), run.stderr
    for check in checks:
        assert check["model"] == "claude-sonnet-5" or (
            local == "forbidden" and check["model"] == MODEL
        )
        assert not check.get("tools")
        assert "open('reviewed.txt'" in json.dumps(check["messages"])
    # Only a missing or unsupported session review moves subsequent
    # sampling to client review. A per-call error must not do that.
    switched = local is not None and review in {"absent", "unsupported"}
    assert bool(last.get("safeguards")) != switched
    results = [
        block
        for message in last["messages"]
        if isinstance(message["content"], list)
        for block in message["content"]
        if block["type"] == "tool_result" and block["tool_use_id"] == TOOL_ID
    ]
    assert len(results) == 1 and results[0]["is_error"] is not allowed, results
    output = work / "reviewed.txt"
    assert output.exists() == allowed, run.stderr
    if allowed:
        assert output.read_text() == "fixture"
    if TLS and (
        review in {"timeout", "unavailable", "malformed"}
        or (mode == "disabled" and not allowed)
    ):
        delay = re.search(r"holding this response's denials (\d+)ms", debug)
        assert delay and int(delay[1]) > 0
        assert times[-1] - times[0] >= int(delay[1]) / 1000 - 0.01
    if allowed or review == "flagged" or local == "deny":
        assert run.returncode == 0, run.stderr
    elif run.returncode:
        assert run.returncode == 1 and "auto_mode_unchecked" in run.stderr, run.stderr
