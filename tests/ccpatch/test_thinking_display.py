"""Print defaults at the actual Messages boundary and in the saved session."""

from __future__ import annotations

import hashlib
import json
import os
import runpy
import subprocess
from collections.abc import Callable
from itertools import count
from pathlib import Path

import pytest
from conftest import stream_reply

ROOT = Path(__file__).parents[2]
SCRIPT = ROOT / "nix/thinking_display.py"


def test_reject_unknown_image_before_writing() -> None:
    module = runpy.run_path(str(SCRIPT))
    for platform in module["SITES"]:
        image = bytearray(1024)
        with pytest.raises(ValueError, match="thinking display code changed"):
            module["patch"](image, platform)
        assert image == bytes(1024)


# Replays on any host, before Darwin ad-hoc signing. Pin the result
# separately so a change in a branch encoding needs explicit review.
@pytest.mark.parametrize(
    ("platform", "expected"),
    [
        (
            "linux-arm64",
            "82ad7ba5b9e9241d41fdc5b2f4dcce239ea473b9b70ce946998a70d524dc4959",
        ),
        (
            "darwin-arm64",
            "c8e6940e8fc91d02ded5d688800a2e22e25e61215fed1ed0e9d9a1109dd74969",
        ),
        (
            "linux-x64",
            "7608888a6ba12986555c068108770e40404e9ef20c87a9ff1db264272094d4a5",
        ),
        (
            "darwin-x64",
            "383c04240e755761995229a07f9510f446abeeed8dcc8bec41f5d4547f36cb4b",
        ),
    ],
)
def test_replay_print_patch(platform: str, expected: str) -> None:
    sources = os.environ.get("CCPATCH_STOCK_BINARIES")
    if not sources:
        pytest.skip("set CCPATCH_STOCK_BINARIES to the extracted platform binaries")
    path = Path(sources) / platform
    image = bytearray(path.read_bytes())
    patch = runpy.run_path(str(SCRIPT))["patch"]
    patch(image, platform)
    assert len(image) == path.stat().st_size
    assert hashlib.sha256(image).hexdigest() == expected
    with pytest.raises(ValueError, match="thinking display code changed"):
        patch(image, platform)


type Block = tuple[dict[str, object], list[dict[str, object]]]


@pytest.fixture
def message_stream(
    request: pytest.FixtureRequest,
) -> Callable[[dict[str, object]], bytes]:
    """Send a real SSE thinking block, with text only for visible displays."""
    agent = getattr(request, "param", False)

    def reply(body: dict[str, object], number: int) -> list[Block]:
        if agent and number == 1:
            args = json.dumps(
                {
                    "description": "Fixture",
                    "prompt": "child-marker",
                    "subagent_type": "general-purpose",
                    "run_in_background": False,
                }
            )
            return [
                (
                    {
                        "type": "tool_use",
                        "id": "toolu_test",
                        "name": "Agent",
                        "input": {},
                    },
                    [{"type": "input_json_delta", "partial_json": args}],
                )
            ]
        thinking = body.get("thinking")
        assert isinstance(thinking, dict)
        display = thinking["display"]
        deltas: list[dict[str, object]] = []
        if display != "omitted":
            deltas.append({"type": "thinking_delta", "thinking": f"fixture {display}"})
        deltas.append({"type": "signature_delta", "signature": "fixture-signature"})
        return [
            ({"type": "thinking", "thinking": "", "signature": ""}, deltas),
            (
                {"type": "text", "text": ""},
                [{"type": "text_delta", "text": "mock reply"}],
            ),
        ]

    numbers = count(1)

    def stream(body: dict[str, object]) -> bytes:
        number = next(numbers)
        return stream_reply(str(body["model"]), reply(body, number), number)

    return stream


def _check(
    tmp_path: Path,
    server: tuple[str, list[dict[str, object]]],
    args: list[str],
    expected: str,
    *,
    user: bool | None = None,
    project: bool | None = None,
    local: bool | None = None,
    env: dict[str, str] | None = None,
    child: str | None = None,
) -> None:
    wrapper = os.environ["CCPATCH_STOCK_CLAUDE"]
    url, bodies = server
    config, work, runtime = (tmp_path / name for name in ("config", "work", "run"))
    for directory in (config, work / ".claude", runtime):
        directory.mkdir(mode=0o700, parents=True)
    for path, setting in [
        (config / "settings.json", user),
        (work / ".claude/settings.json", project),
        (work / ".claude/settings.local.json", local),
    ]:
        if setting is not None:
            path.write_text(json.dumps({"showThinkingSummaries": setting}))
    (work / "override.json").write_text('{"showThinkingSummaries":true}')
    result = subprocess.run(  # noqa: S603 - Real wrapper with an isolated mock.
        [str(Path(wrapper).resolve()), *args, "hello"],
        env={
            "PATH": os.environ["PATH"],
            "HOME": str(tmp_path),
            "TMPDIR": str(tmp_path),
            "XDG_RUNTIME_DIR": str(runtime),
            "CLAUDE_CONFIG_DIR": str(config),
            "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1",
            "CLAUDE_CODE_DISABLE_OFFICIAL_MARKETPLACE_AUTOINSTALL": "1",
            "CLAUDE_CODE_DISABLE_BACKGROUND_TASKS": "1",
            "ANTHROPIC_BASE_URL": url,
            "ANTHROPIC_API_KEY": "sk-ant-test-not-a-real-key",
            **(env or {}),
        },
        cwd=work,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    assert result.returncode == 0, result.stderr + result.stdout
    if "--output-format=stream-json" in args:
        events = [json.loads(line) for line in result.stdout.splitlines()]
        assert any(e.get("result") == "mock reply" for e in events)
    elif "json" in args:
        output = json.loads(result.stdout)
        result_object = output[-1] if isinstance(output, list) else output
        assert result_object["result"] == "mock reply"
    else:
        assert result.stdout.strip() == "mock reply"
    displays = [
        thinking.get("display")
        for body in bodies
        if isinstance(thinking := body.get("thinking"), dict)
    ]
    assert displays == ([expected, child, expected] if child else [expected])
    if child:
        assert "child-marker" in json.dumps(bodies[1]["messages"])

    def check_transcript(pattern: str, display: str) -> None:
        (path,) = config.glob(pattern)
        rows = [json.loads(line) for line in path.read_text().splitlines()]
        saved = [
            (row.get("thinkingDisplay"), block["thinking"], block["signature"])
            for row in rows
            if row.get("type") == "assistant"
            for block in row["message"]["content"]
            if block["type"] == "thinking"
        ]
        text = "" if display == "omitted" else f"fixture {display}"
        assert saved == [(display, text, "fixture-signature")]

    check_transcript("projects/*/*.jsonl", expected)
    if child:
        check_transcript("projects/*/*/subagents/*.jsonl", child)


host = pytest.mark.skipif(
    not os.environ.get("CCPATCH_STOCK_CLAUDE"),
    reason="set CCPATCH_STOCK_CLAUDE to the stock wrapper",
)
STREAM = ["--output-format=stream-json", "--verbose"]
QUIET = ["--output-format", "json"]


@pytest.mark.parametrize("setting", [None, False, True])
@pytest.mark.parametrize(
    ("args", "default"),
    [
        (["-p"], "omitted"),
        (["--print", *QUIET], "omitted"),
        (["-p", *QUIET, "--verbose"], "updates"),
        (["-p", *STREAM], "updates"),
    ],
)
@host
def test_print_defaults(
    tmp_path: Path,
    recording_server: tuple[str, list[dict[str, object]]],
    setting: bool | None,
    args: list[str],
    default: str,
) -> None:
    _check(
        tmp_path,
        recording_server,
        args,
        "summarized" if setting else default,
        user=setting,
    )


@pytest.mark.parametrize(
    ("args", "expected", "settings"),
    [
        ([], "summarized", {"user": True}),  # redirected stdout
        (["-p", "--bare"], "summarized", {"user": True}),
        (["-p", "--restricted"], "omitted", {"user": True}),
        (["-p", "--verbose"], "omitted", {"user": False}),
        (
            ["-p", "--thinking-display", "summarized"],
            "summarized",
            {"env": {"CCPATCH_THINKING_SUMMARIES": "0"}},
        ),
        (["-p", *STREAM], "updates", {"env": {"CCPATCH_THINKING_SUMMARIES": "1"}}),
        (["-cp"], "summarized", {"project": True}),
        (["-p"], "omitted", {"user": True, "project": False}),
        (["-p"], "summarized", {"project": False, "local": True}),
        (["-p", "--setting-sources=user"], "omitted", {"user": False, "local": True}),
        (["-p", "--settings", "override.json"], "summarized", {"local": False}),
        (
            ["-p", '--settings={"showThinkingSummaries":false}'],
            "omitted",
            {"local": True},
        ),
        (["-p", "--thinking-display", "omitted"], "omitted", {"user": True}),
        (
            ["--thinking-display=summarized", "-p", *STREAM],
            "summarized",
            {"user": False},
        ),
        (["-p", "--thinking-display=highlights"], "highlights", {"user": True}),
        (["-p", "--"], "summarized", {"user": True, "env": {"CCPATCH_MODS": "0"}}),
        (["-p"], "omitted", {"user": True, "env": {"CCPATCH_THINKING_SUMMARIES": "0"}}),
        (
            ["-p", *STREAM],
            "summarized",
            {"user": True, "env": {"CCPATCH_THINKING_SUMMARIES": "0"}},
        ),
    ],
)
@host
def test_precedence(
    tmp_path: Path,
    recording_server: tuple[str, list[dict[str, object]]],
    args: list[str],
    expected: str,
    settings: dict,
) -> None:
    _check(tmp_path, recording_server, args, expected, **settings)


@pytest.mark.parametrize("message_stream", [True], indirect=True)
@pytest.mark.parametrize(
    ("setting", "args", "parent", "child"),
    [
        (True, [], "summarized", "summarized"),
        (True, STREAM, "summarized", "summarized"),
        (False, STREAM, "updates", "omitted"),
        (True, ["--thinking-display=omitted"], "omitted", "omitted"),
    ],
)
@host
def test_sync_subagent(
    tmp_path: Path,
    recording_server: tuple[str, list[dict[str, object]]],
    setting: bool,
    args: list[str],
    parent: str,
    child: str,
) -> None:
    _check(tmp_path, recording_server, ["-p", *args], parent, user=setting, child=child)
