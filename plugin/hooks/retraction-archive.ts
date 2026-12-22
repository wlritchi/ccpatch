import type { EngineInterface, On, TurnCompleteInput } from "claude-code";

/** The name of the transcript row that holds an archive. */
export const ROW_NAME = "ccpatch.retracted";
/** The folder, in the session's folder, that holds one file per archived row. */
export const FOLDER = "ccpatch-retracted";
export const SCHEMA_VERSION = 1;

// `$.fs.read` returns at most 4 MiB in one call.
const CHUNK = 4 * 1024 * 1024;
// A named row holds at most 100000 characters of data.
const DATA_LIMIT = 90_000;
// The most characters of retracted content in the text of the row.
export const TEXT_LIMIT = 20_000;
// The time from the end of a turn to the second check, in milliseconds.
export const RECHECK_MS = 1000;

type Block = { type: string; [key: string]: unknown };

/** A row of the main conversation, as `session.append` stored it. */
export type Captured = {
  uuid: string;
  door: string;
  origin: unknown;
  message: { type: string; role?: string; isMeta?: true; content: readonly unknown[] };
  capturedAt: number;
  // True after one check found the row in the transcript file.
  seen?: true;
};

/** What the mod keeps of one retracted row. */
export type ArchiveRecord = {
  schemaVersion: number;
  sessionId: string;
  originalUuid: string;
  precedingUuid: string | null;
  followingUuid: string | null;
  retractedWith: string[];
  door: string;
  origin: unknown;
  capturedAt: string;
  detectedAt: string;
  message?: Captured["message"];
};

/** The result of one comparison of the watched rows with the transcript file. */
export type Step = {
  // The rows that stock removed, in order.
  retracted: Captured[];
  // The row that the file holds just before each retracted row, or null.
  preceding: (string | null)[];
  // The row that the file holds just after each retracted row, or null.
  following: (string | null)[];
  // The rows to compare again at the next check.
  rows: Captured[];
  // The last row that the file holds and that is no longer watched.
  before: string | undefined;
};

const watch: {
  rows: Captured[];
  before: string | undefined;
  path: string | undefined;
  // The offset in the file at which the next check starts to read.
  offset: number;
  // The size of the file at the last check.
  size: number;
  // Changes when the mod stops watching the rows so far.
  generation: number;
} = { rows: [], before: undefined, path: undefined, offset: 0, size: 0, generation: 0 };
let queue: Promise<void> = Promise.resolve();
let warned = false;

function lineAt(text: string, index: number): string {
  const start = text.lastIndexOf("\n", index) + 1;
  const end = text.indexOf("\n", index);
  return text.slice(start, end === -1 ? text.length : end);
}

/**
 * Return true if `text`, lines of a transcript file, has a row with the uuid
 * `uuid`. A row can name another row's uuid in its own fields, so each match
 * must be the row's own top-level `uuid`.
 */
export function hasRow(text: string, uuid: string): boolean {
  const needle = `"uuid":"${uuid}"`;
  for (let at = text.indexOf(needle); at !== -1; at = text.indexOf(needle, at + 1)) {
    try {
      const row: unknown = JSON.parse(lineAt(text, at));
      if (typeof row === "object" && row !== null && (row as { uuid?: unknown }).uuid === uuid) {
        return true;
      }
    } catch {
      // A line that is still being written does not parse.
    }
  }
  return false;
}

/**
 * Return true if `text` already has an archive of the row `uuid`: a row of
 * this mod, or a record of the `retraction-archive` patch set.
 */
export function hasArchive(text: string, uuid: string): boolean {
  return text.includes(`"originalUuid":"${uuid}"`);
}

/**
 * Compare the watched `rows` with the transcript `text`.
 *
 * A row that the file does not hold, and that a later row of the file
 * follows, was removed. A missing row that no row of the file follows can
 * still be in the write queue, so it stays watched. Stock can remove a row
 * after the turn ends, so a row stays watched until two checks found it.
 */
export function compare(text: string, rows: readonly Captured[], before: string | undefined): Step {
  const present = rows.map((row) => hasRow(text, row.uuid));
  const last = present.lastIndexOf(true);
  const step: Step = { retracted: [], preceding: [], following: [], rows: [], before };
  let previous: string | null = before ?? null;
  let firstKept = -1;
  for (const [i, row] of rows.entries()) {
    const keep = i > last || (present[i] === true && !row.seen);
    if (keep) {
      if (firstKept === -1) firstKept = i;
      step.rows.push(i > last ? row : { ...row, seen: true });
    } else if (!present[i] && !hasArchive(text, row.uuid)) {
      step.retracted.push(row);
      step.preceding.push(previous);
      step.following.push(rows.find((_, j) => j > i && present[j])?.uuid ?? null);
    }
    if (present[i]) previous = row.uuid;
  }
  // `before` is the last row of the file before the rows that stay watched.
  const end = firstKept === -1 ? rows.length : firstKept;
  for (let j = end - 1; j >= 0; j--) {
    if (present[j]) {
      step.before = rows[j]?.uuid;
      break;
    }
  }
  return step;
}

function blockText(block: Block): string {
  switch (block.type) {
    case "text":
      return String(block.text ?? "");
    case "thinking":
      return String(block.thinking ?? "");
    case "redacted_thinking":
      return "(redacted thinking)";
    case "tool_use":
      return `${String(block.name)} ${JSON.stringify(block.input ?? {})}`;
    case "tool_result": {
      const content = block.content;
      if (typeof content === "string") return content;
      if (Array.isArray(content)) return content.map((part) => blockText(part as Block)).join("\n");
      return "";
    }
    default:
      return `(${block.type})`;
  }
}

function blockKind(block: Block): string {
  return block.type === "tool_use" ? "tool call" : block.type.replaceAll("_", " ");
}

/**
 * The text of the archive row. The terminal shows its first line, dim, and
 * all of it in the transcript view (ctrl+o).
 */
export function describe(rows: readonly Captured[], folder: string): string {
  const blocks = rows.flatMap((row) => row.message.content as Block[]);
  const kinds = [...new Set(blocks.map(blockKind))].join(", ");
  const noun = rows.length === 1 ? "row" : "rows";
  const pronoun = rows.length === 1 ? "it" : "them";
  const head = `ccpatch kept ${rows.length} retracted ${noun} (${kinds}); ctrl+o shows ${pronoun}`;
  let body = "";
  for (const row of rows) {
    for (const block of row.message.content as Block[]) {
      body += `\n\n[${blockKind(block)}, ${row.uuid}]\n${blockText(block)}`;
    }
  }
  if (body.length > TEXT_LIMIT) {
    body = `${body.slice(0, TEXT_LIMIT)}\n\n(cut here; the full rows are in ${folder})`;
  }
  return head + body;
}

/** Build the archive records of one step. */
export function buildRecords(step: Step, sessionId: string, now: number): ArchiveRecord[] {
  const uuids = step.retracted.map((row) => row.uuid);
  return step.retracted.map((row, i) => ({
    schemaVersion: SCHEMA_VERSION,
    sessionId,
    originalUuid: row.uuid,
    precedingUuid: step.preceding[i] ?? null,
    followingUuid: step.following[i] ?? null,
    retractedWith: uuids.filter((uuid) => uuid !== row.uuid),
    door: row.door,
    origin: row.origin,
    capturedAt: new Date(row.capturedAt).toISOString(),
    detectedAt: new Date(now).toISOString(),
    message: row.message,
  }));
}

async function readFrom(
  $: EngineInterface,
  path: string,
  start: number,
  size: number,
): Promise<string> {
  let text = "";
  for (let at = start; at < size; at += CHUNK) {
    text += await $.fs.read(path, { offset: at, length: Math.min(CHUNK, size - at) });
  }
  return text;
}

function warn($: EngineInterface, text: string): void {
  if (warned) return;
  warned = true;
  $.ui.toast(`ccpatch retraction archive: ${text}`);
}

async function archive(
  $: EngineInterface,
  path: string,
  step: Step,
  records: readonly ArchiveRecord[],
): Promise<void> {
  const folder = `${path.replace(/\.jsonl$/, "")}/${FOLDER}`;
  // One file for each row. A headless run does not always store the
  // transcript row, and a file has no size limit.
  for (const record of records) {
    const file = `${folder}/${record.originalUuid}.json`;
    try {
      await $.fs.write(file, `${JSON.stringify(record, null, 2)}\n`, { ifVersion: 0 });
    } catch (error) {
      warn($, `cannot write ${file}: ${String(error)}`);
    }
  }
  const text = describe(step.retracted, folder);
  const full = { schemaVersion: SCHEMA_VERSION, folder, records };
  const withoutMessages = {
    ...full,
    messagesInFolder: true,
    records: records.map(({ message: _message, ...rest }) => rest),
  };
  const data = JSON.stringify(full).length <= DATA_LIMIT ? full : withoutMessages;
  try {
    await $.session.append({
      message: {
        type: "system",
        name: "ccpatch.retracted",
        content: [{ type: "text", text }],
        data: data as never,
      },
    });
  } catch {
    // The data has too many values or levels. The files hold the rows.
    await $.session
      .append({
        message: {
          type: "system",
          name: "ccpatch.retracted",
          content: [{ type: "text", text }],
          data: withoutMessages as never,
        },
      })
      .catch((error: unknown) => warn($, `cannot add the transcript row: ${String(error)}`));
  }
}

/**
 * Archive the watched rows that the transcript file lost. A compaction or a
 * session swap during the check makes its result stale, and the check then
 * changes nothing.
 */
async function check($: EngineInterface): Promise<void> {
  const rows = watch.rows.slice();
  const generation = watch.generation;
  if (rows.length === 0) return;
  const { transcriptPath } = await $.session.info();
  if (!transcriptPath) {
    // The session keeps no transcript on this machine.
    forget();
    return;
  }
  if (watch.path !== transcriptPath) {
    watch.path = transcriptPath;
    watch.offset = 0;
    watch.size = 0;
  }
  const stat = await $.fs.stat(transcriptPath).catch(() => undefined);
  if (stat === undefined) return;
  // A rewrite of the file can make it shorter than the offset.
  const start = watch.offset <= stat.size ? watch.offset : 0;
  let text = await readFrom($, transcriptPath, start, stat.size);
  let step = compare(text, rows, watch.before);
  if (step.retracted.length > 0 && start > 0) {
    // The offset is a guess: a rewrite of an earlier row can move later rows
    // before it. Read the whole file before archiving.
    text = (await readFrom($, transcriptPath, 0, start)) + text;
    step = compare(text, rows, watch.before);
  }
  // A compaction or a session swap while the check ran makes its result stale.
  if (watch.generation !== generation) return;
  // Rows appended while the check ran stay watched.
  watch.rows = [...step.rows, ...watch.rows.slice(rows.length)];
  watch.before = step.before;
  // A row that stays watched was usually written after the previous check,
  // so the next read starts at that size. If it was not, the whole-file read
  // above finds it before anything is archived.
  watch.offset = watch.size;
  watch.size = stat.size;
  if (step.retracted.length > 0) {
    await archive(
      $,
      transcriptPath,
      step,
      buildRecords(step, await $.session.id(), await $.clock.now()),
    );
  }
}

/** Stop watching the rows so far, after a compaction or a session swap. */
function forget(): void {
  watch.rows = [];
  watch.before = undefined;
  watch.generation += 1;
}

/** Run a check after the checks that are already running. */
function checkInOrder($: EngineInterface): Promise<void> {
  queue = queue.then(() => check($)).catch((error: unknown) => warn($, String(error)));
  return queue;
}

/**
 * Archive the rows that the main conversation's turn retracted. The caller is
 * the plugin's `turn.complete` hook, after `next(e)`.
 */
export async function archiveAfterTurn($: EngineInterface, e: TurnCompleteInput): Promise<void> {
  if (e.agentId !== undefined) return;
  await checkInOrder($);
  // An interactive session removes retracted rows from the file only after
  // the hooks of `turn.complete` return, so check again a moment later. A
  // headless run waits for that check before it exits.
  $.session.waitUntil(
    $.clock.sleep(RECHECK_MS).then(() => checkInOrder($)),
    { label: "retraction archive" },
  );
}

/**
 * Keep a copy of each row that stock Claude Code removes from the main
 * transcript (a retraction). Stock removes the row from the file in place and
 * keeps no record. The mod copies each row as it is stored, compares the
 * copies with the file when a turn ends, and writes each missing row to a file
 * in the session's folder and to a named row that the model never reads.
 * The plugin's `turn.complete` hook calls `archiveAfterTurn`.
 */
export function registerRetractionArchive(on: On): void {
  on("session.append", async ($, e, next) => {
    const result = await next(e);
    // Stock removes retracted rows only from the main transcript. A subagent's
    // transcript keeps them. `queue` rows are not rows of the conversation.
    // Stock stores a plugin's own user row later, as an attachment with
    // another uuid, so a copy of it would look retracted.
    const message = "message" in result ? result.message : undefined;
    if (
      e.agentId === undefined &&
      e.door !== "queue" &&
      e.origin.kind !== "plugin" &&
      message !== undefined &&
      (message.type === "user" || message.type === "assistant")
    ) {
      const { type, role, isMeta, content } = message;
      watch.rows.push({
        uuid: e.uuid,
        door: e.door,
        origin: e.origin,
        message: { type, ...(role ? { role } : {}), ...(isMeta ? { isMeta } : {}), content },
        capturedAt: await $.clock.now(),
      });
    }
    return result;
  }).catch((_$, e, next) => next(e));

  on("session.compact", async ($, e, next) => {
    if (e.agentId !== undefined || e.trigger === "precompute") return next(e);
    await checkInOrder($);
    const result = await next(e);
    // `/compact` keeps the rows in the file, but stock's transcript compactor
    // rewrites the file without the rows before a compaction boundary. Those
    // rows are not retracted, so stop watching them.
    if (result.skip === undefined) forget();
    return result;
  });

  on("session.end", async ($, e, next) => {
    await checkInOrder($);
    const result = await next(e);
    forget();
    watch.path = undefined;
    return result;
  });
}
