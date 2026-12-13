"""Background dispatches reach the patched daemon with their provider env."""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

import pytest

from ccpatch.patches import PatchSet, background_provider_environment

_DISPATCH_PATCHES = (
    "dispatch-provider-env-over-socket-before-daemon-is-seen",
    "await-socket-dispatch-without-dispatch-file",
)

# The native 2.1.301 client dispatch, with its helpers replaced by recorders.
# The daemon is not confirmed (`l` is false), so the native client writes a
# dispatch file and sends only "await-ack" over the socket.
_CLIENT = (
    "async function ze(e,n=!1,o=Date.now(),r){let s=mN(),l=s.daemonConfirmedUp&&"
    'Dj()===""&&xf()===null;let p=Object.keys(e.reattachEnv??{}).filter((w)=>'
    '!Pwt.has(w)),k=l||p.length>0,h=Mzt("cli-bg-dispatch");try{let w=Kpe(),'
    "v=sn(w,`${e.short}.json`),S=Ue.daemon([\"dispatch\",`${e.short}.json`]),"
    'u="ack-timeout",A="no ack",C="nonce1",y=40;for(let T=0;T<3;T++){if(k){'
    'let B={proto:oc,op:"dispatch",d:{...e,nonce:C},timeoutMs:5000,auth:await '
    "MPe()},L=await Eg(B,{timeoutMs:6000});while(!L.ok&&L.code===\"ESTARTING\"&&"
    "y>0)y--,await J(200),L=await Eg(B,{timeoutMs:6000});if(L.ok&&L.op==="
    '"dispatch")return _t(e,L.pid,L.messagingSock,o,L.via);if("code"in L&&'
    'L.code==="ESTALE"){if(u="stale-short",A=L.error,T<2){continue}break}'
    't(`bg: socket dispatch fell through (${"code"in L?L.code:"?"}), using file '
    'path${p.length>0?` without ${p.join(", ")}`:""}`,{level:p.length>0?"warn":'
    '"debug"})}try{let B=_({...e,reattachEnv:e.reattachEnv&&q2e(e.reattachEnv,'
    "Pwt),nonce:C});if(z()&&r!==void 0){let L=await r.write(S,B,{mode:384});"
    'if(!L.ok){u="dispatch-write",A=cn(L.error);break}}else await xn(v,B,384)'
    ".catch(async(L)=>{if(!W(L))throw L;await rn(w,{recursive:!0,mode:448}),"
    'await xn(v,B,384)})}catch(B){u="dispatch-write",A=d(B);break}let P={proto:'
    'oc,op:"await-ack",short:e.short,nonce:C,timeoutMs:5000},R=await Eg(P,'
    '{timeoutMs:6000});while(!R.ok&&R.code==="ESTARTING"&&y>0)y--,await J(200),'
    'R=await Eg(P,{timeoutMs:6000});if(R.ok&&R.op==="await-ack")return _t(e,'
    "R.pid,R.messagingSock,o,R.via,p.length>0?p:void 0);await on(v).catch(()=>"
    '{});u="ack-timeout";A="no ack";if(T===2)break}return{ok:!1,reason:u,'
    "detail:A,nonce:C}}finally{h()}}"
)

_CLIENT_HARNESS = """
const sent=[],files=[],logs=[];let replies=[];
const state={daemonConfirmedUp:false};
const mN=()=>state,Dj=()=>"",xf=()=>null,Pwt=new Set(["PATH"]),Mzt=()=>()=>{};
const Kpe=()=>"/dispatch",sn=(a,b)=>a+"/"+b,Ue={daemon:(x)=>x.join("/")};
const oc=1,MPe=async()=>"key",J=async()=>{},z=()=>false,_=JSON.stringify;
const q2e=(env)=>env,on=async()=>{},W=()=>false,rn=async()=>{},d=String;
const cn=String,t=(message,options)=>logs.push([message,options?.level]);
const xn=async(path,body)=>{files.push(path)};
const Eg=async(request)=>{sent.push(request.op);return replies.shift()};
const _t=(e,pid,sock,o,via,dropped)=>({ok:true,pid,via,dropped});
"""


def _node(tmp_path: Path, source: str) -> None:
    node = shutil.which("node")
    if node is None:
        pytest.skip("node is unavailable")
    script = tmp_path / "dispatch-301.mjs"
    script.write_text('import assert from "node:assert/strict";\n' + source)
    result = subprocess.run(  # noqa: S603 - Run local regression code.
        [node, str(script)], capture_output=True, text=True, timeout=30
    )
    assert result.returncode == 0, result.stdout + result.stderr


def _apply(names: tuple[str, ...], source: str) -> str:
    patches = tuple(
        patch
        for patch in background_provider_environment((2, 1, 301)).patches
        if patch.name in names
    )
    assert len(patches) == len(names)
    return PatchSet(name="test", patches=patches).apply(source)


_SOCKET_DISPATCH_PATCHES = (
    *_DISPATCH_PATCHES,
    "refuse-dispatch-without-provider-env",
    "report-provider-refusal-to-ack-waiters",
)


@pytest.mark.parametrize("version", [(2, 1, 288), (2, 1, 301), (2, 1, 999), (3, 0, 0)])
def test_socket_dispatch_patches_apply_to_later_versions(
    version: tuple[int, int, int],
) -> None:
    names = {patch.name for patch in background_provider_environment(version).patches}
    assert names.issuperset(_SOCKET_DISPATCH_PATCHES)


def test_socket_dispatch_patches_skip_versions_without_their_anchors() -> None:
    names = {
        patch.name for patch in background_provider_environment((2, 1, 280)).patches
    }
    assert names.isdisjoint(_SOCKET_DISPATCH_PATCHES)


def test_client_dispatches_over_socket_before_daemon_is_seen(
    tmp_path: Path,
) -> None:
    patched = _apply(_DISPATCH_PATCHES, _CLIENT)
    assert "using file path" not in patched
    _node(
        tmp_path,
        _CLIENT_HARNESS
        + patched
        + """
replies=[{ok:true,op:"dispatch",pid:7,via:"spare"}];
assert.deepEqual(await ze({short:"abc",reattachEnv:{PATH:"/bin"}}),
  {ok:true,pid:7,via:"spare",dropped:undefined});
assert.deepEqual(sent,["dispatch"]);
assert.deepEqual(files,[]);
""",
    )


def test_client_awaits_incomplete_socket_dispatch_without_file(
    tmp_path: Path,
) -> None:
    patched = _apply(_DISPATCH_PATCHES, _CLIENT)
    _node(
        tmp_path,
        _CLIENT_HARNESS
        + patched
        + """
replies=[{ok:false,code:"ETIMEOUT",error:"slow"},{ok:true,op:"await-ack",pid:8,via:"cold"}];
assert.deepEqual(await ze({short:"abc",reattachEnv:{SECRET_ENV:"1"}}),
  {ok:true,pid:8,via:"cold",dropped:undefined});
assert.deepEqual(sent,["dispatch","await-ack"]);
assert.deepEqual(files,[]);
assert.deepEqual(logs,[["bg: socket dispatch fell through (ETIMEOUT), waiting for its acknowledgement","warn"]]);
""",
    )


# The patched manager dispatch, reduced to its provider check and the native
# cwd refusal that names the log and settle callbacks.
_MANAGER = (
    "const le=async(p,C=0,U,oe=!1,_ccProviderEnv)=>{"
    '_ccProviderEnv=_ccProviderRetain(_ccProviderEnv);if(y)return"closed";re=!0;'
    "let me=oe;if(me&&!a.has(p.short)){let s=s1r(p.cwd);if(r(`bg refused "
    '${p.short} (${p.source}): ${s}`),i("tengu_bg_spawn_cwd_gone",{}),'
    'f("daemon_bg_session_create","cwd_gone"),p.nonce)D(p.short,p.nonce,s);'
    'return"refused"}started.push([p.short,_ccProviderEnv]);return"spawned"};'
)

_MANAGER_HARNESS = """
const logs=[],settled=[],started=[],a=new Map;let y=false,re=false,fail=null;
const r=(message)=>logs.push(message),D=(...args)=>settled.push(args);
const i=()=>{},f=()=>{},s1r=()=>"cwd is gone";
function _ccProviderRetain(env){if(fail)throw fail;
  if(env==null)throw Object.assign(Error("provider env is unavailable"),{code:"EPROVIDERENV"});
  return Object.freeze({...env})}
"""


def test_daemon_logs_and_settles_dispatch_without_provider_env(
    tmp_path: Path,
) -> None:
    patched = _apply(("refuse-dispatch-without-provider-env",), _MANAGER)
    _node(
        tmp_path,
        _MANAGER_HARNESS
        + patched
        + """
const job={short:"abc",source:"shell",nonce:"n1",cwd:"/"};
assert.equal(await le(job),"refused");
assert.equal(re,false);
assert.deepEqual(started,[]);
assert.deepEqual(logs,["bg refused abc (shell): provider env is unavailable"]);
assert.deepEqual(settled,[["abc","n1",{error:"provider env is unavailable",code:"EPROVIDERENV"}]]);
assert.equal(await le({...job,nonce:void 0}),"refused");
assert.equal(settled.length,1);
assert.equal(await le(job,0,void 0,false,{ANTHROPIC_API_KEY:"k"}),"spawned");
assert.deepEqual(started,[["abc",{ANTHROPIC_API_KEY:"k"}]]);
assert.equal(await le(job,0,void 0,true,{ANTHROPIC_API_KEY:"k"}),"refused");
assert.deepEqual(settled[1],["abc","n1","cwd is gone"]);
fail=TypeError("unrelated");
await assert.rejects(le(job,0,void 0,false,{}),TypeError);
""",
    )


# The native 2.1.301 acknowledgement waiter.
_ACK_WAITER = (
    "function Ie(r){return!r.record.outcome&&!r.isRetiring&&!r.isKilling}"
    "function Zt(r,e){return r!==void 0&&e===void 0?Be(r,25):J(25)}"
    "async function Qt(r,e,n,s,h,w,p,S){let y=Date.now()+Math.min(p,30000),R=!1,"
    'A=!1,C,M,L=S?.then((H)=>{M=H},(H)=>{l(H),M="dropped"});while(Date.now()<y)'
    '{if(n.destroyed)return;let H=M==="dup-live"||M==="dropped"||M==="refused"||'
    'M==="closed",I=r.get(h),Y=w!==void 0&&I?.record.nonce!==w?e.get(h):void 0;'
    "if(Y!==void 0&&Y.nonce===w){if(Y.refusal!==void 0)return D(n,{ok:!1,"
    'error:Y.refusal,code:"ECWDGONE"});return D(n,{ok:!0,op:s,short:h,pid:0,'
    'messagingSock:"",via:"cold"})}if(I){if(w&&I.record.nonce!==w){if(A=!0,'
    "C=Ie(I)?I:void 0,H)break;if(!C&&!R)R=!0,y+=Math.min(p,30000);await Zt(L,M);"
    "continue}return D(n,{ok:!0,op:s,short:h,pid:I.record.pid,messagingSock:"
    'I.record.messagingSock??"",via:I.via})}if(C=void 0,H)break;await Zt(L,M)}'
    "return D(n,{ok:!1,error:`${df()} didn't acknowledge in time \\u2014 retry`,"
    'code:"ETIMEOUT"})}'
)

_ACK_HARNESS = """
const J=(ms)=>new Promise((resolve)=>setTimeout(resolve,ms));
const Be=(promise,ms)=>Promise.race([promise,J(ms)]),l=()=>{},df=()=>"daemon";
let reply;const D=(socket,value)=>{reply=value};
const socket={destroyed:false};
"""


def test_ack_waiter_reports_provider_refusal_only_to_await_ack(
    tmp_path: Path,
) -> None:
    patched = _apply(("report-provider-refusal-to-ack-waiters",), _ACK_WAITER)
    _node(
        tmp_path,
        _ACK_HARNESS
        + patched
        + """
const refusal={error:"provider env is unavailable",code:"EPROVIDERENV"};
let handles=new Map,settled=new Map([["abc",{nonce:"n1",refusal}]]);
await Qt(handles,settled,socket,"await-ack","abc","n1",5000);
assert.deepEqual(reply,{ok:false,error:"provider env is unavailable",code:"EPROVIDERENV"});

settled=new Map([["abc",{nonce:"n1",refusal:"cwd is gone"}]]);
await Qt(handles,settled,socket,"await-ack","abc","n1",5000);
assert.deepEqual(reply,{ok:false,error:"cwd is gone",code:"ECWDGONE"});

// An older client redispatches over the socket with the nonce of its refused
// dispatch file. Wait for the worker of that socket dispatch.
settled=new Map([["abc",{nonce:"n1",refusal}]]);
const dispatched=J(60).then(()=>{handles.set("abc",{record:{nonce:"n1",pid:9},via:"spare"});return"spawned"});
await Qt(handles,settled,socket,"dispatch","abc","n1",5000,dispatched);
assert.deepEqual(reply,{ok:true,op:"dispatch",short:"abc",pid:9,messagingSock:"",via:"spare"});
""",
    )


def test_native_dispatch_301_source() -> None:
    path = os.environ.get("CCPATCH_301_SOURCE")
    if not path:
        pytest.skip("set CCPATCH_301_SOURCE to pristine 2.1.301 source")
    source = Path(path).read_text()
    assert 'VERSION:"2.1.301"' in source
    patched = background_provider_environment((2, 1, 301)).apply(source)
    assert "using file path" not in patched
    assert "waiting for its acknowledgement" in patched
    assert '"cli-bg-dispatch")' in patched
    assert patched.count('code:"EPROVIDERENV"});return"refused"}') == 1
    assert 'typeof Y.refusal==="object"?{ok:!1,...Y.refusal}' in patched
