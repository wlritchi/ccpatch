"""Check the thinking patch anchors on the Claude Code 2.1.337 shapes."""

from __future__ import annotations

import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from ccpatch.patches import (
    STREAMING_THINKING,
    THINKING_SUMMARIES_NONINTERACTIVE_198,
    PatchSet,
    thinking_expanded,
)

_UNGROUP = thinking_expanded((2, 1, 337)).patches[-1]
_PRESERVE = THINKING_SUMMARIES_NONINTERACTIVE_198.patches[1]
_DEFINE = STREAMING_THINKING.patches[1]
_MOUNT = STREAMING_THINKING.patches[3]


def _node(tmp_path: Path, source: str) -> None:
    node = shutil.which("node")
    if node is None:
        pytest.skip("node is unavailable")
    script = tmp_path / "thinking-337.mjs"
    script.write_text('import assert from "node:assert/strict";\n' + source)
    result = subprocess.run(  # noqa: S603 - Run local regression code.
        [node, str(script)], capture_output=True, text=True, timeout=30
    )
    assert result.returncode == 0, result.stdout + result.stderr


def test_ungroup_keeps_the_memory_save_extractor() -> None:
    source = (
        "let f=te(m)?V(m,t):null,P=f===null?Re(m):void 0,"
        "y=f===null?ot(m,s):Ie;if(f){s.latestThinkingSummary=void 0;}"
    )
    patched = PatchSet("ungroup", (_UNGROUP,)).apply(source)
    assert patched == (
        "let f=te(m)?V(m,t):null,P=f===null?void 0:void 0,"
        "y=f===null?ot(m,s):Ie;if(f){s.latestThinkingSummary=void 0;}"
    )


def test_subagent_filter_keeps_thinking_when_setting_is_on(tmp_path: Path) -> None:
    source = (
        "let setting=!1;function nfr(){return Ct().showThinkingSummaries??!1}"
        "function Ct(){return{showThinkingSummaries:setting}}"
        "function A7d(e,{useExactTools:o,forwardSubagentText:s,isAsync:g,"
        "isNonInteractiveSession:h,sessionDisplayExplicit:y,isRemoteWorker:E,"
        "isChatOriginCoworkSession:R}){if(!h||o||s||g&&!R)return e;"
        'if(!E&&(y||e.display==="omitted"))return e;'
        'return{...e,display:"omitted",displayExplicit:!1}}'
    )
    patched = PatchSet("preserve", (_PRESERVE,)).apply(source)
    assert "{if(nfr()||!h||o||s||g&&!R)return e;" in patched
    _node(
        tmp_path,
        patched
        + """
const thinking={type:"adaptive",display:"summarized"};
const sync={isNonInteractiveSession:!0,isAsync:!1,isRemoteWorker:!0,
  isChatOriginCoworkSession:!1};
assert.equal(A7d(thinking,sync).display,"omitted");
setting=!0;
assert.equal(A7d(thinking,sync),thinking);
""",
    )


_VIEW_337 = (
    "function ylt(a){let u=E(93),m,h,b,v;if(u[0]!==a)"
    "({source:h,hidePlaceholder:b,onRowsDrawn:m,...v}=a);"
    "const Pt=X?.stream??null,ro=1;let Yt;"
    "if(u[86]!==Xt)Yt=s(Ivn.Provider,{value:Pt,children:[Ir,wo,rs,Xt,Ge]}),"
    "u[86]=Xt,u[92]=Yt;else Yt=u[92];return Yt}"
)
_BINDINGS = (
    "e(rMe,{addMargin:f,param:d,isTranscriptMode:true,verbose:true});"
    "Me(a,(Q)=>Q.isLoading)??!1;"
    "qe=NCe(ve||!Pe?j:ca);"
)


def test_preview_definition_accepts_four_locals() -> None:
    patched = PatchSet("define", (_DEFINE,)).apply(_BINDINGS + _VIEW_337)
    helper = patched.index("function _ccThinkingPreview({stream})")
    assert patched.index("function ylt(a){") > helper
    assert "let current=Me(stream,state=>state.streamingThinking);" in patched
    assert 'let text=NCe(current?.thinking??"");' in patched


def test_preview_mounts_on_the_stream_provider_with_five_children() -> None:
    patched = PatchSet("mount", (_MOUNT,)).apply(_VIEW_337)
    assert (
        "s(Ivn.Provider,{value:Pt,children:"
        "[Ir,wo,rs,Xt,Ge,s(_ccThinkingPreview,{stream:Pt})]}),u[86]=Xt"
    ) in patched


def test_mount_skips_providers_without_a_stream_value() -> None:
    boolean_context = (
        "if(lo[56]!==Zr)xr=s(oMe.Provider,{value:Zr,children:[rs,Zo,vr]}),"
        "lo[56]=Zr,lo[60]=xr;"
    )
    assert _MOUNT.pattern.search(boolean_context) is None
    patched = PatchSet("mount", (_MOUNT,)).apply(boolean_context + _VIEW_337)
    assert patched.startswith(boolean_context)
    assert patched.count("_ccThinkingPreview") == 1


def test_native_thinking_337() -> None:
    path = os.environ.get("CCPATCH_337_SOURCE")
    if not path:
        pytest.skip("set CCPATCH_337_SOURCE to pristine 2.1.337 source")
    source = Path(path).read_text()
    assert 'VERSION:"2.1.337"' in source
    patched = source
    for patch_set in (
        thinking_expanded((2, 1, 337)),
        THINKING_SUMMARIES_NONINTERACTIVE_198,
        STREAMING_THINKING,
    ):
        patched = patch_set.apply(patched)

    # Only the summary extractor should disappear. Keep the adjacent memory call.
    ((summary, memory),) = re.findall(
        r":null,([\w$]+=[\w$]+===null\?)[\w$]+\([\w$]+\)"
        r"(:void 0,[\w$]+=[\w$]+===null\?[\w$]+\([\w$]+,[\w$]+\):[\w$]+;"
        r"if\([\w$]+\)\{[\w$]+\.latestThinkingSummary=void 0;)",
        source,
    )
    assert summary + "void 0" + memory in patched
    (setting,) = re.findall(
        r"function ([\w$]+\(\))\{return [\w$]+\(\)\.showThinkingSummaries\?\?!1\}",
        source,
    )
    (guard,) = re.findall(
        r"isChatOriginCoworkSession:[\w$]+\}\)\{if\("
        r"(![\w$]+\|\|[\w$]+\|\|[\w$]+\|\|[\w$]+&&![\w$]+\)return [\w$]+;)",
        source,
    )
    assert "{if(" + setting + "||" + guard in patched

    ((provider, jsx, stream),) = re.findall(
        r"\)([\w$]+=([\w$]+)\([\w$]+\.Provider,\{value:([\w$]+),children:"
        r"\[[\w$]+(?:,[\w$]+){4})\]\}\)",
        source,
    )
    preview = f"{jsx}(_ccThinkingPreview,{{stream:{stream}}})"
    assert provider + "," + preview + "]})" in patched
    assert patched.count("_ccThinkingPreview,{stream") == 1
