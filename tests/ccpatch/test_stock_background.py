"""Opt-in host smoke test for the stock wrapper, daemon and worker mods."""

import json
import os
import re
import subprocess
import time
from pathlib import Path

import pytest

# A second local plugin stands in for a message source. Only the resumed
# worker sees the file. Submitting a prompt exercises the mod in the worker,
# even when no terminal is attached.
RELAY = """
export const register = (on) => {
  on("session.start", async ($, e, next) => {
    const started = await next(e);
    const path = e.cwd + "/inbox";
    if (await $.fs.exists(path)) {
      const text = await $.fs.read(path);
      void $.clock.sleep(0).then(() => $.prompt.submit({ text, wait: false }));
    }
    return started;
  });
};
"""


def test_background_mods_and_resume(
    tmp_path: Path, recording_server: tuple[str, list[dict[str, object]]]
) -> None:
    wrapper = os.environ.get("CCPATCH_STOCK_CLAUDE")
    if not wrapper:
        pytest.skip("set CCPATCH_STOCK_CLAUDE to the stock wrapper")
    wrapper = str(Path(wrapper).resolve())
    url, bodies = recording_server
    config = tmp_path / "config"
    work = tmp_path / "work"
    plugin = tmp_path / "fixture"
    runtime = tmp_path / "run"
    for directory in (
        config,
        work,
        runtime,
        plugin / ".claude-plugin",
        plugin / "hooks",
    ):
        directory.mkdir(mode=0o700, parents=True)
    (plugin / ".claude-plugin/plugin.json").write_text(
        '{"name":"fixture","version":"1.0.0"}'
    )
    (plugin / "hooks/hooks.json").write_text('{"modules":["./register.ts"]}')
    (plugin / "hooks/register.ts").write_text(RELAY)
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
    (config / "settings.json").write_text('{"skipAutoPermissionPrompt":true}')
    env = {
        "PATH": os.environ["PATH"],
        "HOME": str(tmp_path),
        "TMPDIR": str(tmp_path),
        "XDG_RUNTIME_DIR": str(runtime),
        "CLAUDE_CONFIG_DIR": str(config),
        "CLAUDE_CODE_PLUGIN_DIRS": str(plugin),
        "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1",
        "CLAUDE_CODE_DISABLE_OFFICIAL_MARKETPLACE_AUTOINSTALL": "1",
        "ANTHROPIC_API_KEY": "local-test-key",
        "ANTHROPIC_BASE_URL": url,
        "TERM": "xterm-256color",
    }

    def claude(*args: str) -> str:
        result = subprocess.run(  # noqa: S603 - Opt-in wrapper, isolated daemon and mock.
            [wrapper, *args],
            env=env,
            cwd=work,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=45,
            check=False,
        )
        output = result.stdout + result.stderr
        assert result.returncode == 0, output
        return output

    def replied(sid: str, marker: str) -> bool:
        transcript = next(config.glob(f"projects/*/{sid}.jsonl"), None)
        if not transcript:
            return False
        # Only count complete conversation records. The worker also saves
        # request bodies containing earlier replies to this file.
        pending = False
        for line in transcript.read_text().splitlines(keepends=True):
            if not line.endswith("\n"):
                break
            row = json.loads(line)
            if row["type"] == "user" and marker in row["message"]["content"]:
                assert row["permissionMode"] == "auto"
                pending = True
            if pending and row["type"] == "assistant" and "mock reply" in line:
                return True
        return False

    def check_turn(sid: str, marker: str) -> None:
        deadline = time.monotonic() + 30
        while not replied(sid, marker):
            assert time.monotonic() < deadline, f"no completed turn for {marker}"
            time.sleep(0.1)

        for body in bodies:
            tools = body.get("tools")
            if (
                not isinstance(tools, list)
                or not tools
                or marker not in json.dumps(body.get("messages"))
            ):
                continue
            assert "mcp__ccpatch__compact_session" in [tool["name"] for tool in tools]
            safeguards = body.get("safeguards")
            assert isinstance(safeguards, list)
            assert any(
                item.get("classifier_context", {}).get("permission_mode") == "auto"
                for item in safeguards
            )
            return
        pytest.fail(f"no recorded Messages request for {marker}")

    try:
        output = claude(
            "--permission-mode",
            "auto",
            "--name=smoke",
            "--settings",
            '{"env":{"TEST_LAUNCH":"1"}}',
            "--bg",
            "--",
            "launch-marker",
        )
        match = re.search(r"backgrounded · ([\w-]+)", output)
        assert match, output
        job = match[1]
        state_file = config / "jobs" / job / "state.json"
        state = json.loads(state_file.read_text())
        assert Path(state["cwd"]).samefile(work)
        sid = state["sessionId"]
        check_turn(sid, "launch-marker")
        claude("stop", job)
        # Stop can return before the worker exits. Resuming a running job
        # forks the session and would hide a failure to restore its options.
        deadline = time.monotonic() + 15
        while json.loads(state_file.read_text())["state"] != "stopped" or any(
            (config / "sessions").glob("*.json")
        ):
            assert time.monotonic() < deadline, "background worker did not stop"
            time.sleep(0.1)
        (work / "inbox").write_text("resume-marker")
        assert f"backgrounded · {job}" in claude("--bg", "--resume", sid)
        check_turn(sid, "resume-marker")
        assert "resume-marker" in claude("logs", job)
    finally:
        if (config / "daemon.lock").exists():
            claude("daemon", "stop", "--any")
