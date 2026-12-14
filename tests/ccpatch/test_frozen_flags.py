"""The frozen flag cache: the wrapper's launcher step and `ccpatch-flags`.

A fake `claude` stands in for the client. It follows the observed behaviour of
stock 2.1.346: with DISABLE_TELEMETRY and the disk-cache variable it reads the
flag cache and writes nothing; otherwise it fetches the served flags and saves
them unless they equal the cache.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import time
from collections.abc import Mapping
from pathlib import Path

import pytest

ROOT = Path(__file__).parents[2]
LAUNCHER = ROOT / "nix/frozen-flags.sh"
COMMAND = ROOT / "nix/ccpatch-flags.sh"
MARKER = "CLAUDE_CODE_GB_DISK_CACHE_WHEN_TELEMETRY_OFF"
SERVED = {"tengu_kairos_push_notifications": True, "tengu_harbor": True}
SNAPSHOT = {
    "cachedGrowthBookFeatures": SERVED,
    "cachedGrowthBookFeaturesAt": int(time.time() * 1000),
    "cachedFeatureFlags": SERVED,
}

FAKE_CLAUDE = """\
import json, os, sys, time

# FAKE_MODE: "ok" (reads the cache in frozen mode), "ignores-disk" (frozen
# mode gives compiled defaults), or "always-fetch" (the variables do nothing).
mode = os.environ.get("FAKE_MODE", "ok")
served = json.loads(os.environ["FAKE_SERVED"])
config = os.path.join(os.environ.get("CLAUDE_CONFIG_DIR") or os.environ["HOME"], ".claude.json")
with open(os.environ["FAKE_LOG"], "a") as log:
    log.write(json.dumps({"argv": sys.argv[1:], "dt": os.environ.get("DISABLE_TELEMETRY"),
                          "gb": os.environ.get("MARKER")}) + "\\n")
try:
    with open(config) as f:
        data = json.load(f)
except FileNotFoundError:
    data = {}
frozen = bool(os.environ.get("DISABLE_TELEMETRY")) and bool(os.environ.get("MARKER"))
if mode == "always-fetch":
    frozen = False
if frozen:
    flags = {} if mode == "ignores-disk" else data.get("cachedGrowthBookFeatures", {})
elif os.environ.get("DISABLE_TELEMETRY"):
    flags = {}
else:
    flags = served or {}
    # FAKE_SERVED=null: the fetch fails.
    if served is not None and data.get("cachedFeatureFlags") != served:
        now = int(time.time() * 1000)
        data.update(cachedFeatureFlags=served, cachedFeatureFlagsAt=now,
                     cachedGrowthBookFeatures=served, cachedGrowthBookFeaturesAt=now)
        with open(config, "w") as f:
            json.dump(data, f)
if "--output-format" in sys.argv:
    tools = ["Bash"] + (["PushNotification"] if flags.get("tengu_kairos_push_notifications") else [])
    print(json.dumps({"type": "system", "subtype": "init", "tools": tools}), flush=True)
sys.exit(1 if sys.argv[-1:] == [""] else 0)
""".replace("MARKER", MARKER)


def _tool_path(name: str) -> str:
    path = shutil.which(name)
    if path is None:
        pytest.skip(f"{name} is not installed")
    return path


def _substitute(text: str, values: dict[str, str]) -> str:
    def replace(match: re.Match[str]) -> str:
        name = match.group(1)
        return values.get(name) or _tool_path(name)

    return re.sub(r"@([a-z0-9]+)@", replace, text)


class Env:
    def __init__(self, tmp_path: Path) -> None:
        self.tmp = tmp_path
        self.home = tmp_path / "home"
        self.home.mkdir()
        self.config_dir = tmp_path / "config"
        self.config_dir.mkdir()
        self.config = self.config_dir / ".claude.json"
        self.state = tmp_path / "state"
        self.log = tmp_path / "fake.log"
        self.overrides = tmp_path / "overrides.json"
        self.binary = tmp_path / "libexec/claude-code/claude"
        self.binary.parent.mkdir(parents=True)
        self.binary.write_text(f"#!{sys.executable}\n{FAKE_CLAUDE}")
        self.binary.chmod(0o755)
        self.launcher = tmp_path / "frozen-flags.sh"
        self.launcher.write_text(_substitute(LAUNCHER.read_text(), {}))
        self.command = tmp_path / "bin/ccpatch-flags"
        self.command.parent.mkdir()
        self.command.write_text(
            _substitute(
                COMMAND.read_text(),
                {"bash": _tool_path("bash"), "launcher": str(self.launcher)},
            )
        )
        self.command.chmod(0o755)
        self.vars: dict[str, str] = {
            "PATH": os.environ["PATH"],
            "HOME": str(self.home),
            "CLAUDE_CONFIG_DIR": str(self.config_dir),
            "XDG_STATE_HOME": str(self.state),
            "FAKE_LOG": str(self.log),
            "FAKE_SERVED": json.dumps(SERVED),
            "CCPATCH_FROZEN_FLAGS_FILE": str(self.overrides),
        }

    def write_config(self, data: Mapping[str, object]) -> None:
        self.config.write_text(json.dumps(data))

    def read_config(self) -> dict[str, object]:
        return json.loads(self.config.read_text())

    def cache(self) -> dict[str, object]:
        value = self.read_config().get("cachedGrowthBookFeatures")
        assert isinstance(value, dict)
        return value

    def calls(self) -> list[dict[str, object]]:
        if not self.log.exists():
            return []
        return [json.loads(line) for line in self.log.read_text().splitlines()]

    def configure(self, **extra: str) -> tuple[dict[str, str], str]:
        """Run the launcher step as the wrapper does; return its exports."""
        result = subprocess.run(  # noqa: S603 - Run the launcher under test.
            [
                _tool_path("bash"),
                "-c",
                'set -euo pipefail; source "$0"; '
                'ccpatch_frozen_flags_configure "$1" || true; env -0',
                str(self.launcher),
                str(self.binary),
            ],
            env={**self.vars, **extra},
            capture_output=True,
            check=True,
        )
        exported = dict(
            item.split("=", 1)
            for item in result.stdout.decode().split("\0")
            if "=" in item
        )
        return exported, result.stderr.decode()

    def flags(self, *args: str, **extra: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(  # noqa: S603 - Run the command under test.
            [str(self.command), *args],
            env={**self.vars, **extra},
            capture_output=True,
            text=True,
            check=False,
        )


@pytest.fixture
def env(tmp_path: Path) -> Env:
    _tool_path("jq")
    _tool_path("awk")
    _tool_path("timeout")
    return Env(tmp_path)


def _frozen(exported: dict[str, str]) -> bool:
    return exported.get("DISABLE_TELEMETRY") == "1" and exported.get(MARKER) == "1"


def test_off_without_overrides_file(env: Env) -> None:
    del env.vars["CCPATCH_FROZEN_FLAGS_FILE"]
    env.write_config({"cachedGrowthBookFeatures": SERVED})

    exported, stderr = env.configure()

    assert not _frozen(exported)
    assert stderr == ""
    assert env.calls() == []


def test_merges_overrides_and_freezes(env: Env) -> None:
    env.write_config(SNAPSHOT)
    env.overrides.write_text('{"tengu_bg_low_mem_mb": 0, "tengu_harbor": false}')
    env.config.chmod(0o640)

    exported, stderr = env.configure()

    assert _frozen(exported)
    expected = {**SERVED, "tengu_bg_low_mem_mb": 0, "tengu_harbor": False}
    assert env.cache() == expected
    assert env.read_config()["cachedFeatureFlags"] == expected
    assert env.config.stat().st_mode & 0o777 == 0o640
    assert list(env.config_dir.glob("*ccpatch*")) == []
    assert "checking that this Claude Code release" in stderr
    # The probe ran twice in throwaway config dirs, in frozen mode.
    probes = env.calls()
    assert len(probes) == 2
    assert all(call["dt"] == "1" and call["gb"] == "1" for call in probes)
    assert list((env.state / "ccpatch/frozen-flags").glob("probe.*")) == []


def test_probe_result_is_kept_per_binary(env: Env) -> None:
    env.write_config(SNAPSHOT)
    env.overrides.write_text('{"tengu_harbor": false}')
    env.configure()
    env.log.unlink()

    exported, stderr = env.configure()

    assert _frozen(exported)
    assert stderr == ""
    assert env.calls() == []


@pytest.mark.parametrize("mode", ["ignores-disk", "always-fetch"])
def test_release_that_does_not_read_the_cache(env: Env, mode: str) -> None:
    env.write_config(SNAPSHOT)
    env.overrides.write_text('{"tengu_harbor": false}')

    exported, stderr = env.configure(FAKE_MODE=mode)

    assert not _frozen(exported)
    assert "flags are fetched as usual" in stderr
    assert env.cache() == SERVED

    # `check` runs the probe again; with a working release it passes.
    assert env.flags("check", FAKE_MODE=mode).returncode == 1
    result = env.flags("check")
    assert result.returncode == 0, result.stderr
    exported, _ = env.configure()
    assert _frozen(exported)


def test_warns_when_a_process_overwrote_the_overrides(env: Env) -> None:
    env.write_config(SNAPSHOT)
    env.overrides.write_text('{"tengu_harbor": false}')
    env.configure()

    # A client without the variables fetches and saves the served flags.
    subprocess.run(  # noqa: S603 - Run the fake client.
        [str(env.binary), "-p", "hi"], env=env.vars, check=True, capture_output=True
    )
    assert env.cache()["tengu_harbor"] is True

    exported, stderr = env.configure()

    assert _frozen(exported)
    assert "overwrote the overrides" in stderr
    assert env.cache()["tengu_harbor"] is False


def test_first_use_fetches_a_snapshot(env: Env) -> None:
    env.write_config({"hasCompletedOnboarding": True})
    env.overrides.write_text('{"tengu_harbor": false}')

    exported, stderr = env.configure()

    assert _frozen(exported)
    assert "no flag snapshot" in stderr
    assert "overwrote" not in stderr
    assert env.cache() == {**SERVED, "tengu_harbor": False}
    assert env.read_config()["hasCompletedOnboarding"] is True
    fetch = env.calls()[-1]
    assert fetch["argv"] == ["-p", ""]
    assert fetch["dt"] is None
    assert fetch["gb"] is None


@pytest.mark.parametrize(
    "variable", ["DO_NOT_TRACK", "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC"]
)
def test_first_use_keeps_the_users_opt_out(env: Env, variable: str) -> None:
    env.write_config({"hasCompletedOnboarding": True})
    env.overrides.write_text('{"tengu_harbor": false}')

    exported, stderr = env.configure(**{variable: "1"})

    assert not _frozen(exported)
    assert f"{variable} is set" in stderr
    assert "ccpatch-flags refresh" in stderr
    # Only the release check ran; it runs frozen against a closed port.
    assert all(call["argv"] != ["-p", ""] for call in env.calls())
    assert env.read_config() == {"hasCompletedOnboarding": True}


def test_warns_about_an_old_snapshot(env: Env) -> None:
    old = int((time.time() - 20 * 86400) * 1000)
    env.write_config(
        {
            "cachedGrowthBookFeatures": SERVED,
            "cachedFeatureFlags": SERVED,
            "cachedGrowthBookFeaturesAt": old,
        }
    )
    env.overrides.write_text("{}")

    _, stderr = env.configure()
    assert "20 days old" in stderr

    _, stderr = env.configure(CCPATCH_FROZEN_FLAGS_MAX_AGE_DAYS="30")
    assert "days old" not in stderr


def test_invalid_overrides_file(env: Env) -> None:
    env.write_config({"cachedGrowthBookFeatures": SERVED})
    env.overrides.write_text("[1]")

    exported, stderr = env.configure()

    assert not _frozen(exported)
    assert "not a JSON object" in stderr


def test_refresh_fetches_and_merges(env: Env) -> None:
    old = {"tengu_harbor": False, "stale_flag": 1}
    env.write_config(
        {
            "keep": "me",
            "cachedGrowthBookFeatures": old,
            "cachedFeatureFlags": old,
            "cachedGrowthBookFeaturesAt": 1,
            "cachedFeatureFlagsAt": 1,
        }
    )
    env.overrides.write_text('{"tengu_bg_low_mem_mb": 0}')
    env.config.chmod(0o600)

    result = env.flags("refresh")

    assert result.returncode == 0, result.stderr
    config = env.read_config()
    assert config["keep"] == "me"
    assert env.cache() == {**SERVED, "tengu_bg_low_mem_mb": 0}
    assert config["cachedGrowthBookFeaturesAt"] != 1
    assert list(env.config_dir.glob("*ccpatch*")) == []
    assert env.config.stat().st_mode & 0o777 == 0o600


def test_refresh_restores_the_file_when_the_fetch_fails(env: Env) -> None:
    data = {
        "keep": "me",
        "cachedGrowthBookFeatures": SERVED,
        "cachedGrowthBookFeaturesAt": 1,
    }
    env.write_config(data)

    result = env.flags("refresh", FAKE_SERVED="null")

    assert result.returncode == 1
    assert "restored" in result.stderr
    assert env.read_config() == data


def test_status_lists_overrides(env: Env) -> None:
    env.write_config(
        {
            "cachedGrowthBookFeatures": {**SERVED, "tengu_harbor": False},
            "cachedGrowthBookFeaturesAt": 1,
        }
    )
    env.overrides.write_text('{"tengu_harbor": false, "tengu_bg_low_mem_mb": 0}')

    result = env.flags("status")

    assert result.returncode == 0, result.stderr
    assert "Release:     ok" in result.stdout
    assert "tengu_harbor: override false, cached false" in result.stdout
    assert "tengu_bg_low_mem_mb: override 0, cached null" in result.stdout


def test_wrapper_runs_the_step_for_every_build() -> None:
    wrapper = (ROOT / "nix/claude-wrapper.nix").read_text()

    assert "source ${frozen-flags.launcher}" in wrapper
    assert 'ccpatch_frozen_flags_configure "${executable}" || true' in wrapper
    for package in ("claude-code.nix", "claude-code-stock.nix"):
        text = (ROOT / "nix" / package).read_text()
        assert '${frozen-flags.command} "$out/bin/ccpatch-flags"' in text
