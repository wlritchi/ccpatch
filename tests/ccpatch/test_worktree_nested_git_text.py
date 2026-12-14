"""Refuse nested shell text only where it names git, not where "git" is a substring."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from ccpatch.patches import (
    WORKTREE_NESTED_GIT_TEXT,
    PatchError,
    default_patch_sets,
)

_REFUSED = [
    "git status",
    "Git status",
    "true; git status",
    "cd /x && git -C /main log",
    "/usr/bin/git status",
    "git-upload-pack /main",
    "GIT_DIR=/main/.git make",
    "cat /main/.git/config",
    "git.exe status",
    "git.real status",
    "git.sh status",
    "GIT.CMD status",
    "echo $(git rev-parse HEAD)",
    "echo `git log`",
    "echo git.",
    "git@git.example.com:owner/repo.git",
    "curl https://git.example.com/x/$(git log)",
    "curl 'https://git.example.com/x?a=1&b=2'; git status",
    "curl https://git.example.com/r.git;git status",
    "curl 'https://git.example.com/api/v1/repos/owner/repo/git/refs'",
    'curl "https://git.example.com/owner/repo.git"',
    "{x://a,git} status",
    "fgj api repos/owner/repo/git/refs",
    "ssh git.example.com true",
    "dig +short GIT.Example.COM",
    "x=git.a.b; ${x%.a.b} status",
    "echo https://git; echo x://git.a",
]

_ALLOWED = [
    "curl -sI https://git.example.com/",
    "curl 'https://git.example.com/api/v1/repos/owner/repo/pulls?state=open'",
    "curl -s HTTPS://GIT.Example.COM/api",
    "url=https://git.my-forge.example/o/r",
    "open https://github.com/owner/repo",
    "echo digital legit gitea gitlab github",
]


def _fixture(suffix: str = "") -> str:
    return (
        f"var Wy{suffix}=\"inside a construct too complex to verify\";"
        f"function AP{suffix}(e,n,r,s){{if(r.depth>=2)return\"third shell\";"
        f"if(/git/i.test(n))return`hands ${{e}} text naming git ${{Wy{suffix}}}, "
        "which cannot be shown to stay inside the worktree`;return null}"
    )


def _node(tmp_path: Path, source: str) -> None:
    node = shutil.which("node")
    if node is None:
        pytest.skip("node is unavailable")
    script = tmp_path / "worktree-nested-git-text.mjs"
    script.write_text('import assert from "node:assert/strict";\n' + source)
    result = subprocess.run(  # noqa: S603 - Run local regression code.
        [node, str(script)], capture_output=True, text=True, timeout=30
    )
    assert result.returncode == 0, result.stdout + result.stderr


def _check_cases(tmp_path: Path, refuses: str) -> None:
    _node(
        tmp_path,
        f"""
const refuses={refuses};
for(const text of {json.dumps(_REFUSED)})assert.equal(refuses(text),true,text);
for(const text of {json.dumps(_ALLOWED)})assert.equal(refuses(text),false,text);
""",
    )


@pytest.mark.parametrize("suffix", ["", "$", "Renamed"])
def test_nested_git_text_structural_variants(suffix: str, tmp_path: Path) -> None:
    patched = WORKTREE_NESTED_GIT_TEXT.apply(_fixture(suffix))
    assert "/git/i" not in patched
    _check_cases(
        tmp_path,
        f'(text)=>{{{patched}const r=AP{suffix}("bash",text,{{depth:0}});'
        'if(r===null)return false;'
        'assert.match(r,/^hands bash text naming git inside a construct/);return true}',
    )


def test_nested_git_text_version_and_anchor_checks() -> None:
    assert WORKTREE_NESTED_GIT_TEXT not in default_patch_sets((2, 1, 300))
    assert WORKTREE_NESTED_GIT_TEXT not in default_patch_sets(None)
    for version in [(2, 1, 301), (2, 1, 336)]:
        assert WORKTREE_NESTED_GIT_TEXT in default_patch_sets(version)
    for version in [(2, 1, 337), (2, 1, 999)]:
        assert WORKTREE_NESTED_GIT_TEXT not in default_patch_sets(version)
    for source in [
        "unknown upstream",
        _fixture() + _fixture("$"),
        _fixture().replace("text naming git", "text naming hg"),
        _fixture().replace("/git/i", "/git/"),
    ]:
        with pytest.raises(PatchError):
            WORKTREE_NESTED_GIT_TEXT.apply(source)
    with pytest.raises(PatchError):
        WORKTREE_NESTED_GIT_TEXT.apply(WORKTREE_NESTED_GIT_TEXT.apply(_fixture()))


def test_native_nested_git_text(tmp_path: Path) -> None:
    path = os.environ.get("CCPATCH_301_SOURCE")
    if not path:
        pytest.skip("set CCPATCH_301_SOURCE to pristine 2.1.301 source")
    source = Path(path).read_text()
    assert 'VERSION:"2.1.301"' in source
    patched = WORKTREE_NESTED_GIT_TEXT.apply(source)
    (check,) = re.findall(
        r"if\((/\(\?<!.+?/i\.test\(([\w$]+)\))\)return`hands ", patched
    )
    condition, text = check
    _check_cases(tmp_path, f"({text})=>{condition}")
