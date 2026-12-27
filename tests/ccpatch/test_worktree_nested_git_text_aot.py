"""Check the AOT worktree mod against the 2.1.337 cases, without running fixture text."""

import json
import os
import re
import shlex
import shutil
import subprocess
import time
from pathlib import Path

import conftest
import pytest
from test_worktree_nested_git_text import _ALLOWED, _REFUSED

ROOT = Path(__file__).parents[2]


def test_shell_arguments() -> None:
    """Feed real Bash syntax to shfmt. Never hand these inputs to a shell."""
    node = shutil.which("node")
    shfmt = shutil.which("shfmt")
    if not node or not shfmt:
        pytest.skip("requires Node with TypeScript support and shfmt")
    cases = {
        **{f"bash -c {shlex.quote(text)}": False for text in _ALLOWED},
        **{f"bash -c {shlex.quote(text)}": True for text in _REFUSED},
        "git status": False,
        "git commit -m 'sh -c git'": False,
        "echo 'bash -c git'": False,
        "git status && sh -c 'echo digital'": False,
        "printf '%s' https://git.example.com/ | bash": False,
        "sh <<'EOF'\necho github\nEOF": False,
        "env /bin/bash -lc 'git -C /main status'": True,
        "true; sh -c 'g'i't status'": True,
        "echo bash | git status": False,
        "echo git | cat && echo sh": False,
        "sh -c 'echo digital' && git status": False,
        "ba''sh -c 'git status'": True,
        "echo hi\nsh -c 'git status'": True,
        "echo $(sh -c 'git status')": True,
        "sh -c 'echo $1' _ git.sh": True,
        "x='git status'; bash -c \"$x\"": True,
        "cmd.exe /C git status": True,
        "pwsh --command=git": True,
        "printf '%s' 'git status' | bash -s": True,
        "sh <<'EOF'\ngit status\nEOF": True,
        "sh <<< 'git status'": True,
    }
    script = """
import { mayPassGit, refusesNestedGit } from "./plugin/hooks/worktree-nested-git.ts";
import { execFileSync } from "node:child_process";
import { readFileSync } from "node:fs";
import assert from "node:assert/strict";
for (const [source, expected] of Object.entries(JSON.parse(readFileSync(0, "utf8")))) {
    const tree = JSON.parse(execFileSync(process.argv[1], ["-ln=bash", "--to-json"], {input: source}));
    assert.equal(mayPassGit(source) && refusesNestedGit(tree, source), expected, source);
}
"""
    subprocess.run(  # noqa: S603 - local parser and test code only
        [
            node,
            "--experimental-strip-types",
            "--input-type=module",
            "-e",
            script,
            shfmt,
        ],
        cwd=ROOT,
        input=json.dumps(cases),
        text=True,
        timeout=30,
        check=True,
    )


def _bash_turn(start: bytes, commands: list[str]) -> bytes:
    """Give auto mode a verdict per inert/read-only call. Flag the last control."""
    sse = conftest._sse
    events = [start.split(b"event: content_block_start")[0]]
    verdicts = {}
    for index, command in enumerate(commands):
        tool_id = f"toolu_{index}"
        verdicts[tool_id] = {
            "type": "evaluated",
            "outcome": "flagged" if index == len(commands) - 1 else "not_flagged",
            "explanation": "fixture verdict",
        }
        for event, data in (
            (
                "content_block_start",
                {
                    "content_block": {
                        "type": "tool_use",
                        "name": "Bash",
                        "id": tool_id,
                        "input": {},
                    }
                },
            ),
            (
                "content_block_delta",
                {
                    "delta": {
                        "type": "input_json_delta",
                        "partial_json": json.dumps({"command": command}),
                    }
                },
            ),
            ("content_block_stop", {}),
        ):
            events.append(sse(event, {"type": event, "index": index, **data}))
    events.append(
        sse(
            "message_delta",
            {
                "type": "message_delta",
                "delta": {
                    "stop_reason": "tool_use",
                    "safeguard_results": [
                        {
                            "type": "dangerous_tool_use",
                            "status": {"type": "available", "tool_uses": verdicts},
                        }
                    ],
                },
                "usage": {"output_tokens": 10},
            },
        )
    )
    events.append(sse("message_stop", {"type": "message_stop"}))
    return b"".join(events)


@pytest.mark.parametrize("mode", ["upstream", "mod", "in-place"])
def test_background_worktree(
    mode: str,
    tmp_path: Path,
    recording_server: tuple[str, list[dict[str, object]]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    wrapper = os.environ.get("CCPATCH_STOCK_CLAUDE")
    if not wrapper:
        pytest.skip("set CCPATCH_STOCK_CLAUDE to the stock wrapper")
    cli = Path(wrapper).resolve()
    if mode == "upstream":
        cli = cli.parents[1] / "libexec/claude-code/claude"
    url, bodies = recording_server
    config, repo, runtime = (tmp_path / name for name in ("config", "repo", "run"))
    for folder in (config, repo, runtime):
        folder.mkdir(mode=0o700)
    env = {
        "HOME": str(tmp_path),
        "TMPDIR": str(tmp_path),
        "XDG_RUNTIME_DIR": str(runtime),
        "CLAUDE_CONFIG_DIR": str(config),
        "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1",
        "CLAUDE_CODE_DISABLE_OFFICIAL_MARKETPLACE_AUTOINSTALL": "1",
        "ANTHROPIC_API_KEY": "local-test-key",
        "ANTHROPIC_BASE_URL": url,
        "TERM": "xterm-256color",
        "PATH": os.environ["PATH"],
        "GIT_CONFIG_NOSYSTEM": "1",
    }

    def run(*args: str) -> str:
        result = subprocess.run(  # noqa: S603 - isolated local repo and daemon
            args,
            env=env,
            cwd=repo,
            capture_output=True,
            stdin=subprocess.DEVNULL,
            text=True,
            timeout=45,
        )
        assert result.returncode == 0, result.stdout + result.stderr
        return result.stdout + result.stderr

    run("git", "init", "-b", "main")
    run(
        "git",
        "-c",
        "user.name=Test",
        "-c",
        "user.email=test@example.com",
        "commit",
        "--allow-empty",
        "-m",
        "fixture",
    )
    (config / ".claude.json").write_text(
        json.dumps(
            {
                "hasCompletedOnboarding": True,
                "theme": "dark",
                "customApiKeyResponses": {"approved": ["local-test-key"]},
                "projects": {str(repo): {"hasTrustDialogAccepted": True}},
            }
        )
    )
    # 2.1.337 checked every argument after -c. Pass even the network and
    # substitution fixtures as literal $1 to printf, never as instructions.
    outside = f"git -C {shlex.quote(str(repo))} status --short"
    commands = [
        *(
            f"""bash -c 'printf "%s" "$1"' _ {shlex.quote(text)}"""
            for text in _ALLOWED + _REFUSED
        ),
        "bash -c 'echo digital https://git.example.com/'",
        "bash -c 'git status'",
        f"sh -c {shlex.quote(outside)}",
        outside,
        "git status",
        "pwd",
        """bash -c 'printf "%s" "$1"' _ https://git.example.com/flagged""",
    ]
    normal = conftest._stream
    sent = False

    def stream(model: str) -> bytes:
        nonlocal sent
        if not sent and bodies[-1].get("tools"):
            sent = True
            return _bash_turn(normal(model), commands)
        return normal(model)

    monkeypatch.setattr(conftest, "_stream", stream)
    try:
        output = run(
            str(cli),
            "--permission-mode",
            "auto",
            *([] if mode == "in-place" else ["--worktree", "fixture"]),
            "--bg",
            "--",
            "probe",
        )
        assert re.search(r"backgrounded · [\w-]+", output), output
        deadline = time.monotonic() + 45
        results = {}
        while len(results) < len(commands):
            for body in bodies:
                messages = body.get("messages")
                if not isinstance(messages, list):
                    continue
                for message in messages:
                    for block in message["content"]:
                        if (
                            isinstance(block, dict)
                            and block.get("type") == "tool_result"
                        ):
                            results[block["tool_use_id"]] = block
            assert time.monotonic() < deadline, results.keys()
            time.sleep(0.1)
        rows = [results[f"toolu_{i}"] for i in range(len(commands))]
        for i, text in enumerate(_ALLOWED + _REFUSED):
            if mode == "mod" and text in _REFUSED:
                assert (
                    rows[i]["is_error"] and "ccpatch refused" in rows[i]["content"]
                ), text
            else:
                assert not rows[i]["is_error"] and rows[i]["content"] == text, rows[i]
        echo, local, nested, direct, status, pwd, flagged = rows[-7:]
        assert echo["content"] == "digital https://git.example.com/"
        for row in (local, nested):
            if mode == "mod":
                assert row["is_error"] and "ccpatch refused" in row["content"], row
            else:
                assert not row["is_error"], row
        assert not status["is_error"], status
        if mode == "in-place":
            assert not direct["is_error"], direct
            assert Path(pwd["content"]).samefile(repo)
        else:
            assert direct["is_error"] and "runs git outside" in direct["content"], (
                direct
            )
            assert "worktree-fixture" in status["content"]
            assert Path(pwd["content"]).samefile(repo / ".claude/worktrees/fixture")
        assert flagged["is_error"] and "fixture verdict" in flagged["content"], flagged
    finally:
        if (config / "daemon.lock").exists():
            run(str(cli), "daemon", "stop", "--any")
