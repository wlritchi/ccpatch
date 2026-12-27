import type { Engine } from "claude-code/testing";
import type { On, TurnCompleteInput } from "claude-code";
import { expect, mock, test } from "claude-code/testing";

import { FOLDER, History, snapshot } from "../hooks/retraction-archive";

const PATH = "/config/projects/p/s1.jsonl";
const FOLDER_PATH = "/config/projects/p/s1/" + FOLDER;

function line(uuid: string, extra: Record<string, unknown> = {}) {
  return (
    JSON.stringify({
      type: "assistant",
      uuid,
      sessionId: "s1",
      message: { role: "assistant", content: [{ type: "text", text: uuid }] },
      ...extra,
    }) + "\n"
  );
}

function world(on: On) {
  const clock = mock.clock(on, { now: 1000000 });
  const session = mock.session(on);
  const w = {
    clock,
    session,
    files: new Map<string, string>(),
    text: "",
    live: new Set<string>(),
    warnings: [] as string[],
    fail: false,
    hosted: false,
    link: false,
    writes: 0,
  };
  on("session.info", () => ({
    value: { transcriptPath: PATH, isHosted: w.hosted, isWorkspaceRemote: false },
  }));
  on("session.id", () => ({ value: "s1" }));
  on("session.messages", (_$, e) => ({
    value:
      e.after && !w.live.has(e.after)
        ? { deny: "gone" }
        : [...w.live].map((uuid) => ({
            uuid,
            role: "assistant" as const,
            text: uuid,
            toolUses: [],
          })),
  }));
  on("fs.exists", (_$, e) => ({ value: e.path === FOLDER_PATH && (w.files.size > 0 || w.link) }));
  on("fs.stat", (_$, e) => {
    const text = e.path === PATH ? w.text : (w.files.get(e.path) ?? "");
    return {
      value: {
        kind: e.path === FOLDER_PATH ? "dir" : "file",
        size: new TextEncoder().encode(text).length,
        mtimeMs: 0,
        isLink: w.link && e.path === FOLDER_PATH,
      },
    };
  });
  on("fs.list", () => ({
    value: [...w.files].map(([path, text]) => ({
      kind: "file" as const,
      name: path.split("/").pop()!,
      size: new TextEncoder().encode(text).length,
      isLink: false,
      mtimeMs: 0,
    })),
  }));
  on("fs.read", (_$, e) => {
    const text = e.path === PATH ? w.text : (w.files.get(e.path) ?? "");
    const start = e.offset ?? 0;
    return {
      value: new TextDecoder().decode(
        new TextEncoder().encode(text).slice(start, start + (e.length ?? text.length)),
      ),
    };
  });
  on("fs.write", (_$, e) => {
    w.writes++;
    if (w.fail) throw new Error("PRIVATE disk error");
    if (e.ifVersion !== 0 || w.files.has(e.path)) return { value: { isSet: false, version: 1 } };
    w.files.set(e.path, e.text);
    return { value: { isSet: true, version: 1 } };
  });
  on("ui.toast", (_$, e) => {
    w.warnings.push(JSON.stringify(e));
    return { value: undefined };
  });
  on("turn.complete", (_$, e) => ({ text: e.answer }));
  on("session.end", (_$, e) => ({ sessionId: e.sessionId }));
  return w;
}
type World = ReturnType<typeof world>;

async function row($: Engine, w: World, uuid: string, extra: Record<string, unknown> = {}) {
  await $.session.append({
    message: {
      type: "assistant",
      role: "assistant",
      content: [{ type: "text", text: "live " + uuid }],
    },
    door: "response",
    origin: { kind: "model", model: "m" },
    uuid,
  });
  w.live.add(uuid);
  w.text += line(uuid, extra);
}

async function complete($: Engine) {
  await $.turn.complete({
    answer: "",
    durationMs: 1,
    isAborted: false,
    turnId: "t1",
    reason: "answer",
  } as TurnCompleteInput);
}

async function end($: Engine) {
  await $.session.end({ sessionId: "s1", reason: "other", resume: { id: "s1" } });
}

test("late final deletion keeps both payloads, disk position and adjacent removals once", async ($, on) => {
  const w = world(on);
  w.text = '{"type":"meta","data":{"uuid":"b"}}\n';
  await row($, w, "a");
  const prefix = w.text;
  await row($, w, "b", {
    timestamp: "yesterday",
    requestId: "request",
    parentUuid: "a",
    toolUseResult: { data: "private" },
  });
  await row($, w, "c", { parentUuid: "b" });
  await complete($);
  await w.clock.advance(6000);
  expect(w.files.size).toBe(0);
  w.text = prefix;
  w.live.delete("b");
  w.live.delete("c");
  await w.clock.advance(2200);
  await w.clock.settle();
  expect(w.files.size).toBe(2);
  const b = JSON.parse(w.files.get(FOLDER_PATH + "/b.json")!);
  expect(b.placement).toEqual({
    index: 1,
    previousUuid: "a",
    nextUuid: "c",
    parentUuid: "a",
    diskIndex: 2,
  });
  expect(b.retractedWith).toEqual(["c"]);
  expect(b.uuid).toBeUndefined();
  expect(b.message).toBeUndefined();
  expect(JSON.parse(b.payloadJson).toolUseResult).toEqual({ data: "private" });
  expect(JSON.parse(b.livePayloadJson).message.content[0].text).toBe("live b");
  expect(b.origin.kind).toBe("model");
  expect(b.archiveId).toBeDefined();
  await complete($);
  await end($);
  expect(w.writes).toBe(2);
  expect(w.session.appended().length).toBe(3);
  await row($, w, "d");
  await complete($);
  w.text = prefix;
  w.live.delete("d");
  await complete($);
  expect(JSON.parse(w.files.get(FOLDER_PATH + "/d.json")!).placement.previousUuid).toBe("c");
  expect(w.writes).toBe(3);
});

test("snapshots are ordered, detached and scoped to a session", () => {
  const state = new History("s1");
  for (const uuid of ["a", "b", "c"]) {
    const message = {
      type: "assistant" as const,
      role: "assistant" as const,
      content: [{ type: "text" as const, text: "live " + uuid }],
    };
    state.append(
      { message, uuid, origin: { kind: "model", model: "m" }, door: "response" },
      message,
      0,
    );
  }
  state.capture(new Set(["c", "b"]), 100);
  state.capture(new Set(["b"]), 200);
  const copy = snapshot("s1", state);
  expect(copy.timeline).toEqual(["a", "b", "c"]);
  expect(copy.revision).toBe(2);
  expect(copy.entries.map((e) => e.originalUuid)).toEqual(["b", "c"]);
  copy.entries[0]!.message.message.content[0].text = "modified";
  expect(snapshot("s1", state).entries[0]?.message.message.content[0].text).toBe("live b");
  expect(snapshot("other", state).entries).toEqual([]);
});

test("end checks the last persisted row without waiting for another turn", async ($, on) => {
  const w = world(on);
  await row($, w, "a");
  await row($, w, "b");
  await complete($);
  w.text = line("a");
  w.live.delete("b");
  await end($);
  expect([...w.files.keys()]).toEqual([FOLDER_PATH + "/b.json"]);
});

test("a live eviction before the writer drains survives a failed save", async ($, on) => {
  const w = world(on);
  await row($, w, "a");
  await row($, w, "b");
  w.text = line("a");
  await complete($);
  w.fail = true;
  w.live.delete("b");
  await complete($);
  expect(w.files.size).toBe(0);
  expect(w.warnings.length).toBe(1);
  expect(JSON.stringify(w.warnings)).not.toContain("PRIVATE");
  w.fail = false;
  await end($);
  expect(w.files.size).toBe(1);
});

test("an explicit retry marker can identify a never persisted row", async ($, on) => {
  const w = world(on);
  await row($, w, "b");
  w.text = line("retry", { type: "user", isMeta: true, retractedMessageUuids: ["b"] });
  await complete($);
  expect(w.files.size).toBe(1);
});

test("normal compaction, pending writes and subagents are not retractions", async ($, on) => {
  const w = world(on);
  on("session.compact", () => ({ messages: [{ role: "user", text: "summary", toolUses: [] }] }));
  await row($, w, "a");
  await complete($);
  await $.session.compact({
    trigger: "manual",
    messages: [{ role: "user", text: "one", toolUses: [] }],
  });
  w.live.clear();
  w.text = line("boundary", { type: "system", subtype: "compact_boundary" });
  await $.session.append({
    message: { type: "assistant", role: "assistant", content: [] },
    door: "response",
    origin: { kind: "model", model: "m" },
    uuid: "sub",
    agentId: "subagent",
  });
  await row($, w, "pending");
  w.text = line("boundary", { type: "system", subtype: "compact_boundary" });
  await complete($);
  await end($);
  expect(w.files.size).toBe(0);
});

test("a pre-AOT archive is restored, not duplicated", async ($, on) => {
  const w = world(on);
  await row($, w, "b");
  await complete($);
  w.text =
    JSON.stringify({
      type: "ccpatch-retracted",
      sessionId: "s1",
      originalUuid: "b",
      schemaVersion: 1,
      archiveId: "old",
      placement: { index: 0 },
      payloadJson: line("b"),
    }) + "\n";
  await complete($);
  expect(w.writes).toBe(0);
});

for (const key of ["hosted", "link"] as const) {
  test("no archive writes through " + key, async ($, on) => {
    const w = world(on);
    w[key] = true;
    await row($, w, "a");
    await row($, w, "b");
    await complete($);
    w.live.delete("b");
    w.text = line("a");
    await complete($);
    expect(w.writes).toBe(0);
  });
}

test("an oversized record keeps UTF-8 intact and restores in order", async ($, on) => {
  const w = world(on);
  await row($, w, "a");
  const large = "🪐".repeat(800000);
  await row($, w, "b", { toolUseResult: large });
  await complete($);
  w.text = line("a");
  w.live.delete("b");
  await end($);
  const file = FOLDER_PATH + "/b.json";
  const manifest = JSON.parse(w.files.get(file)!);
  expect(manifest.type).toBe("ccpatch-retracted-parts");
  const joined = Array.from({ length: manifest.parts }, (_, i) =>
    w.files.get(file + ".part" + String(i).padStart(4, "0")),
  ).join("");
  expect(JSON.parse(JSON.parse(joined).payloadJson).toolUseResult === large).toBe(true);
  await row($, w, "c");
  await complete($);
  w.text = line("a");
  w.live.delete("c");
  await end($);
  expect(JSON.parse(w.files.get(FOLDER_PATH + "/c.json")!).placement.previousUuid).toBe("b");
});

test("a new compact boundary without the manual hook discards earlier watches", async ($, on) => {
  const w = world(on);
  await row($, w, "a");
  await complete($);
  w.text = line("boundary", { type: "system", subtype: "compact_boundary" });
  w.live.clear();
  await complete($);
  await end($);
  expect(w.writes).toBe(0);
});

test("a row from before resume can be removed without a fresh append", async ($, on) => {
  const w = world(on);
  on("session.start", (_$, e) => ({ cwd: e.cwd }));
  w.text = line("a") + line("restored", { parentUuid: "a", toolUseResult: { value: 1 } });
  await $.session.start({ cwd: "/w", isInteractive: false, surface: null });
  w.text = line("a");
  await end($);
  const entry = JSON.parse(w.files.get(FOLDER_PATH + "/restored.json")!);
  expect(entry.placement.diskIndex).toBe(1);
  expect(entry.placement.previousUuid).toBe("a");
  expect(JSON.parse(entry.payloadJson).toolUseResult).toEqual({ value: 1 });
  expect(entry.livePayloadJson).toBeUndefined();
});

test("an existing file is never overwritten or allowed to block a sibling", async ($, on) => {
  const w = world(on);
  await row($, w, "a");
  await row($, w, "b");
  await row($, w, "c");
  await complete($);
  w.files.set(FOLDER_PATH + "/b.json", "invalid");
  w.text = line("a");
  w.live.delete("b");
  w.live.delete("c");
  await end($);
  expect(w.files.get(FOLDER_PATH + "/b.json")).toBe("invalid");
  expect(JSON.parse(w.files.get(FOLDER_PATH + "/c.json")!).originalUuid).toBe("c");
  expect(w.warnings.length).toBe(1);
});
