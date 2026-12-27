import type { Engine } from "claude-code/testing";
import type { On, TurnCompleteInput } from "claude-code";
import { expect, mock, test } from "claude-code/testing";

import { COOLDOWN_MS, SCHEDULED } from "../hooks/compact-session";

const TOOL = "mcp__ccpatch__compact_session";
const WINDOW = "CLAUDE_CODE_AUTO_COMPACT_WINDOW";
const PERCENT = "CLAUDE_AUTOCOMPACT_PCT_OVERRIDE";

async function start($: Engine, on: On, interactive = true) {
  const clock = mock.clock(on, { now: 1_000_000 });
  const env: Record<string, string | undefined> = {};
  const prompts: string[] = [];
  const registered: string[] = [];
  const toasts: string[] = [];
  on("session.start", (_$, e) => ({ cwd: e.cwd }));
  on("tool.register", (_$, e) => {
    registered.push(e.name);
    expect(e.isDeferred).toBe(false);
    return { value: { tool: TOOL } };
  });
  on("env.get", (_$, e) => ({ value: env[e.name] }));
  on("env.set", (_$, e) => {
    env[e.name] = e.value;
    return { value: {} };
  });
  on("classic.PostToolBatch", () => ({}));
  on("prompt.submit", (_$, e) => {
    prompts.push(e.text);
    return { text: e.text };
  });
  on("turn.complete", (_$, e) => ({ text: e.answer }));
  on("ui.toast", (_$, e) => {
    toasts.push(String(e));
    return { value: undefined };
  });
  await $.session.start({
    cwd: "/w",
    surface: interactive ? "terminal" : null,
    isInteractive: interactive,
  });
  expect(registered).toEqual(["compact_session"]);
  return { clock, env, prompts, toasts };
}

function call($: Engine, id = "compact") {
  return $.tool.call({ tool: TOOL, tool_use_id: id, input: {} });
}

function batch($: Engine, id = "compact", agent_id?: string) {
  return $.classic.PostToolBatch({
    agent_id,
    context_window: { context_window_size: 200000 },
    tool_calls: [{ tool_name: TOOL, tool_input: {}, tool_use_id: id }],
  });
}

function complete($: Engine, aborted = false) {
  return $.turn.complete({
    answer: "",
    durationMs: 1,
    turnId: "t1",
    isAborted: aborted,
    reason: aborted ? "aborted" : "completed",
  } as TurnCompleteInput);
}

for (const interactive of [true, false]) {
  test(`one check after the matching batch in ${interactive ? "interactive" : "print"} mode`, async ($, on) => {
    const seen: string[] = [];
    on("session.compact", () => {
      seen.push(JSON.stringify(env));
      return { messages: [{ role: "user", text: "summary", toolUses: [] }] };
    });
    const { clock, env, prompts } = await start($, on, interactive);
    env[WINDOW] = "150000";
    env[PERCENT] = "70";
    expect(await call($)).toEqual({ result: SCHEDULED });
    await batch($, "other");
    await batch($, "compact", "a1");
    expect(env[WINDOW]).toBe("150000");
    expect(env[PERCENT]).toBe("70");
    await batch($);
    expect(env[WINDOW]).toBe("200000");
    expect(Number(env[PERCENT])).toBeLessThan(0.001);
    await $.session.compact({ trigger: "auto", messages: [] });
    expect(seen).toEqual([JSON.stringify({ [WINDOW]: "150000", [PERCENT]: "70" })]);
    await complete($);
    await clock.settle();
    expect(prompts).toEqual([]);
    await clock.advance(COOLDOWN_MS - 1);
    expect(String((await call($, "again")).result)).toContain("cooldown");
    await batch($, "again");
    expect(env[PERCENT]).toBe("70");
    await clock.advance(1);
    expect((await call($, "later")).result).toBe(SCHEDULED);
  });
}

test("a subagent cannot schedule or consume a main compaction", async ($, on) => {
  const { env } = await start($, on);
  const sub = await $.tool.call({ tool: TOOL, input: {}, agentId: "a1" });
  expect(sub.deny).toContain("main conversation");
  expect((await call($)).result).toBe(SCHEDULED);
  await batch($);
  const result = await $.session.compact({ trigger: "auto", agentId: "a1", messages: [] });
  expect(result.skip).toContain("Main session");
  expect(env[WINDOW]).toBe("200000");
});

test("an interrupt cancels a pending call before the batch", async ($, on) => {
  const { env, prompts } = await start($, on);
  await call($);
  await complete($, true);
  await batch($);
  expect(env[WINDOW]).toBeUndefined();
  expect(env[PERCENT]).toBeUndefined();
  expect(prompts).toEqual([]);
});

test("an interrupt after the batch restores only our own changes", async ($, on) => {
  const { env } = await start($, on);
  await call($);
  await batch($);
  env[WINDOW] = "300000";
  await complete($, true);
  expect(env[WINDOW]).toBe("300000");
  expect(env[PERCENT]).toBeUndefined();
});

test("a skipped compact restores both variables before the next request", async ($, on) => {
  const seen: string[] = [];
  on("turn.step", async function* (_$, e) {
    seen.push(JSON.stringify(env));
    yield { kind: "text", text: "done", index: 0 };
    return { ...e, answer: "done", toolUses: [], stopReason: "end_turn", usage: null };
  });
  const { env } = await start($, on);
  await call($);
  await batch($);
  for await (const chunk of $.turn.step({
    turnId: "t1",
    index: 1,
    model: "opus",
    messageCount: 3,
  })) {
    expect(chunk.kind).toBe("text");
  }
  expect(seen).toEqual(["{}"]);
});

test("a refused percentage write rolls back the window", async ($, on) => {
  on("env.set", { name: PERCENT }, () => ({ value: { deny: "read-only" } }));
  const { env, toasts } = await start($, on);
  await call($);
  await batch($);
  expect(env[WINDOW]).toBeUndefined();
  expect(toasts.length).toBe(1);
});
