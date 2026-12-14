import type { Engine } from "claude-code/testing";
import type { On, TurnCompleteInput } from "claude-code";
import { expect, mock, test } from "claude-code/testing";

import { CONTINUE, SCHEDULED } from "../hooks/compact-session";

const TOOL = "mcp__ccpatch__compact_session";

type World = { compactions: number; prompts: string[]; registered: string[] };

// An engine that registers tools, compacts and takes prompts in memory.
function world(on: On): World {
  const w: World = { compactions: 0, prompts: [], registered: [] };
  on("session.start", (_$, e) => ({ cwd: e.cwd }));
  on("tool.register", (_$, e) => {
    w.registered.push(e.name);
    return { value: { tool: `mcp__ccpatch__${e.name}` } };
  });
  on("session.compact", () => {
    w.compactions += 1;
    return { messages: [{ role: "user", text: "summary", toolUses: [] }] };
  });
  on("prompt.submit", (_$, e) => {
    w.prompts.push(e.text);
    return { text: e.text };
  });
  on("turn.complete", (_$, e) => ({ text: e.answer }));
  on("ui.toast", () => ({ value: undefined }));
  return w;
}

function turnEnd(overrides: Partial<TurnCompleteInput> = {}): TurnCompleteInput {
  return {
    answer: "",
    durationMs: 1,
    isAborted: false,
    turnId: "t1",
    reason: "completed",
    ...overrides,
  } as TurnCompleteInput;
}

async function start($: Engine, isInteractive: boolean): Promise<void> {
  await $.session.start({ cwd: "/w", surface: isInteractive ? "terminal" : null, isInteractive });
}

test("the tool compacts after the turn and asks the model to continue", async ($, on) => {
  const w = world(on);
  const clock = mock.clock(on, { now: 1_000_000 });
  await start($, true);
  expect(w.registered).toEqual(["compact_session"]);

  const call = await $.tool.call({ tool: TOOL, input: {} });
  expect(call).toEqual({ result: SCHEDULED });
  expect(w.compactions).toBe(0);

  await $.turn.complete(turnEnd());
  await clock.settle();
  expect(w.compactions).toBe(1);
  expect(w.prompts).toEqual([CONTINUE]);

  // A second call inside the cooldown schedules nothing.
  const again = await $.tool.call({ tool: TOOL, input: {} });
  expect(String(again.result)).toContain("cooldown");
  await $.turn.complete(turnEnd({ turnId: "t2" }));
  await clock.settle();
  expect(w.compactions).toBe(1);
});

test("an interrupted turn does not compact", async ($, on) => {
  const w = world(on);
  const clock = mock.clock(on);
  await start($, true);
  await $.tool.call({ tool: TOOL, input: {} });
  await $.turn.complete(turnEnd({ isAborted: true, reason: "aborted" }));
  await clock.settle();
  expect(w.compactions).toBe(0);
  expect(w.prompts).toEqual([]);
});

test("a subagent cannot schedule a compaction", async ($, on) => {
  const w = world(on);
  mock.clock(on);
  await start($, true);
  const call = await $.tool.call({ tool: TOOL, input: {}, agentId: "a1" });
  expect(call.deny).toContain("main conversation");
  expect(w.compactions).toBe(0);
});

test("a -p run gets no tool", async ($, on) => {
  const w = world(on);
  await start($, false);
  expect(w.registered).toEqual([]);
});
