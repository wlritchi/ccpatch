import type {
  EngineInterface,
  On,
  SessionAppendInput,
  SessionAppendMessage,
  Timer,
  TurnCompleteInput,
  TurnStepStopChunk,
} from "claude-code";

export const FOLDER = "ccpatch-retracted";
const RECORD = "ccpatch-retracted";
const CHUNK = 3 * 1024 * 1024;
const SAFE = /^[a-zA-Z0-9_-]+$/;
type Row = Record<string, unknown> & { uuid: string; type: string };

type Candidate = {
  live: Row;
  door?: string;
  origin?: unknown;
  capturedAt?: string;
  disk?: { row: Row; index: number };
  visible?: boolean;
  step?: { stopReason: string | null; usage: unknown };
};

type Entry = {
  type: typeof RECORD;
  schemaVersion: 1;
  sessionId: string;
  originalUuid: string;
  archiveId: string;
  retractedAt: string;
  reason: string;
  placement: {
    index: number;
    previousUuid: string | null;
    nextUuid: string | null;
    parentUuid: string | null;
    diskIndex?: number;
  };
  payloadJson: string;
  livePayloadJson?: string;
  door?: string;
  origin?: unknown;
  capturedAt?: string;
  step?: Candidate["step"];
  retractedWith?: string[];
  source?: "transcript" | "session.append";
};

function parse(text: string): Row | undefined {
  try {
    const row = JSON.parse(text);
    return row && typeof row === "object" ? row : undefined;
  } catch {
    return undefined;
  }
}

function decode(row: Row | undefined, id: string): Entry | undefined {
  if (
    row?.type !== RECORD ||
    row.schemaVersion !== 1 ||
    row.sessionId !== id ||
    typeof row.originalUuid !== "string" ||
    typeof row.payloadJson !== "string" ||
    parse(row.payloadJson)?.uuid !== row.originalUuid ||
    (row.livePayloadJson !== undefined &&
      (typeof row.livePayloadJson !== "string" ||
        parse(row.livePayloadJson)?.uuid !== row.originalUuid))
  )
    return;
  return row as unknown as Entry;
}

// Only complete lines count. On a byte boundary, re-read the last incomplete
// code point instead of silently replacing part of someone's message.
async function read($: EngineInterface, path: string, offset: number, end: number) {
  let text = "";
  while (offset < end) {
    const length = Math.min(end - offset, CHUNK);
    let piece = await $.fs.read(path, { offset, length });
    if (length === CHUNK && piece.endsWith("\ufffd")) piece = piece.slice(0, -1);
    if (!piece) throw new Error("short read");
    text += piece;
    offset += new TextEncoder().encode(piece).length;
  }
  return text;
}

export class History {
  timeline: string[] = [];
  ids = new Set<string>();
  candidates = new Map<string, Candidate>();
  entries = new Map<string, Entry>();
  unsaved = new Set<string>();
  revision = 0;
  path = "";
  offset = 0;
  lines = 0;
  tail = "";
  version?: number;
  boundary?: string;
  restored = false;
  timer?: Timer;
  warned = false;
  step = new Set<string>();

  constructor(readonly id: string) {}

  observe(uuid: string) {
    if (this.ids.has(uuid)) return;
    this.ids.add(uuid);
    this.timeline.push(uuid);
  }

  append(e: SessionAppendInput, message: SessionAppendMessage, now: number) {
    this.observe(e.uuid);
    if (message.type !== "user" && message.type !== "assistant") return;
    if (this.candidates.has(e.uuid) || this.entries.has(e.uuid)) return;
    const { type, isMeta, ...body } = message;
    this.candidates.set(e.uuid, {
      live: { uuid: e.uuid, type, ...(isMeta ? { isMeta } : {}), message: body },
      door: e.door,
      origin: e.origin,
      capturedAt: new Date(now).toISOString(),
    });
    if (type === "assistant") this.step.add(e.uuid);
  }

  restore(entry: Entry) {
    if (!this.entries.has(entry.originalUuid)) this.revision++;
    this.entries.set(entry.originalUuid, entry);
    this.unsaved.delete(entry.originalUuid);
    this.candidates.delete(entry.originalUuid);
  }

  capture(removed: Set<string>, now: number) {
    const group = this.timeline.filter((id) => removed.has(id) && this.candidates.has(id));
    for (const id of group) {
      const c = this.candidates.get(id)!;
      const index = this.timeline.indexOf(id);
      const row = c.disk?.row;
      const payloadJson = JSON.stringify(row ?? c.live);
      // The hook exposes blocks but omits most native fields. Keep the
      // complete record in the decoded snapshot, replacing only live fields.
      const livePayloadJson = JSON.stringify(
        row
          ? {
              ...row,
              ...c.live,
              message: { ...(row.message as object), ...(c.live.message as object) },
            }
          : c.live,
      );
      const entry: Entry = {
        type: RECORD,
        schemaVersion: 1,
        sessionId: this.id,
        originalUuid: id,
        archiveId: crypto.randomUUID(),
        retractedAt: new Date(now).toISOString(),
        reason: "tombstone",
        placement: {
          index,
          previousUuid: this.timeline[index - 1] ?? null,
          nextUuid: this.timeline[index + 1] ?? null,
          parentUuid: typeof row?.parentUuid === "string" ? row.parentUuid : null,
          diskIndex: c.disk?.index,
        },
        source: row ? "transcript" : "session.append",
        payloadJson,
        livePayloadJson: livePayloadJson !== payloadJson ? livePayloadJson : undefined,
        door: c.door,
        origin: c.origin,
        capturedAt: c.capturedAt,
        step: c.step,
        retractedWith: group.filter((other) => other !== id),
      };
      this.restore(entry);
      this.unsaved.add(id);
    }
  }
}

async function archiveFolder($: EngineInterface, state: History) {
  const base = state.path.slice(0, -".jsonl".length);
  for (const dir of [base, base + "/" + FOLDER]) {
    if (await $.fs.exists(dir)) {
      const stat = await $.fs.stat(dir);
      if (stat.isLink || stat.kind !== "dir") throw new Error("unsafe directory");
    }
  }
  return base + "/" + FOLDER;
}

// The host limits every write to 4 MiB. Commit a small manifest last
// for oversized records. Never use paths supplied by a manifest.
async function writeEntry($: EngineInterface, path: string, entry: Entry) {
  let text = JSON.stringify(entry) + "\n";
  if (new TextEncoder().encode(text).length > CHUNK) {
    let parts = 0;
    for (let start = 0; start < text.length; ) {
      let end = Math.min(start + CHUNK / 3, text.length);
      if (/[\ud800-\udbff]/.test(text[end - 1]!)) end--;
      const piece = text.slice(start, end);
      const file = path + ".part" + String(parts++).padStart(4, "0");
      const result = await $.fs.write(file, piece, { ifVersion: 0 });
      if (!result.isSet) {
        const stat = await $.fs.stat(file);
        if (stat.isLink || stat.kind !== "file" || (await read($, file, 0, stat.size)) !== piece)
          throw new Error("conflict");
      }
      start = end;
    }
    text = JSON.stringify({ type: "ccpatch-retracted-parts", parts }) + "\n";
  }
  return $.fs.write(path, text, { ifVersion: 0 });
}

async function readEntry($: EngineInterface, path: string, size: number, id: string) {
  const row = parse(await read($, path, 0, size));
  if (row?.type !== "ccpatch-retracted-parts") return decode(row, id);
  const count = row.parts;
  if (typeof count !== "number" || !Number.isSafeInteger(count) || count < 1 || count > 9999)
    return;
  let text = "";
  for (let i = 0; i < count; i++) {
    const file = path + ".part" + String(i).padStart(4, "0");
    const stat = await $.fs.stat(file);
    if (stat.isLink || stat.kind !== "file" || stat.size > CHUNK) return;
    text += await read($, file, 0, stat.size);
  }
  return decode(parse(text), id);
}

async function resume($: EngineInterface, state: History) {
  const folder = await archiveFolder($, state);
  const files = (await $.fs.exists(folder)) ? await $.fs.list(folder) : [];
  for (const file of files) {
    if (file.kind !== "file" || file.isLink || !/^[a-zA-Z0-9_-]+\.json$/.test(file.name)) continue;
    const entry = await readEntry($, folder + "/" + file.name, file.size, state.id).catch(
      () => undefined,
    );
    if (entry?.placement && file.name === entry.originalUuid + ".json") state.restore(entry);
  }
  // A removed row is no longer in the file. Insert adjacent removals in
  // their original order, also when the next turn starts after a resume.
  const missing = [...state.entries.values()].filter((e) => !state.ids.has(e.originalUuid));
  for (const e of missing.sort((a, b) => a.placement.index - b.placement.index)) {
    const p = e.placement;
    const before = p.nextUuid ? state.timeline.indexOf(p.nextUuid) : -1;
    const after = p.previousUuid ? state.timeline.indexOf(p.previousUuid) : -1;
    const at = after >= 0 ? after + 1 : before >= 0 ? before : p.index;
    state.timeline.splice(at, 0, e.originalUuid);
    state.ids.add(e.originalUuid);
  }
  state.restored = true;
}

// Reuse only a prefix ending at the same line. A purge can move the
// cursor backwards even if later appends made the file longer.
async function scan($: EngineInterface, state: History, removed: Set<string>) {
  if (!state.path) return;
  const stat = await $.fs.stat(state.path).catch(() => undefined);
  if (!stat || stat.kind !== "file" || stat.isLink || !stat.size) return;
  if (stat.version !== undefined && stat.version === state.version && stat.size === state.offset) {
    if (!state.restored) await resume($, state);
    return;
  }
  const extra = new TextEncoder().encode(state.tail).length;
  const extending =
    state.offset > 0 &&
    stat.size > state.offset &&
    (await read($, state.path, state.offset - extra, state.offset)) === state.tail;
  const from = extending ? state.offset : 0;
  const text = await read($, state.path, from, stat.size);
  if (!text.endsWith("\n")) return;
  // Do not infer deletions from a mixture of two versions of a file.
  if (!extending && state.offset) {
    const after = await $.fs.stat(state.path);
    if (after.size !== stat.size || after.version !== stat.version) return;
  }
  const present = new Set<string>();
  const previousBoundary = state.boundary;
  let index = extending ? state.lines : 0;
  const ordered: string[] = [];
  for (const line of text.slice(0, -1).split("\n")) {
    const row = parse(line);
    const diskIndex = index++;
    if (!row) {
      if (line.trim()) throw new Error("incomplete transcript");
      continue;
    }
    if (row.sessionId !== undefined && row.sessionId !== state.id) continue;
    const archived = decode(row, state.id);
    if (archived) {
      state.restore(archived);
      ordered.push(archived.originalUuid);
      continue;
    }
    if (
      !["user", "assistant", "attachment", "system"].includes(row.type) ||
      typeof row.uuid !== "string" ||
      row.isSidechain
    )
      continue;
    if (row.type === "system" && row.subtype === "compact_boundary") state.boundary = row.uuid;
    ordered.push(row.uuid);
    present.add(row.uuid);
    const c = state.candidates.get(row.uuid);
    if (c && row.type === c.live.type) {
      c.disk = { row, index: diskIndex };
    } else if (
      !state.offset &&
      !c &&
      row.sessionId === state.id &&
      !state.entries.has(row.uuid) &&
      (row.type === "assistant" || row.type === "user")
    ) {
      // Resume does not replay session.append. Only the persisted record
      // exists for a later removal of a row from the previous process.
      state.candidates.set(row.uuid, { live: { ...row }, disk: { row, index: diskIndex } });
    }
    if (
      ((row.type === "user" && row.isMeta) ||
        (row.type === "system" && row.subtype === "model_refusal_fallback")) &&
      Array.isArray(row.retractedMessageUuids)
    ) {
      for (const id of row.retractedMessageUuids) if (typeof id === "string") removed.add(id);
    }
  }
  // A rewritten prefix before a new boundary is normal compaction.
  // Forget those candidates before checking the live range as well.
  if (state.boundary && previousBoundary !== state.boundary) {
    const kept = new Set(ordered.slice(ordered.lastIndexOf(state.boundary) + 1));
    for (const [id, c] of state.candidates) {
      if (c.disk && !kept.has(id) && !removed.has(id)) state.candidates.delete(id);
    }
  }
  if (!state.offset) {
    state.timeline = [...new Set([...ordered, ...state.timeline])];
    state.ids = new Set(state.timeline);
  } else {
    for (const id of ordered) state.observe(id);
    if (!extending) {
      for (const [id, c] of state.candidates) {
        if (!c.disk || present.has(id)) continue;
        removed.add(id);
      }
    }
  }
  state.offset = stat.size;
  state.version = stat.version;
  state.lines = index;
  state.tail = text.slice(-512).replace(/^[\udc00-\udfff]/, "");
  if (!state.restored) await resume($, state);
}

async function save($: EngineInterface, state: History) {
  if (!state.path || !state.unsaved.size) return;
  const transcript = await $.fs.stat(state.path);
  if (transcript.kind !== "file" || transcript.isLink || transcript.size === 0) return;
  const folder = await archiveFolder($, state);
  for (const id of state.unsaved) {
    try {
      if (!SAFE.test(id)) throw new Error("invalid row ID");
      const file = folder + "/" + id + ".json";
      const { isSet } = await writeEntry($, file, state.entries.get(id)!);
      if (!isSet) {
        const stat = await $.fs.stat(file);
        if (stat.kind !== "file" || stat.isLink) throw new Error("unsafe file");
        const existing = await readEntry($, file, stat.size, state.id);
        if (existing?.originalUuid !== id) throw new Error("conflict");
        state.restore(existing);
      }
      state.unsaved.delete(id);
    } catch {
      // A conflicting or unwritable record must not block its neighbours.
      warn($, state);
    }
  }
}

async function active($: EngineInterface, state: History, removed: Set<string>) {
  const rows = await $.session.messages({ last: 128 }).catch(() => undefined);
  if (!rows || "deny" in rows) return;
  const visible = new Set(rows.map((row) => row.uuid));
  for (const row of rows) {
    const c = row.uuid ? state.candidates.get(row.uuid) : undefined;
    if (!c?.door) continue;
    c.visible = true;
    const result = row.toolResults?.[0]?.result;
    if (row.toolResults?.length === 1 && result !== undefined) c.live.toolUseResult = result;
  }
  // Only a previously observed row can disappear. A short range, a
  // filtered thinking block or an append still in flight proves nothing.
  for (const [id, c] of state.candidates) {
    if (!c.visible || visible.has(id) || removed.has(id)) continue;
    const after = await $.session.messages({ after: id }).catch(() => undefined);
    if (after && "deny" in after) removed.add(id);
    else c.visible = false;
  }
}

async function check($: EngineInterface, state: History, live: boolean, flush = false) {
  const removed = new Set<string>();

  try {
    await scan($, state, removed);
    // In print mode the SDK enqueues the finalized message when it
    // consumes stop. Hold the step open only on possible retry paths.
    if (state.path && flush) {
      for (const delay of [25, 50, 100, 200]) {
        if (
          ![...state.step].some((id) => state.candidates.has(id) && !state.candidates.get(id)?.disk)
        )
          break;
        await $.clock.sleep(delay);
        await scan($, state, removed);
      }
    }
  } catch {
    warn($, state);
  }
  if (live && state.candidates.size) await active($, state, removed);
  if (removed.size) state.capture(removed, await $.clock.now());
  await save($, state);
}

function warn($: EngineInterface, state: History) {
  if (state.warned) return;
  state.warned = true;
  try {
    $.ui.toast(
      "ccpatch could not read or save retraction history. Copies may exist only in memory.",
    );
  } catch {
    // Session shutdown may already have unbound the UI.
  }
}

let history: History | undefined;
let queue = Promise.resolve();

export function snapshot(sessionId: string, source = history) {
  const state = source?.id === sessionId ? source : undefined;
  const entries = [];
  for (const id of state?.timeline ?? []) {
    const entry = state?.entries.get(id);
    if (entry)
      entries.push({
        ...structuredClone(entry),
        message: JSON.parse(entry.livePayloadJson ?? entry.payloadJson),
      });
  }
  return {
    revision: state?.revision ?? 0,
    timeline: state?.timeline.slice() ?? [],
    entries,
  };
}

function inOrder($: EngineInterface, fn: (state: History) => Promise<void>) {
  queue = queue
    .then(async () => {
      const id = await $.session.id();
      if (history?.id !== id) {
        history?.timer?.cancel();
        history = new History(id);
      }
      if (!history.path) {
        const info = await $.session.info().catch(() => undefined);
        if (
          info?.isHosted === false &&
          info.isWorkspaceRemote === false &&
          SAFE.test(id) &&
          /\/projects\/[^/]+\/[^/]+\.jsonl$/.test(info.transcriptPath) &&
          info.transcriptPath.endsWith("/" + id + ".jsonl")
        )
          history.path = info.transcriptPath;
      }
      await fn(history);
    })
    .catch(() => {
      if (history) warn($, history);
    });
  return queue;
}

function archiveAfterStep($: EngineInterface, stop?: TurnStepStopChunk) {
  return inOrder($, async (state) => {
    let tool = false;
    for (const id of state.step) {
      const c = state.candidates.get(id);
      if (!c) continue;
      if (stop) c.step = { stopReason: stop.stopReason, usage: stop.usage };
      const body = c.live.message as SessionAppendMessage;
      if (body.content.some((b) => b.type === "tool_use")) tool = true;
    }
    const retry =
      !stop ||
      stop.stopReason === "refusal" ||
      stop.stopReason === "max_tokens" ||
      (stop.stopReason === "tool_use" && !tool);
    await check($, state, true, retry);
    state.step.clear();
  });
}

export async function archiveAfterTurn($: EngineInterface, e: TurnCompleteInput) {
  if (e.agentId !== undefined || !history) return;
  await inOrder($, async (state) => {
    await check($, state, true);
    if (!state.timer && state.path && state.candidates.size) {
      state.timer = $.clock.every(2000, () => {
        if (history === state) void inOrder($, (s) => check($, s, false));
      });
    }
  });
}

export function registerRetractionArchive(on: On): void {
  // A matcher keeps these observers independent of the thinking and
  // compact_session hooks on the same events.
  on("session.start", { cwd: /./ }, async ($, e, next) => {
    const result = await next(e);
    await inOrder($, (state) => check($, state, false));
    return result;
  });

  on("turn.step", { turnId: /./ }, async function* ($, e, next) {
    let stop: TurnStepStopChunk | undefined;
    try {
      for await (const chunk of next(e)) {
        if (chunk.kind === "stop") stop = chunk;
        yield chunk;
      }
    } finally {
      if (e.agentId === undefined) await archiveAfterStep($, stop);
    }
  });

  on("session.append", async ($, e, next) => {
    if (e.agentId !== undefined || e.door === "queue" || e.origin.kind === "plugin") return next(e);
    if (history && e.door === "note" && e.origin.kind === "engine")
      await inOrder($, (s) => check($, s, true));
    const result = await next(e);
    if (result.message)
      await inOrder($, async (state) => {
        state.append(e, result.message, await $.clock.now());
      });
    return result;
  }).catch((_$, e, next) => next(e));

  on("session.load", async ($, e, next) => {
    const result = await next(e);
    // A rewind can discard a suffix of live rows without a tombstone.
    if (result.id && e.messages && history?.id === result.id) {
      history.candidates.clear();
      history.step.clear();
    }
    return result;
  });

  on("session.compact", async ($, e, next) => {
    if (e.agentId !== undefined || e.trigger === "precompute") return next(e);
    if (history) await inOrder($, (s) => check($, s, true));
    const result = await next(e);
    if (history && result.skip === undefined) {
      history.candidates.clear();
      history.step.clear();
    }
    return result;
  });
  on("session.end", async ($, e, next) => {
    const state = history;
    state?.timer?.cancel();
    if (state && state.id === e.sessionId) {
      const live = e.reason !== "clear" && e.reason !== "resume";
      queue = queue.then(() => check($, state, live)).catch(() => warn($, state));
      await queue;
    }
    history = undefined;
    return next(e);
  });
}
