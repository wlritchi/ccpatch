"""The ccpatch plugin of mods for the stock executable."""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).parents[2]
PLUGIN = ROOT / "plugin"


def test_hooks_modules_exist() -> None:
    hooks = json.loads((PLUGIN / "hooks/hooks.json").read_text())
    assert hooks["modules"]
    for module in hooks["modules"]:
        assert (PLUGIN / "hooks" / module).is_file()


def test_manifest_names_the_plugin() -> None:
    manifest = json.loads((PLUGIN / ".claude-plugin/plugin.json").read_text())
    # The compact_session tool is `mcp__<plugin>__compact_session`, and the
    # README documents that name.
    assert manifest["name"] == "ccpatch"


def test_stock_wrapper_loads_the_plugin() -> None:
    source = (ROOT / "nix/claude-code-stock.nix").read_text()
    assert "CLAUDE_CODE_PLUGIN_DIRS" in source
    assert "${ccpatch-plugin}" in source


def _stock_wrapper() -> Path:
    wrapper = os.environ.get("CCPATCH_STOCK_CLAUDE")
    if not wrapper:
        pytest.skip("set CCPATCH_STOCK_CLAUDE to the stock `claude` wrapper")
    return Path(wrapper).resolve()


@pytest.mark.parametrize(
    "plugin", [PLUGIN, ROOT / "experiments/voice-chime"], ids=["stock", "voice-chime"]
)
def test_plugin_tests_pass_on_stock(tmp_path: Path, plugin: Path) -> None:
    executable = _stock_wrapper().parents[1] / "libexec/claude-code/claude"
    result = subprocess.run(  # noqa: S603 - Run the stock executable's plugin tests.
        [str(executable), "plugin", "test", str(plugin)],
        env={
            "PATH": os.environ["PATH"],
            "HOME": str(tmp_path),
            "CLAUDE_CONFIG_DIR": str(tmp_path / "config"),
        },
        capture_output=True,
        text=True,
        timeout=300,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert " 0 fail" in result.stdout


def test_stock_wrapper_sets_the_plugin_directory(tmp_path: Path) -> None:
    wrapper = _stock_wrapper()
    # The wrapper's last line runs the executable. Read the environment that
    # the wrapper gives it with a stand-in executable.
    script = wrapper.read_text()
    executable = str(wrapper.parents[1] / "libexec/claude-code/claude")
    assert executable in script
    stand_in = tmp_path / "env.sh"
    stand_in.write_text('#!/bin/sh\nprintf "%s" "$CLAUDE_CODE_PLUGIN_DIRS"\n')
    stand_in.chmod(0o755)
    copy = tmp_path / "claude"
    copy.write_text(script.replace(executable, str(stand_in)))
    copy.chmod(0o755)

    def plugin_dirs(env: dict[str, str]) -> str:
        return subprocess.run(  # noqa: S603 - Run the wrapper copy.
            [str(copy)],
            env={"PATH": os.environ["PATH"], **env},
            capture_output=True,
            text=True,
            check=True,
        ).stdout

    dirs = plugin_dirs({}).split(":")
    assert len(dirs) == 1
    assert (Path(dirs[0]) / "hooks/hooks.json").is_file()
    assert plugin_dirs({"CLAUDE_CODE_PLUGIN_DIRS": "/mine"}) == f"{dirs[0]}:/mine"
    assert (
        plugin_dirs({"CCPATCH_MODS": "0", "CLAUDE_CODE_PLUGIN_DIRS": "/mine"})
        == "/mine"
    )
