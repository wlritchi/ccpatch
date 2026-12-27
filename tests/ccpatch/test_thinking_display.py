"""The stock wrapper's `--thinking-display summarized` for `-p` runs."""

from __future__ import annotations

import os
import shutil
import subprocess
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
            "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1",
            "CLAUDE_CODE_DISABLE_OFFICIAL_MARKETPLACE_AUTOINSTALL": "1",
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
