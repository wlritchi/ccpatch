"""Background agents on 2.1.337 get the extra credentials from daemon memory."""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

import pytest

from ccpatch.module_runtime import source_modules
from ccpatch.patches import (
    BACKGROUND_HELD_CREDENTIALS,
    HELD_CREDENTIAL_KEYS,
    MULTI_PROVIDER_SDK,
    PatchSet,
    Version,
    default_patch_sets,
)

# Excerpts from the 2.1.337 bundle. Identifiers are as minified upstream; the
# code between the anchors is cut down.
_CLIENT = (
    "function bn(o,c,u){return{env:{},reattachEnv:{...c,...!o?.exec&&"
    '{...Nnc(Lfr()),...u&&{CLAUDE_BG_WORKSPACE_TRUSTED:"1"}}},'
    "worktree:o?.worktree?{path:o.worktree.path}:void 0}}"
)
_SERVER = (
    "function eLl(Z,I,R){return{stallRespawnPending:!1,settledDispatches:Z,"
    "controlKey:I,holdsCredential:HWd(process.env),storageV5:R}}"
)
_DISPATCH = (
    "async function Hn(g,e,q){switch(g.op){"
    'case"list":return x(e,{ok:!0,op:"list"});'
    'case"dispatch":if(!j6(g.auth,q))return x(e,{ok:!1,error:"dispatch rejected: '
    "this client didn't present the daemon control key\",code:\"EAUTH\"});"
    "if(await W(0),e.readableEnded||e.destroyed){"
    'l("tengu_bg_dispatch_stale_drop",{});return}'
    'return Tt(h,U,e,"dispatch",g.d.short,g.d.nonce,g.timeoutMs,y(g.d));'
    'case"reply":return x(e,{ok:!0})}}'
)
_WORKER = (
    "function we(e,s,n,h,a){let o={...process.env};"
    'let c={...o,...e.env,CLAUDE_CODE_SESSION_KIND:"bg"};'
    'if(e.launch.mode==="exec"){for(let C of Object.keys(c))'
    'if(C.startsWith("CLAUDE_"))delete c[C];c.CLAUDE_PTY_HOST_EXEC="1"}'
    "return pi(c,e),Ne(c),c}"
)
_SPARE = (
    "function Ci(e){let s=Cw(()=>({...process.env}));he(s);"
    "for(let n of rqe)delete s[n];"
    'return Object.assign(s,{CLAUDE_CODE_SESSION_KIND:"bg",'
    "CLAUDE_BG_PTY_AUTH:e.ptyAuth,CLAUDE_BG_CLAIM_AUTH:e.claimAuth}),Ne(s),s}"
)
_STUBS = (
    "const Nnc=()=>({CLAUDE_BG_DISPATCHER_SUBSCRIPTION_TYPE:\"max\"}),Lfr=()=>0;"
    "const HWd=()=>()=>!0,j6=(a,k)=>a===k,x=(_,r)=>r,W=async()=>{},l=()=>{};"
    "const h=0,U=0,Tt=(...r)=>r[7];let dispatched=[];"
    "const y=(d)=>(dispatched.push(structuredClone(d)),\"spawned\");"
    "const pi=()=>{},Ne=()=>{},Cw=(f)=>f(),he=()=>{},rqe=[];"
)


def _node() -> str:
    node = shutil.which("node")
    if node is None:
        pytest.skip("requires node")
    return node


def _run(source: str, script: str) -> None:
    result = subprocess.run(  # noqa: S603
        [
            _node(),
            "-e",
            'const assert=require("node:assert/strict");'
            + _STUBS
            + source
            + "(async()=>{"
            + script
            + "})().catch(e=>{console.error(e);process.exit(1)});",
        ],
        capture_output=True,
        text=True,
        env={"PATH": os.environ.get("PATH", "")},
    )
    assert result.returncode == 0, result.stdout + result.stderr


def _patched() -> str:
    return BACKGROUND_HELD_CREDENTIALS.apply(
        "\n".join((_CLIENT, _SERVER, _DISPATCH, _WORKER, _SPARE))
    )


def test_every_patch_matches_once() -> None:
    patched = _patched()
    assert patched.count("CCPATCH_BG_CREDENTIALS") == 3
    assert "holdsCredential:(globalThis.__ccHeldCredentials??=" in patched


def test_held_keys_follow_the_provider_definitions() -> None:
    assert HELD_CREDENTIAL_KEYS == (
        "CC_OPENAI_PROXY_AUTH_TOKEN",
        "CC_OPENAI_PROXY_EFFECTIVE_URL",
        "CC_OPENAI_AVAILABLE",
        "CC_KIMI_AUTH_TOKEN",
        "CC_ZAI_AUTH_TOKEN",
        "CC_MINIMAX_AUTH_TOKEN",
    )


def test_client_sends_its_values_in_reattach_env() -> None:
    _run(
        _patched(),
        'process.env.CLAUDE_CODE_OAUTH_TOKEN_1="one";'
        'process.env.CLAUDE_CODE_OAUTH_TOKEN_2="";'
        'process.env.CLAUDE_CODE_OAUTH_TOKEN_01="leading-zero";'
        'process.env.CLAUDE_CODE_OAUTH_TOKEN="primary";'
        'process.env.CC_OPENAI_PROXY_AUTH_TOKEN="bearer";'
        'process.env.CC_OPENAI_AVAILABLE="1";'
        'process.env.UNRELATED="x";'
        "let d=bn({},{CLAUDE_BRIDGE_REATTACH_X:\"r\"},!0);"
        "assert.deepEqual(d.reattachEnv,{CLAUDE_BRIDGE_REATTACH_X:\"r\","
        "CLAUDE_BG_DISPATCHER_SUBSCRIPTION_TYPE:\"max\","
        'CLAUDE_BG_WORKSPACE_TRUSTED:"1",CLAUDE_CODE_OAUTH_TOKEN_1:"one",'
        'CC_OPENAI_PROXY_AUTH_TOKEN:"bearer",CC_OPENAI_AVAILABLE:"1",'
        'CCPATCH_BG_CREDENTIALS:"1"});'
        "assert.deepEqual(d.env,{});"
        # An exec launch still updates the daemon's values.
        'assert.equal(bn({exec:!0},{}).reattachEnv.CCPATCH_BG_CREDENTIALS,"1");'
        # A client in a tool environment has an incomplete set.
        'process.env.CLAUDECODE="1";'
        "assert.equal(bn({},{}).reattachEnv.CCPATCH_BG_CREDENTIALS,void 0);"
        'assert.equal(bn({},{}).reattachEnv.CLAUDE_CODE_OAUTH_TOKEN_1,"one");'
        "delete process.env.CLAUDECODE;"
        'process.env.CLAUDE_CODE_CHILD_SESSION="1";'
        "assert.equal(bn({},{}).reattachEnv.CCPATCH_BG_CREDENTIALS,void 0);",
    )


def test_daemon_moves_its_start_values_into_memory() -> None:
    _run(
        _patched(),
        'process.env.CLAUDE_CODE_OAUTH_TOKEN_3="three";'
        'process.env.CC_ZAI_AUTH_TOKEN="";'
        'process.env.CLAUDE_CODE_OAUTH_TOKEN="primary";'
        'let server=eLl(0,"key",1);'
        'assert.equal(typeof server.holdsCredential,"function");'
        'assert.equal(server.controlKey,"key");'
        "assert.deepEqual(globalThis.__ccHeldCredentials,"
        '{CLAUDE_CODE_OAUTH_TOKEN_3:"three"});'
        "assert.ok(Object.isFrozen(globalThis.__ccHeldCredentials));"
        "assert.equal(process.env.CLAUDE_CODE_OAUTH_TOKEN_3,void 0);"
        'assert.equal("CC_ZAI_AUTH_TOKEN" in process.env,!1);'
        'assert.equal(process.env.CLAUDE_CODE_OAUTH_TOKEN,"primary");'
        # A second setup keeps the values that the daemon already holds.
        'process.env.CLAUDE_CODE_OAUTH_TOKEN_3="other";eLl(0,"key",1);'
        "assert.deepEqual(globalThis.__ccHeldCredentials,"
        '{CLAUDE_CODE_OAUTH_TOKEN_3:"three"});',
    )


def test_dispatch_replaces_or_merges_the_held_values() -> None:
    _run(
        _patched(),
        'globalThis.__ccHeldCredentials=Object.freeze({CLAUDE_CODE_OAUTH_TOKEN_1:"old",'
        'CC_KIMI_AUTH_TOKEN:"kimi"});'
        "const e={readableEnded:!1,destroyed:!1};"
        "const request=(reattachEnv,auth=\"key\")=>({op:\"dispatch\",auth,"
        'timeoutMs:1,d:{short:"s",nonce:"n",env:{},reattachEnv}});'
        # A dispatch without the control key changes nothing.
        'let refused=await Hn(request({CLAUDE_CODE_OAUTH_TOKEN_1:"x",'
        'CCPATCH_BG_CREDENTIALS:"1"},"bad"),e,"key");'
        'assert.equal(refused.code,"EAUTH");'
        'assert.equal(globalThis.__ccHeldCredentials.CLAUDE_CODE_OAUTH_TOKEN_1,"old");'
        # A dispatch without the marker adds its values.
        'await Hn(request({CC_OPENAI_PROXY_AUTH_TOKEN:"bearer",X:"kept"}),e,"key");'
        "assert.deepEqual(globalThis.__ccHeldCredentials,{CLAUDE_CODE_OAUTH_TOKEN_1:"
        '"old",CC_KIMI_AUTH_TOKEN:"kimi",CC_OPENAI_PROXY_AUTH_TOKEN:"bearer"});'
        'assert.deepEqual(dispatched.at(-1).reattachEnv,{X:"kept"});'
        # Without the marker, a provider URL needs the token of that provider,
        # so that a held token cannot go to a different URL.
        'await Hn(request({CC_OPENAI_PROXY_EFFECTIVE_URL:"http://elsewhere",'
        'CC_OPENAI_AVAILABLE:"1"}),e,"key");'
        'assert.equal("CC_OPENAI_PROXY_EFFECTIVE_URL" in globalThis.__ccHeldCredentials,!1);'
        'assert.equal("CC_OPENAI_AVAILABLE" in globalThis.__ccHeldCredentials,!1);'
        'assert.deepEqual(dispatched.at(-1).reattachEnv,{});'
        'await Hn(request({CC_OPENAI_PROXY_EFFECTIVE_URL:"http://proxy",'
        'CC_OPENAI_PROXY_AUTH_TOKEN:"bearer-2"}),e,"key");'
        "assert.equal(globalThis.__ccHeldCredentials.CC_OPENAI_PROXY_EFFECTIVE_URL,"
        '"http://proxy");'
        'assert.equal(globalThis.__ccHeldCredentials.CC_OPENAI_PROXY_AUTH_TOKEN,"bearer-2");'
        # A complete set replaces the values.
        'await Hn(request({CLAUDE_CODE_OAUTH_TOKEN_1:"new",CCPATCH_BG_CREDENTIALS:"1"}),'
        'e,"key");'
        "assert.deepEqual(globalThis.__ccHeldCredentials,"
        '{CLAUDE_CODE_OAUTH_TOKEN_1:"new"});'
        "assert.deepEqual(dispatched.at(-1).reattachEnv,{});"
        "assert.ok(Object.isFrozen(globalThis.__ccHeldCredentials));"
        # A dispatch with no reattach values changes nothing.
        "await Hn(request(void 0),e,\"key\");"
        'assert.equal(globalThis.__ccHeldCredentials.CLAUDE_CODE_OAUTH_TOKEN_1,"new");'
        # A stale dispatch is dropped before it changes the values.
        "const stale={readableEnded:!0,destroyed:!1};"
        "let count=dispatched.length;"
        'await Hn(request({CCPATCH_BG_CREDENTIALS:"1"}),stale,"key");'
        "assert.equal(dispatched.length,count);"
        'assert.equal(globalThis.__ccHeldCredentials.CLAUDE_CODE_OAUTH_TOKEN_1,"new");',
    )


def test_worker_env_takes_only_the_held_values() -> None:
    _run(
        _patched(),
        'process.env.CLAUDE_CODE_OAUTH_TOKEN_1="daemon-start";'
        'process.env.CC_ZAI_AUTH_TOKEN="daemon-start";'
        'process.env.ANTHROPIC_API_KEY="primary";'
        "globalThis.__ccHeldCredentials=Object.freeze({CLAUDE_CODE_OAUTH_TOKEN_2:"
        '"held",CC_OPENAI_PROXY_AUTH_TOKEN:"bearer"});'
        'let env=we({launch:{mode:"prompt"},env:{CC_KIMI_AUTH_TOKEN:"from-d-env",'
        'CLAUDE_CONFIG_DIR:"/c"}},"",void 0,"");'
        'assert.equal(env.CLAUDE_CODE_OAUTH_TOKEN_2,"held");'
        'assert.equal(env.CC_OPENAI_PROXY_AUTH_TOKEN,"bearer");'
        'assert.equal("CLAUDE_CODE_OAUTH_TOKEN_1" in env,!1);'
        'assert.equal("CC_ZAI_AUTH_TOKEN" in env,!1);'
        'assert.equal("CC_KIMI_AUTH_TOKEN" in env,!1);'
        'assert.equal(env.ANTHROPIC_API_KEY,"primary");'
        'assert.equal(env.CLAUDE_CONFIG_DIR,"/c");'
        # An exec job runs a command, so it gets no held values.
        'let exec=we({launch:{mode:"exec"},env:{}},"",void 0,"");'
        "for(let key of Object.keys(exec))"
        'assert.ok(!/^(CC_|CLAUDE_CODE_OAUTH_TOKEN_)/.test(key),key);'
        'assert.equal(exec.CLAUDE_PTY_HOST_EXEC,"1");'
        # A daemon that holds nothing gives workers nothing.
        "delete globalThis.__ccHeldCredentials;"
        'let bare=we({launch:{mode:"prompt"},env:{}},"",void 0,"");'
        'assert.equal("CLAUDE_CODE_OAUTH_TOKEN_1" in bare,!1);',
    )


def test_spare_env_has_no_extra_credentials() -> None:
    _run(
        _patched(),
        'process.env.CLAUDE_CODE_OAUTH_TOKEN_1="daemon-start";'
        'process.env.CC_MINIMAX_AUTH_TOKEN="daemon-start";'
        'let env=Ci({ptyAuth:"p",claimAuth:"c"});'
        'assert.equal("CLAUDE_CODE_OAUTH_TOKEN_1" in env,!1);'
        'assert.equal("CC_MINIMAX_AUTH_TOKEN" in env,!1);'
        'assert.equal(env.CLAUDE_BG_CLAIM_AUTH,"c");',
    )


def _patch(name: str) -> PatchSet:
    patch = next(p for p in BACKGROUND_HELD_CREDENTIALS.patches if p.name == name)
    return PatchSet(name="test", patches=(patch,))


@pytest.mark.parametrize(
    ("name", "source"),
    [
        ("send-held-credentials-in-reattach-env", _CLIENT.replace("u&&", "u||")),
        ("hold-credentials-at-daemon-start", _SERVER.replace("controlKey", "key")),
        ("accept-held-credentials-on-dispatch", _DISPATCH.replace("g.d.short", "s")),
        ("overlay-held-credentials-on-worker-env", _WORKER.replace("Ne(c),", "")),
        ("strip-held-credentials-from-spare-env", _SPARE.replace("CLAIM", "OTHER")),
    ],
)
def test_changed_anchors_fail_loudly(name: str, source: str) -> None:
    with pytest.raises(Exception, match="matched nothing"):
        _patch(name).apply(source)


def _applied(version: Version) -> set[str]:
    return {
        patch_set.name
        for patch_set in default_patch_sets(version)
        if patch_set.applies_to(version)
    }


@pytest.mark.parametrize("version", [(2, 1, 337), (2, 1, 999), (3, 0, 0)])
def test_applied_from_337(version: Version) -> None:
    assert "background-held-credentials" in _applied(version)


@pytest.mark.parametrize("version", [(2, 1, 301), (2, 1, 336)])
def test_not_applied_before_337(version: Version) -> None:
    applied = _applied(version)
    assert "background-held-credentials" not in applied
    assert "background-provider-environment" in applied


def test_native_held_credentials_337() -> None:
    path = os.environ.get("CCPATCH_337_SOURCE")
    if not path:
        pytest.skip("set CCPATCH_337_SOURCE to pristine 2.1.337 source")
    source = Path(path).read_text()
    assert 'VERSION:"2.1.337"' in source
    patched = MULTI_PROVIDER_SDK.apply(BACKGROUND_HELD_CREDENTIALS.apply(source))
    for expected in (
        '_ccHeld.CCPATCH_BG_CREDENTIALS="1";return _ccHeld})()}',
        "controlKey:I,holdsCredential:(globalThis.__ccHeldCredentials??=",
        'l("tengu_bg_dispatch_stale_drop",{});return}{let _ccEnv=g.d.reattachEnv;',
        "Object.assign(_ccEnv,globalThis.__ccHeldCredentials??{})})(c,e),c}",
        "function Ci(e){let s=Cw(()=>({...process.env}));for(let _ccKey of",
        '"CC_MINIMAX_AUTH_TOKEN"].includes(o)||SMi(o)',
    ):
        assert expected in patched, expected
    node = shutil.which("node")
    if node is None:
        return
    before = {module.name: module.source for module in source_modules(source)}
    changed = [
        module
        for module in source_modules(patched)
        if before.get(module.name) != module.source
    ]
    assert changed
    for module in changed:
        result = subprocess.run(  # noqa: S603
            [node, "--check", "--input-type=module"],
            input=module.source,
            capture_output=True,
            text=True,
        )
        assert result.returncode == 0, module.name + result.stderr
