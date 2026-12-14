"""Archive retracted messages without retaining them in model context."""

from __future__ import annotations

import re
from collections.abc import Callable
from pathlib import Path

from .module_runtime import register_module_bootstrap

_RUNTIME = Path(__file__).with_name('retraction_runtime.js').read_text()
_STORAGE = Path(__file__).with_name('retraction_storage.js').read_text()
_ARCHIVE = 'globalThis.__ccpatchRuntime.retractions'
_ID = r'[\w$]+'
_SNAPSHOT_FAILED = (
    'console.error("ccpatch: retraction snapshot failed; retaining native purge")'
)

Replacement = str | Callable[[re.Match[str]], str]


class RetractionPatchError(RuntimeError):
    """An upstream retraction anchor changed."""


def _replace(
    source: str,
    pattern: str,
    replacement: Replacement,
    name: str,
) -> str:
    compiled = re.compile(pattern)
    matches = list(compiled.finditer(source))
    if len(matches) != 1:
        raise RetractionPatchError(f'{name}: expected one match, got {len(matches)}')
    return compiled.sub(replacement, source)


def _replace_shape(
    source: str, shapes: tuple[tuple[str, Replacement], ...], name: str
) -> str:
    """Patch the first upstream shape that is present; it must match once."""
    for pattern, replacement in shapes:
        if re.search(pattern, source):
            return _replace(source, pattern, replacement, name)
    raise RetractionPatchError(f'{name}: expected one match, got 0')


def _pending_archive(session: str, storage: str) -> str:
    """Queue the archive record of a row that has no session file yet."""
    return (
        f'let _ccEntry={_ARCHIVE}.pending({session},e);if(_ccEntry){{'
        'this.pendingEntries=this.pendingEntries.filter((_ccPending)=>_ccPending.entry.uuid!==e&&_ccPending.entry.originalUuid!==e);'
        f'if({storage}===void 0)this.pendingEntries.push({{entry:_ccEntry,storageV5:{storage}}});'
        'else console.error("ccpatch: V5 disk archival unsupported; retaining memory copy")}'
    )


def _patch_entry_points(source: str) -> tuple[str, re.Match[str], bool]:
    """Archive before the persistence removal and forward continuation removals.

    Return the patched source, the removal entry point, and if that entry point
    takes a session (2.1.337+).
    """
    remove = re.search(
        rf'async function (?P<remove>{_ID})\(e,n\)\{{let r=(?P<flag>{_ID})\(\)&&n!==void 0\?n:void 0;await (?P<writer>{_ID})\(\)\.removeMessageByUuid\(e,r\)\}}',
        source,
    )
    if remove is not None:
        writer = remove['writer']
        session = re.search(
            rf'async function ({_ID})\(e,n\)\{{let r={remove["flag"]}\(\)&&n!==void 0\?n:void 0;if\(!\(await {_ID}\(\)\.sessionMessages\((?P<session>{_ID})\(\),r\)\)\.has\(e\)\)return;await {writer}\(\)\.removeMessageByUuid\(e,r\)\}}',
            source,
        )
        if session is None:
            raise RetractionPatchError('missing continuation removal entry point')
        source = _replace(
            source,
            re.escape(session[0]),
            f'async function {session[1]}(e,n,m,h){{return {remove["remove"]}(e,n,m,h)}}',
            'continuation archive',
        )
        source = _replace(
            source,
            re.escape(remove[0]),
            f'async function {remove["remove"]}(e,n,m,h,s=!0){{'
            f'try{{{_ARCHIVE}.capture({session["session"]}(),m,h)}}catch{{{_SNAPSHOT_FAILED}}}'
            f'let r={remove["flag"]}()&&n!==void 0?n:void 0;'
            f'if(s)await {writer}().removeMessageByUuid(e,r)}}',
            'capture before persistence eviction',
        )
        return source, remove, False

    # 2.1.337 removes inside the writer's turn record and takes an optional session.
    remove = re.search(
        rf'async function (?P<remove>{_ID})\(e,(?P<storage>{_ID}),(?P<session>{_ID})\)\{{'
        rf'(?P<body>let (?P<local>{_ID})=(?P<flag>{_ID})\(\)&&(?P=storage)!==void 0\?(?P=storage):void 0,'
        rf'(?P<sid>{_ID})=(?P=session)\?\?(?P<current>{_ID})\(\),(?P<handle>{_ID})=(?P<writer>{_ID})\(\),'
        rf'\{{drained:(?P<drained>{_ID})\}}=await (?P=handle)\.recordInTurn\((?P=sid),void 0,'
        rf'\(\)=>(?P=handle)\.removeMessageByUuid\(e,(?P=sid),(?P=local)\)\);await (?P=drained)\}})',
        source,
    )
    if remove is None:
        raise RetractionPatchError('missing transcript removal entry point')
    session = re.search(
        rf'async function (?P<continuation>{_ID})\(e,(?P<storage>{_ID})\)\{{let {_ID}={remove["flag"]}\(\)&&(?P=storage)!==void 0\?(?P=storage):void 0,'
        rf'{_ID}={remove["current"]}\(\),{_ID}={remove["writer"]}\(\),\{{drained:(?P<drained>{_ID})\}}=await {_ID}\.recordInTurn\('
        rf'[^;]{{0,240}}?\.has\(e\)\?{_ID}\.removeMessageByUuid\([^;]{{0,120}}?\);await (?P=drained)\}}',
        source,
    )
    if session is None:
        raise RetractionPatchError('missing continuation removal entry point')
    source = _replace(
        source,
        re.escape(session[0]),
        f'async function {session["continuation"]}(e,n,m,h){{return {remove["remove"]}(e,n,void 0,m,h)}}',
        'continuation archive',
    )
    source = _replace(
        source,
        re.escape(remove[0]),
        f'async function {remove["remove"]}(e,{remove["storage"]},{remove["session"]},_ccMessage,_ccRows,_ccRemove=!0){{'
        f'try{{{_ARCHIVE}.capture({remove["session"]}??{remove["current"]}(),_ccMessage,_ccRows)}}catch{{{_SNAPSHOT_FAILED}}}'
        f'if(!_ccRemove)return;{remove["body"]}',
        'capture before persistence eviction',
    )
    return source, remove, True


def _patch_sdk_eviction(source: str, remove: str, takes_session: bool) -> str:
    """Capture SDK evictions while the row is still in the message list."""
    if not takes_session:
        source = _replace(
            source,
            rf'(?P<head>function {_ID}\(\{{conversation:(?P<conversation>{_ID}),messages:(?P<messages>{_ID}),'
            rf'persistSession:(?P<persist>{_ID}),storageV5:(?P<storage>{_ID})\}}\)\{{.{{0,1500}}?)'
            rf'(?P<prefix>function {_ID}\((?P<uuid>{_ID})\)\{{)'
            rf'(?P<search>let {_ID}=(?P=messages)\.findLastIndex\(\((?P<row>{_ID})\)=>(?P=row)\.uuid===(?P=uuid)\);)(?=if\()',
            rf'\g<head>\g<prefix>{remove}(\g<uuid>,\g<storage>,'
            r'\g<messages>.findLast((_ccRow)=>_ccRow.uuid===\g<uuid>)??'
            r'\g<conversation>.findLast((_ccRow)=>_ccRow.uuid===\g<uuid>),'
            r'\g<messages>,\g<persist>);\g<search>',
            'SDK capture before eviction',
        )
        return _replace(
            source,
            rf'({_ID}\("tengu_tombstone_persisted_removal",\{{message_type:{_ID}\({_ID}.type\)\}}\)),{remove}\({_ID},{_ID}\)',
            r'\1',
            'SDK duplicate removal',
        )

    # 2.1.337 removes only rows that reached the writer, in writer call order.
    # Capture every eviction at once, and keep the call order for the removal.
    # A row that did not reach the writer becomes a pending archive record.
    return _replace(
        source,
        rf'(?P<head>function {_ID}\(\{{conversation:(?P<conversation>{_ID}),messages:(?P<messages>{_ID}),'
        rf'persistSession:(?P<persist>{_ID}),storageV5:(?P<storage>{_ID})[,}}].{{0,8000}}?)'
        rf'(?P<prefix>function {_ID}\((?P<uuid>{_ID})\)\{{)'
        rf'(?P<search>let {_ID}=(?P=messages)\.findLastIndex\(\((?P<row>{_ID})\)=>(?P=row)\.uuid===(?P=uuid)\);if\(.{{0,600}}?)'
        rf'if\((?P=persist)\)\{{(?P<metric>{_ID}\("tengu_tombstone_persisted_removal",\{{message_type:{_ID}\({_ID}\.type\)\}}\));'
        rf'let (?P<sid>{_ID})=(?P<current>{_ID})\(\);(?P<order>{_ID})\(async\(\)=>\{{{remove}\((?P=uuid),(?P=storage),(?P=sid)\)'
        rf'\.catch\((?P<report>{_ID})\)\}}\)\}}',
        lambda m: (
            f'{m["head"]}{m["prefix"]}let _ccSession={m["current"]}();'
            f'{remove}({m["uuid"]},{m["storage"]},_ccSession,'
            f'{m["messages"]}.findLast((_ccRow)=>_ccRow?.uuid==={m["uuid"]})??'
            f'{m["conversation"]}.findLast((_ccRow)=>_ccRow?.uuid==={m["uuid"]}),'
            f'{m["messages"]},!1);'
            f'if({m["persist"]}){m["order"]}(async()=>{{{remove}({m["uuid"]},{m["storage"]},_ccSession).catch({m["report"]})}});'
            f'{m["search"]}if({m["persist"]}){{{m["metric"]}}}'
        ),
        'SDK capture before eviction',
    )


def patch_retractions(source: str) -> str:
    """Patch the verified 2.1.274 through 2.1.337 eviction paths."""
    source, remove, takes_session = _patch_entry_points(source)
    absent_session = 'void 0,' if takes_session else ''
    source = _replace_shape(
        source,
        (
            (
                rf'onTombstone:\((?P<msg>{_ID})\)=>\{{if\((?P<apply>{_ID})\(\{{type:"remove-by-uuid",uuid:(?P=msg)\.uuid\}}\),this\.stream\.transcriptRetractedUuids\.delete\((?P=msg)\.uuid\)\)return;(?P<remove>{_ID})\((?P=msg)\.uuid,(?P<storage>{_ID})\)\}}',
                r'onTombstone:(\g<msg>)=>{\g<remove>(\g<msg>.uuid,\g<storage>,\g<msg>,this._requireHost().transcript.getSnapshot());\g<apply>({type:"remove-by-uuid",uuid:\g<msg>.uuid});this.stream.transcriptRetractedUuids.delete(\g<msg>.uuid)}',
            ),
            (
                rf'onTombstone:\((?P<msg>{_ID})\)=>\{{(?P<host>let\{{transcript:(?P<transcript>{_ID}),storageV5:(?P<storage>{_ID})\}}=this\._requireHost\(\);)'
                rf'if\((?P=transcript)\.apply\(\{{type:"remove-by-uuid",uuid:(?P=msg)\.uuid\}}\),this\.stream\.transcriptRetractedUuids\.delete\((?P=msg)\.uuid\)\)return;(?P<remove>{_ID})\((?P=msg)\.uuid,(?P=storage)\)\}}',
                rf'onTombstone:(\g<msg>)=>{{\g<host>\g<remove>(\g<msg>.uuid,\g<storage>,{absent_session}\g<msg>,\g<transcript>.getSnapshot());\g<transcript>.apply({{type:"remove-by-uuid",uuid:\g<msg>.uuid}});this.stream.transcriptRetractedUuids.delete(\g<msg>.uuid)}}',
            ),
        ),
        'UI archive capture',
    )
    source = _replace(
        source,
        rf'for\(let (?P<uuid>{_ID}) of (?P<ids>{_ID})\)(?P<apply>{_ID})\(\{{type:"remove-by-uuid",uuid:(?P=uuid)\}}\),this\.stream\.transcriptRetractedUuids\.add\((?P=uuid)\),(?P<remove>{_ID})\((?P=uuid),(?P<storage>{_ID})\)',
        r'for(let \g<uuid> of \g<ids>){let _ccRows=this._requireHost().transcript.getSnapshot();\g<remove>(\g<uuid>,\g<storage>,_ccRows.find((_ccRow)=>_ccRow.uuid===\g<uuid>),_ccRows);\g<apply>({type:"remove-by-uuid",uuid:\g<uuid>}),this.stream.transcriptRetractedUuids.add(\g<uuid>)}',
        'continuation capture before UI eviction',
    )
    source = _patch_sdk_eviction(source, remove['remove'], takes_session)
    source = _replace_shape(
        source,
        (
            (
                r'async removeMessageByUuid\(e,n\)\{return this\.trackWrite\(async\(\)=>\{let r=this\.sessionFile;if\(r===null\)return;return (?P<invalidate>(?:this\.replaySources\.delete\(r\)|this\.restartReplayIndex\(r,!0\)),this\.queuedToolResults\.clear\(\),)?this\.enqueueRemove\(r,e,n\)\}\)\}',
                'async removeMessageByUuid(e,n){if(this.shouldSkipPersistence())return;'
                'return this.trackWrite(async()=>{let r=this.sessionFile;if(r===null){'
                + _pending_archive('this.store.getSessionId()', 'n')
                + 'return}return \\g<invalidate>this.enqueueRemove(r,e,n)})}',
            ),
            (
                # 2.1.337 resolves the file of the session that owns the row.
                rf'async removeMessageByUuid\(e,(?P<session>{_ID}),(?P<storage>{_ID})\)\{{return this\.trackWrite\(async\(\)=>\{{'
                rf'(?P<file>let (?P<path>{_ID})=(?P=session)===this\.store\.getSessionId\(\)\?this\.sessionFile:await this\.getExistingSessionFile\((?P=session),(?P=storage)\);)'
                rf'if\(!(?P=path)\)return\{{drained:Promise\.resolve\(\)\}};'
                rf'(?P<invalidate>this\.restartReplayIndex\((?P=path),!0\),this\.queuedToolResults\.clear\(\);)'
                rf'let (?P<queued>{_ID})=this\.enqueueRemove\((?P=path),e,(?P=storage)\);',
                lambda m: (
                    f'async removeMessageByUuid(e,{m["session"]},{m["storage"]}){{'
                    'if(this.shouldSkipPersistence())return{drained:Promise.resolve()};'
                    f'return this.trackWrite(async()=>{{{m["file"]}if(!{m["path"]}){{'
                    f'if({m["session"]}===this.store.getSessionId()){{'
                    + _pending_archive(m['session'], m['storage'])
                    + '}return{drained:Promise.resolve()}}'
                    f'{m["invalidate"]}let {m["queued"]}=this.enqueueRemove({m["path"]},e,{m["storage"]},{m["session"]});'
                ),
            ),
        ),
        'pending transcript archive',
    )
    source = _replace_shape(
        source,
        (
            (
                rf'enqueueRemove\((?P<file>{_ID}),(?P<uuid>{_ID}),(?P<storage>{_ID})\)\{{'
                rf'(?P<body>return new Promise\(\((?P<resolve>{_ID})\)=>\{{this\.pushQueueItem\((?P=file),'
                rf'\{{removeUuid:(?P=uuid),resolve:(?P=resolve),storageV5:(?P=storage))\}}',
                r'enqueueRemove(\g<file>,\g<uuid>,\g<storage>,_ccSession=this.store.getSessionId()){\g<body>,ccpatchSessionId:_ccSession}',
            ),
            (
                r'\{removeUuid:n,resolve:s,storageV5:r\}',
                '{removeUuid:n,resolve:s,storageV5:r,ccpatchSessionId:this.store.getSessionId()}',
            ),
        ),
        'queued archive session identity',
    )
    source = _replace(
        source,
        rf'this\.performRemoveByUuid\(e,(?P<entry>{_ID})\.removeUuid,(?P=entry)\.storageV5(?P<rest>(?:,{_ID})?)\)',
        r'this.performRemoveByUuid(e,\g<entry>.removeUuid,\g<entry>.storageV5\g<rest>,\g<entry>.ccpatchSessionId)',
        'queued archive session dispatch',
    )
    signature = (
        rf'async performRemoveByUuid\(e,(?P<uuid>{_ID}),(?P<storage>{_ID})'
        rf'(?P<extra>(?:,{_ID}=!1)?)\)\{{'
    )
    # Since 2.1.301, a diskless launch skips the local rewrite. Do not archive there.
    diskless = re.search(
        rf'{signature}[^{{}}]{{0,200}}?'
        rf'return (?:await )?this\.removeByUuidV5\((?P=storage),{_ID},(?P=uuid)\);if\((?P<guard>{_ID})\(\)\)return;',
        source,
    )

    def archive_conversion(match: re.Match[str]) -> str:
        storage = match['storage']
        local = f'{storage}===void 0' + (
            f'&&!{diskless["guard"]}()' if diskless else ''
        )
        return (
            f'async performRemoveByUuid(e,{match["uuid"]},{storage}{match["extra"]},'
            '_ccSession=this.store.getSessionId()){'
            f'{match["lock"] or ""}let {match["storage_key"]}={storage}!==void 0?{match["key"]}(e):void 0;'
            f'if({local})try{{await __ccpatchRetractionStorage.replace(e,_ccSession,{match["uuid"]});return}}'
            'catch(_ccError){console.error("ccpatch: retraction archive write failed; retaining native purge",_ccError.message)}'
            f'else if({storage}!==void 0)console.error("ccpatch: V5 disk archival unsupported; retaining memory copy");'
        )

    source = _replace(
        source,
        rf'{signature}(?P<lock>using {_ID}=await {_ID}\(e\);)?let (?P<storage_key>{_ID})=(?P=storage)!==void 0\?(?P<key>{_ID})\(e\):void 0;',
        archive_conversion,
        'serialized archive conversion',
    )
    append = re.search(
        rf'async appendEntry\(e,(?P<session>{_ID})=this.store.getSessionId\(\),{_ID},(?P<storage>{_ID})(?:,{_ID})+\)\{{',
        source,
    )
    if append is None:
        raise RetractionPatchError('late write archive conversion: missing appendEntry')
    session = append['session']
    source = _replace(
        source,
        re.escape(append[0]),
        rf'\g<0>if(e.uuid&&{_ARCHIVE}.pending({session},e.uuid))return;if(e.type==={_ARCHIVE}.recordType&&{append["storage"]}!==void 0)return;',
        'late write archive conversion',
    )
    source = _replace(
        source,
        rf'let (?P<rows>{_ID})=await this\.store\.sessionMessages\({session},(?P<storage>{_ID})\),(?P<sidechain>{_ID})=e\.isSidechain',
        rf'let \g<rows>=await this.store.sessionMessages({session},\g<storage>);if(e.uuid&&{_ARCHIVE}.pending({session},e.uuid))return;let \g<sidechain>=e.isSidechain',
        'post-await retraction guard',
    )
    # 2.1.337 computes some policies inline before the table lookup.
    source = _replace(
        source,
        rf'switch\([^{{}};]{{0,300}}?{_ID}\[e.type\]\)\{{',
        rf'if(e.uuid&&{_ARCHIVE}.pending({session},e.uuid))return;\g<0>',
        'resolved session retraction guard',
    )
    source = _replace(
        source,
        rf'var (?P<policy>{_ID})=\{{user:"dedup-transcript",',
        r'var \g<policy>={"ccpatch-retracted":"always",user:"dedup-transcript",',
        'archive local write policy',
    )
    source = _replace(
        source,
        rf'fireMirror\((?P<path>{_ID}),(?P<entries>{_ID})\)\{{for\(let (?P<mirror>{_ID}) of this.mirrors\)',
        rf'fireMirror(\g<path>,\g<entries>){{\g<entries>=\g<entries>.filter((_ccEntry)=>_ccEntry.type!=={_ARCHIVE}.recordType);if(\g<entries>.length===0)return;for(let \g<mirror> of this.mirrors)',
        'archive mirror exclusion',
    )
    resume = re.search(
        rf'if\((?P<transcript>{_ID})\)\{{if\({_ID}\((?P=transcript)\)\)(?P=transcript)=await {_ID}\((?P=transcript),\{{onTranscriptUnreadable:\((?P<error>{_ID})\)=>\{{{_ID}=(?P=error)\}},storageV5:(?P<options>{_ID}).storageV5\}}\);',
        source,
    )
    if resume is None:
        raise RetractionPatchError('missing resolved transcript resume hook')
    key = re.search(
        rf'async performRemoveByUuid\(e,{_ID},{_ID}(?:,{_ID}=!1)?,_ccSession=this.store.getSessionId\(\)\)\{{(?:using {_ID}=await {_ID}\(e\);)?let {_ID}={_ID}!==void 0\?({_ID})\(e\)',
        source,
    )
    assert key is not None
    source = _replace(
        source,
        re.escape(resume[0]),
        resume[0]
        + f'if({resume["transcript"]}.fullPath)try{{await __ccpatchRetractionStorage.restore({resume["transcript"]}.fullPath,{remove["flag"]}()?{resume["options"]}.storageV5:void 0,{key[1]}({resume["transcript"]}.fullPath))}}catch{{console.error("ccpatch: retraction archive restore failed")}}',
        'resume full archive scan',
    )
    anchor = re.search(r'async performRemoveByUuid\(', source)
    assert anchor is not None
    boundary = source.rfind('/* ccpatch-module:', 0, anchor.start())
    insertion = source.find('*/', boundary) + 2 if boundary >= 0 else 0
    native = (
        '\nimport * as __ccpatchRetractionFs from "node:fs/promises";'
        '\nimport {createReadStream as __ccpatchRetractionReadStream,statSync as __ccpatchRetractionStatSync,renameSync as __ccpatchRetractionRenameSync} from "node:fs";'
        '\nimport {createInterface as __ccpatchRetractionReadline} from "node:readline";'
        f'\n{_STORAGE}\n'
        'const __ccpatchRetractionStorage=createRetractionStorage('
        '__ccpatchRetractionFs,__ccpatchRetractionReadStream,'
        f'__ccpatchRetractionReadline,{_ARCHIVE},{{statSync:__ccpatchRetractionStatSync,renameSync:__ccpatchRetractionRenameSync}});\n'
    )
    source = source[:insertion] + native + source[insertion:]
    return register_module_bootstrap(
        source, 'retractions', _RUNTIME + '\nreturn createRetractionArchive();'
    )
