"""Keep retraction archives correct with the 2.1.337 session-aware writer."""

from __future__ import annotations

import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from ccpatch.retractions import RetractionPatchError, patch_retractions

_SOURCE = '''
async function remove(e,o,s){let g=flag()&&o!==void 0?o:void 0,h=s??session(),y=writer(),{drained:E}=await y.recordInTurn(h,void 0,()=>y.removeMessageByUuid(e,h,g));await E}
async function continuation(e,o){let s=flag()&&o!==void 0?o:void 0,g=session(),h=writer(),{drained:y}=await h.recordInTurn(g,void 0,async()=>(await store().sessionMessages(g,s)).has(e)?h.removeMessageByUuid(e,g,s):{drained:Promise.resolve()});await y}
const ui={onTombstone:(h)=>{let{transcript:U,storageV5:z}=this._requireHost();if(U.apply({type:"remove-by-uuid",uuid:h.uuid}),this.stream.transcriptRetractedUuids.delete(h.uuid))return;remove(h.uuid,z)}};
for(let uuid of ids)apply({type:"remove-by-uuid",uuid:uuid}),this.stream.transcriptRetractedUuids.add(uuid),continuation(uuid,storage)
function sdk({conversation:e,messages:o,persistSession:s,storageV5:g,holdsLoadersRows:y=!1}){let O=0;function evict(W){let Y=o.findLastIndex((ye)=>ye.uuid===W);if(Y!==-1){let ye=o[Y];if(o.splice(Y,1),O>Y){O--;if(s){metric("tengu_tombstone_persisted_removal",{message_type:safe(ye.type)});let le=session();inOrder(async()=>{remove(W,g,le).catch(report)})}}}let de=e.findLastIndex((ye)=>ye.uuid===W);if(de!==-1)e.splice(de,1)}return{evict,advance(){O=o.length}}}
async removeMessageByUuid(e,o,s){return this.trackWrite(async()=>{let g=o===this.store.getSessionId()?this.sessionFile:await this.getExistingSessionFile(o,s);if(!g)return{drained:Promise.resolve()};this.restartReplayIndex(g,!0),this.queuedToolResults.clear();let h=this.enqueueRemove(g,e,s);return this.trackWrite(()=>h),{drained:h}})}
async performRemoveByUuid(e,o,s,g=!1){let h=s!==void 0?key(e):void 0;if(v5()&&s!==void 0&&h!==void 0)return this.removeByUuidV5(s,h,o);if(diskless())return;events.push(["purge",g])}
async removeByUuidV5(...args){events.push(["v5",...args])}
enqueueRemove(e,o,s){return new Promise((g)=>{this.pushQueueItem(e,{removeUuid:o,resolve:g,storageV5:s})})}
async drain(e,_e,Z){if("removeUuid"in _e)await this.performRemoveByUuid(e,_e.removeUuid,_e.storageV5,Z)}
async appendEntry(e,o=this.store.getSessionId(),s,g,h,y,E){let Z=await this.store.sessionMessages(o,g),te=e.isSidechain;switch(e.type==="host-row"?"route-by-agent":policy[e.type]){}}
var policy={user:"dedup-transcript",assistant:"dedup-transcript"};
fireMirror(e,o){for(let s of this.mirrors)s(e,o)}
if(E){if(isTranscript(E))E=await resolveTranscript(E,{onTranscriptUnreadable:(error)=>{V=error},storageV5:s.storageV5});}
'''

_ARCHIVE_STUB = '''
const captures=[];
globalThis.__ccpatchRuntime={retractions:{recordType:"ccpatch-retracted",
  capture(...args){captures.push(args)},
  pending:(id,uuid)=>pending.get(`${id}:${uuid}`)}};
const pending=new Map();
'''


def _between(source: str, start: str, end: str) -> str:
    offset = source.index(start)
    return source[offset : source.index(end, offset + len(start))]


def _node(tmp_path: Path, name: str, code: str) -> None:
    node = shutil.which('node')
    if node is None:
        pytest.skip('node is unavailable')
    script = tmp_path / name
    script.write_text('import assert from "node:assert/strict";\n' + code)
    result = subprocess.run(  # noqa: S603 - Run local regression code.
        [node, str(script)], capture_output=True, text=True, timeout=60
    )
    assert result.returncode == 0, result.stderr


def test_retraction_337_entry_points_capture_for_the_owning_session(
    tmp_path: Path,
) -> None:
    patched = patch_retractions(_SOURCE)
    assert 'async function continuation(e,n,m,h){return remove(e,n,void 0,m,h)}' in (
        patched
    )
    entry = _between(patched, 'async function remove(', '\nconst ui=')
    _node(
        tmp_path,
        'retraction-337-entry.mjs',
        _ARCHIVE_STUB
        + '''
const removals=[];
const flag=()=>true,session=()=>"current",store=()=>{throw Error("no membership check")};
const writer=()=>({
  async recordInTurn(id,_,run){assert.equal(typeof id,"string");return run()},
  removeMessageByUuid(...args){removals.push(args);return{drained:Promise.resolve()}},
});
'''
        + entry
        + '''
const row={uuid:"a"},rows=[row],storage={v5:true};
await remove("a",storage,undefined,row,rows);
assert.deepEqual(captures.splice(0),[["current",row,rows]]);
assert.deepEqual(removals.splice(0),[["a","current",storage]]);
await remove("a",storage,"other");
assert.deepEqual(captures.splice(0),[["other",undefined,undefined]]);
assert.deepEqual(removals.splice(0),[["a","other",storage]]);
await remove("a",storage,"held",row,rows,false);
assert.deepEqual(captures.splice(0),[["held",row,rows]]);
assert.deepEqual(removals.splice(0),[]);
await continuation("b",storage,row,rows);
assert.deepEqual(captures.splice(0),[["current",row,rows]]);
assert.deepEqual(removals.splice(0),[["b","current",storage]]);
''',
    )


def test_retraction_337_ui_capture_reads_destructured_transcript() -> None:
    patched = patch_retractions(_SOURCE)
    assert (
        'let{transcript:U,storageV5:z}=this._requireHost();'
        'remove(h.uuid,z,void 0,h,U.getSnapshot());'
        'U.apply({type:"remove-by-uuid",uuid:h.uuid});'
        'this.stream.transcriptRetractedUuids.delete(h.uuid)}'
    ) in patched


def test_retraction_337_sdk_capture_keeps_writer_call_order(tmp_path: Path) -> None:
    patched = patch_retractions(_SOURCE)
    sdk = _between(patched, 'function sdk(', '\nasync removeMessageByUuid(')
    assert 'remove(W,g,le)' not in sdk
    _node(
        tmp_path,
        'retraction-337-sdk.mjs',
        '''
const calls=[],ordered=[],metrics=[];
let sessionId="s1";
function remove(...args){calls.push(args.length>3?[...args.slice(0,4),args[4].slice(),args[5]]:args);return Promise.resolve()}
const session=()=>sessionId,safe=x=>x,report=()=>{};
const metric=(...args)=>metrics.push(args);
const inOrder=(run)=>{ordered.push(run)};
'''
        + sdk
        + '''
const row={type:"assistant",uuid:"a"},storage={v5:true};
const messages=[row],conversation=[row];
const persisted=sdk({conversation,messages,persistSession:true,storageV5:storage});
persisted.advance();persisted.evict("a");
assert.deepEqual(calls.splice(0),[["a",storage,"s1",row,[row],false]]);
assert.equal(ordered.length,1);
sessionId="s2";
await ordered.splice(0)[0]();
assert.deepEqual(calls.splice(0),[["a",storage,"s1"]]);
assert.equal(metrics.length,1);
assert.equal(messages.length,0);assert.equal(conversation.length,0);
const unsent={type:"user",uuid:"b"};
sdk({conversation:[],messages:[unsent],persistSession:true,storageV5:undefined}).evict("b");
assert.equal(calls.splice(0)[0][3],unsent);
assert.equal(ordered.splice(0).length,1);
assert.equal(metrics.length,1);
sdk({conversation:[],messages:[{uuid:"c"}],persistSession:false,storageV5:undefined}).evict("c");
assert.equal(calls.splice(0)[0][5],false);
assert.equal(ordered.length,0);
''',
    )


def test_retraction_337_writer_archives_under_queued_session(tmp_path: Path) -> None:
    patched = patch_retractions(_SOURCE)
    assert 'if(s===void 0&&!diskless())try{' in patched
    _node(
        tmp_path,
        'retraction-337-writer.mjs',
        _ARCHIVE_STUB
        + 'class Writer{'
        + _between(patched, 'async removeMessageByUuid(', '\nasync appendEntry(')
        + '''
store={getSessionId:()=>"session"};sessionFile="file";queuedToolResults=new Map([["tool",1]]);
pendingEntries=[{entry:{uuid:"held"},storageV5:undefined}];skip=false;
shouldSkipPersistence(){return this.skip}trackWrite(fn){return fn()}
async getExistingSessionFile(id){return id==="other"?"other-file":undefined}
restartReplayIndex(...args){events.push(["restart",...args])}
pushQueueItem(file,item){events.push(["queue",file,item.removeUuid,item.storageV5,item.ccpatchSessionId]);item.resolve()}
}
const events=[];
const key=path=>"key:"+path;
let disk=false,fail=false;
const diskless=()=>disk,v5=()=>true;
const __ccpatchRetractionStorage={async replace(...args){events.push(["archive",...args]);if(fail)throw Error("disk failure")}};
const writer=new Writer();
let result=await writer.removeMessageByUuid("message","session");
await result.drained;
assert.equal(writer.queuedToolResults.size,0);
assert.deepEqual(events.splice(0),[["restart","file",true],["queue","file","message",undefined,"session"]]);
await writer.removeMessageByUuid("message","other");
assert.deepEqual(events.splice(0),[["restart","other-file",true],["queue","other-file","message",undefined,"other"]]);
await (await writer.removeMessageByUuid("message","gone")).drained;
assert.deepEqual(events.splice(0),[]);
writer.sessionFile=null;
const record={type:"ccpatch-retracted",originalUuid:"held"};
pending.set("session:held",record);
await (await writer.removeMessageByUuid("held","session")).drained;
assert.deepEqual(writer.pendingEntries,[{entry:record,storageV5:undefined}]);
writer.skip=true;
await (await writer.removeMessageByUuid("message","session")).drained;
assert.deepEqual(events.splice(0),[]);
await writer.drain("file",{removeUuid:"message",storageV5:undefined,ccpatchSessionId:"other"},true);
assert.deepEqual(events.splice(0),[["archive","file","other","message"]]);
fail=true;
await writer.performRemoveByUuid("file","message",undefined,true);
assert.deepEqual(events.splice(0),[["archive","file","session","message"],["purge",true]]);
disk=true;
await writer.performRemoveByUuid("file","message");
assert.deepEqual(events.splice(0),[]);
const remote={};
await writer.performRemoveByUuid("file","message",remote);
assert.deepEqual(events.splice(0),[["v5",remote,"key:file","message"]]);
''',
    )


def test_retraction_337_append_guards_use_session_parameter() -> None:
    patched = patch_retractions(_SOURCE)
    archive = 'globalThis.__ccpatchRuntime.retractions'
    assert (
        f'async appendEntry(e,o=this.store.getSessionId(),s,g,h,y,E){{'
        f'if(e.uuid&&{archive}.pending(o,e.uuid))return;'
        f'if(e.type==={archive}.recordType&&g!==void 0)return;'
    ) in patched
    assert f'sessionMessages(o,g);if(e.uuid&&{archive}.pending(o,e.uuid))return;' in (
        patched
    )
    assert (
        f'if(e.uuid&&{archive}.pending(o,e.uuid))return;'
        'switch(e.type==="host-row"?"route-by-agent":policy[e.type]){'
    ) in patched
    assert 'fireMirror(e,o){o=o.filter(' in patched
    assert 'restore(E.fullPath,flag()?s.storageV5:void 0,key(E.fullPath))' in patched


@pytest.fixture(scope='module')
def native() -> tuple[str, str]:
    path = os.environ.get('CCPATCH_337_SOURCE')
    if not path:
        pytest.skip('set CCPATCH_337_SOURCE to pristine 2.1.337 source')
    source = Path(path).read_text()
    assert 'VERSION:"2.1.337"' in source
    return source, patch_retractions(source)


def test_native_retraction_337(native: tuple[str, str]) -> None:
    source, patched = native
    # All entry points must still use the original session-aware remover.
    ((remove, session, continuation),) = re.findall(
        r'async function ([\w$]+)\(e,o,s\)\{let g=[\w$]+\(\)&&o!==void 0\?o:void 0,'
        r'h=s\?\?([\w$]+\(\)),[^;]+\.removeMessageByUuid\(e,h,g\)\);await [\w$]+\}'
        r'async function ([\w$]+)\(e,o\)',
        source,
    )
    assert (
        f'async function {remove}(e,o,s,_ccMessage,_ccRows,_ccRemove=!0){{'
        f'try{{globalThis.__ccpatchRuntime.retractions.capture(s??{session},_ccMessage,_ccRows)}}'
    ) in patched
    assert (
        f'async function {continuation}(e,n,m,h){{return {remove}(e,n,void 0,m,h)}}'
        in patched
    )

    (transcript,) = re.findall(
        r'onTombstone:\(h\)=>\{let\{transcript:([\w$]+),storageV5:z\}=this\._requireHost\(\);',
        source,
    )
    assert (
        f'{remove}(h.uuid,z,void 0,h,{transcript}.getSnapshot());{transcript}.apply('
        in patched
    )
    ((evict, schedule),) = re.findall(
        r'function ([\w$]+)\(W\)\{let Y=o\.findLastIndex\(.{1,300}?'
        r'"tengu_tombstone_persisted_removal",[^;]+;let le=[\w$]+\(\);'
        r'([\w$]+)\(async\(\)=>\{',
        source,
    )
    assert (
        f'function {evict}(W){{let _ccSession={session};{remove}(W,g,_ccSession,'
        'o.findLast((_ccRow)=>_ccRow?.uuid===W)??e.findLast((_ccRow)=>_ccRow?.uuid===W),o,!1);'
        f'if(s){schedule}(async()=>{{{remove}(W,g,_ccSession).catch(i)}});'
    ) in patched
    assert 'let h=this.enqueueRemove(g,e,s,o);' in patched
    assert (
        'this.performRemoveByUuid(e,_e.removeUuid,_e.storageV5,Z,_e.ccpatchSessionId)'
        in patched
    )
    ((key, diskless),) = re.findall(
        r'async performRemoveByUuid\(e,o,s,g=!1\)\{let h=s!==void 0\?([\w$]+\(e\)):void 0;'
        r'if\([^;]+\)return this\.removeByUuidV5\(s,h,o\);if\(([\w$]+\(\))\)return;',
        source,
    )
    assert (
        'async performRemoveByUuid(e,o,s,g=!1,_ccSession=this.store.getSessionId()){'
        f'let h=s!==void 0?{key}:void 0;if(s===void 0&&!{diskless})try{{'
    ) in patched
    # The compactor keeps types without a policy, so archive records survive it.
    assert re.search(
        r'function [\w$]+\(e\)\{if\(e==="host-row"\)return"boundary-cleared";'
        r'return [^;]{0,120}\[e\]\?\?"accumulate"\}',
        source,
    )
    with pytest.raises(RetractionPatchError, match='missing transcript removal'):
        patch_retractions(patched)
