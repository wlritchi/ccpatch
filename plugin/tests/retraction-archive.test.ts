import type { Engine } from "claude-code/testing";
import type { On, SessionAppendInput, TurnCompleteInput } from "claude-code";
import { describe, expect, mock, test } from "claude-code/testing";

import type { Captured } from "../hooks/retraction-archive";
import { FOLDER, RECHECK_MS, ROW_NAME, compare, hasRow } from "../hooks/retraction-archive";

const TRANSCRIPT = "/config/projects/p/s1.jsonl";
const ARCHIVE = `/config/projects/p/s1/${FOLDER}`;

function line(row: Record<string, unknown>): string {
  return `${JSON.stringify(row)}\n`;
}

function captured(uuid: string, seen = false): Captured {
  return {
    uuid,
    door: "response",
    origin: { kind: "model", model: "m" },
    message: { type: "assistant", role: "assistant", content: [{ type: "text", text: uuid }] },
    capturedAt: 0,
    ...(seen ? { seen: true as const } : {}),
  };
}

describe("compare", () => {
  test("a row is found only by its own uuid", () => {
    const text = line({ uuid: "b", parentUuid: "a" }) + line({ type: "x", data: { uuid: "c" } });
    expect(hasRow(text, "b")).toBe(true);
    expect(hasRow(text, "a")).toBe(false);
    expect(hasRow(text, "c")).toBe(false);
  });

  test("a missing row that a later row follows is retracted", () => {
    const text = line({ uuid: "a" }) + line({ uuid: "c" });
    const step = compare(text, [captured("a"), captured("b"), captured("c"), captured("d")], "z");
    expect(step.retracted.map((row) => row.uuid)).toEqual(["b"]);
    expect(step.preceding).toEqual(["a"]);
    expect(step.following).toEqual(["c"]);
    // Rows found once and rows not yet written stay watched.
    expect(step.rows.map((row) => [row.uuid, row.seen ?? false])).toEqual([
      ["a", true],
      ["c", true],
      ["d", false],
    ]);
    expect(step.before).toBe("z");
  });

  test("a row found twice is no longer watched", () => {
    const text = line({ uuid: "a" }) + line({ uuid: "c" });
    const step = compare(
      text,
      [captured("a", true), captured("b", true), captured("c")],
      undefined,
    );
    expect(step.retracted.map((row) => row.uuid)).toEqual(["b"]);
    expect(step.rows.map((row) => row.uuid)).toEqual(["c"]);
    expect(step.before).toBe("a");
  });

  test("a row that the file already archives is not archived again", () => {
    const text = line({ type: "ccpatch-retracted", originalUuid: "b" }) + line({ uuid: "c" });
    const step = compare(text, [captured("b"), captured("c")], undefined);
    expect(step.retracted).toEqual([]);
  });
});

type World = {
  text: string;
  files: Map<string, string>;
  appends: () => readonly SessionAppendInput[];
};

// An engine with one transcript file in memory.
function world(on: On): World {
  const w: World = { text: "", files: new Map(), appends: () => [] };
  const session = mock.session(on);
  w.appends = () => session.appended().filter((row) => row.door === "note");
  on("session.info", () => ({ value: { transcriptPath: TRANSCRIPT } }));
  on("session.id", () => ({ value: "s1" }));
  on("fs.stat", (_$, e) => {
    if (e.path !== TRANSCRIPT) throw new Error(`${e.path}: ENOENT`);
    return { value: { kind: "file", size: w.text.length, mtimeMs: 0, isLink: false, version: 1 } };
  });
  on("fs.read", (_$, e) => {
    if (e.path !== TRANSCRIPT) throw new Error(`unexpected read of ${e.path}`);
    const start = e.offset ?? 0;
    return { value: w.text.slice(start, start + (e.length ?? w.text.length)) };
  });
  on("fs.write", (_$, e) => {
    if (e.ifVersion === 0 && w.files.has(e.path)) return { value: { isSet: false, version: 1 } };
    w.files.set(e.path, e.text);
    return { value: { isSet: true, version: 1 } };
  });
  on("ui.toast", () => ({ value: undefined }));
  on("turn.complete", (_$, e) => ({ text: e.answer }));
  return w;
}

// Append a row as the engine does, and write it to the transcript file.
async function row(
  $: Engine,
  w: World,
  uuid: string,
  text: string,
  isWritten = true,
): Promise<void> {
  await $.session.append({
    message: { type: "assistant", role: "assistant", content: [{ type: "text", text }] },
    door: "response",
    origin: { kind: "model", model: "m" },
    uuid,
  });
  if (isWritten)
    w.text += line({ type: "assistant", uuid, message: { content: [{ type: "text", text }] } });
}

function turnEnd(): TurnCompleteInput {
  return {
    answer: "",
    durationMs: 1,
    isAborted: false,
    turnId: "t1",
    reason: "answer",
  } as TurnCompleteInput;
}

function remove(w: World, uuid: string): void {
  w.text = w.text
    .split("\n")
    .filter((entry) => !entry.includes(`"uuid":"${uuid}"`))
    .join("\n");
}

test("a row that stock removes is archived in a file and a row", async ($, on) => {
  const w = world(on);
  const clock = mock.clock(on, { now: 1_000_000 });
  await row($, w, "u1", "kept");
  await row($, w, "u2", "RETRACTED");
  await row($, w, "u3", "retry");
  remove(w, "u2");
  await $.turn.complete(turnEnd());
  await clock.settle();

  const file = w.files.get(`${ARCHIVE}/u2.json`);
  expect(file).toBeDefined();
  const record = JSON.parse(file ?? "{}");
  expect(record.originalUuid).toBe("u2");
  expect(record.precedingUuid).toBe("u1");
  expect(record.followingUuid).toBe("u3");
  expect(record.message.content).toEqual([{ type: "text", text: "RETRACTED" }]);
  expect([...w.files.keys()]).toEqual([`${ARCHIVE}/u2.json`]);

  const appends = w.appends();
  expect(appends.length).toBe(1);
  const archived = appends[0]?.message;
  expect(archived?.type).toBe("system");
  expect(archived?.name).toBe(ROW_NAME);
  expect(JSON.stringify(archived?.content)).toContain("RETRACTED");
});

test("a row that stock removes after the turn ends is archived by the second check", async ($, on) => {
  const w = world(on);
  const clock = mock.clock(on, { now: 1_000_000 });
  await row($, w, "u1", "kept");
  await row($, w, "u2", "RETRACTED");
  await row($, w, "u3", "retry");
  await $.turn.complete(turnEnd());
  remove(w, "u2");
  await clock.advance(RECHECK_MS);
  await clock.settle();
  expect(w.files.has(`${ARCHIVE}/u2.json`)).toBe(true);
});

test("normal turns archive nothing", async ($, on) => {
  const w = world(on);
  const clock = mock.clock(on, { now: 1_000_000 });
  await row($, w, "u1", "one");
  await row($, w, "u2", "two");
  await $.turn.complete(turnEnd());
  await clock.advance(RECHECK_MS);
  await row($, w, "u3", "three");
  await $.turn.complete(turnEnd());
  await clock.advance(RECHECK_MS);
  await clock.settle();
  expect(w.files.size).toBe(0);
  expect(w.appends()).toEqual([]);
});

test("rows that a compaction removes are not archived", async ($, on) => {
  const w = world(on);
  const clock = mock.clock(on, { now: 1_000_000 });
  on("session.compact", () => ({ messages: [{ role: "user", text: "summary", toolUses: [] }] }));
  await row($, w, "u1", "one");
  await row($, w, "u2", "two");
  await $.session.compact({
    trigger: "manual",
    messages: [{ role: "user", text: "one", toolUses: [] }],
  });
  // The compaction rewrote the file without the rows before it.
  w.text = line({ type: "system", subtype: "compact_boundary", uuid: "b1" });
  await row($, w, "u3", "three");
  await $.turn.complete(turnEnd());
  await clock.advance(RECHECK_MS);
  await clock.settle();
  expect(w.files.size).toBe(0);
});

test("subagent rows are not watched", async ($, on) => {
  const w = world(on);
  const clock = mock.clock(on, { now: 1_000_000 });
  await $.session.append({
    message: { type: "assistant", role: "assistant", content: [{ type: "text", text: "sub" }] },
    door: "response",
    origin: { kind: "model", model: "m" },
    uuid: "a1",
    agentId: "agent-1",
  });
  await row($, w, "u1", "main");
  await $.turn.complete(turnEnd());
  await clock.advance(RECHECK_MS);
  await clock.settle();
  expect(w.files.size).toBe(0);
});
