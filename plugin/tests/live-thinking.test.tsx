import type { On, TurnStepInput, TurnStepResult } from "claude-code";
import type { Engine } from "claude-code/testing";
import { expect, mock, test } from "claude-code/testing";

const STEP: TurnStepInput = { turnId: "t1", index: 0, model: "opus", messageCount: 1 };
const RESULT: TurnStepResult = {
  turnId: STEP.turnId,
  index: STEP.index,
  answer: "",
  toolUses: [],
  stopReason: "end_turn",
  usage: null,
};

function fixture(on: On) {
  on("ui.render", { component: "Spinner" }, ($, e) => {
    const { Text } = $.ui.resolve(e);
    return <Text>spinner</Text>;
  });
  return mock.clock(on);
}

function spinner($: Engine, requestId: string) {
  return $.ui.mount({
    plugin: "ccpatch",
    surface: "terminal",
    component: "Spinner",
    requestId,
    props: { mode: "thinking", word: "Working", message: null, suffix: "…" },
  });
}

async function preview($: Engine, id: string) {
  const ui = await spinner($, id);
  const [markdown] = await ui.findAll({ type: "Markdown" });
  expect((await ui.findAll({ type: "Text" })).at(-1)?.text).toBe("spinner");
  await ui.unmount();
  return markdown?.text;
}

function pause() {
  let release!: () => void;
  const held = new Promise<void>((resolve) => {
    release = resolve;
  });
  return { held, release };
}

async function drain($: Engine, step: TurnStepInput) {
  const stream = $.turn.step(step);
  const chunks = [];
  for await (const chunk of stream) {
    chunks.push(chunk);
  }
  return chunks;
}

test("only the matching spinner gets the current thinking block", async ($, on) => {
  const clock = fixture(on);
  const first = pause(),
    second = pause(),
    answer = pause();
  on("session.id", () => ({ value: "session" }));
  on("turn.step", async function* () {
    yield { kind: "thinking", index: 0, text: "**first**" };
    yield { kind: "thinking", index: 0, text: "\n\nsecond" };
    await first.held;
    yield { kind: "thinking", index: 1, text: "new block" };
    await second.held;
    yield { kind: "text", index: 2, text: "answer" };
    await answer.held;
    return { ...RESULT, answer: "answer" };
  });
  const done = drain($, STEP);
  await clock.settle();
  expect(await preview($, "session")).toBe("**first**\n\nsecond");
  expect(await preview($, "other")).toBeUndefined();
  first.release();
  await clock.settle();
  expect(await preview($, "session")).toBe("new block");
  second.release();
  await clock.settle();
  expect(await preview($, "session")).toBeUndefined();
  answer.release();
  expect((await done).at(-1)).toMatchObject({ kind: "text", text: "answer" });
});

test("ending a subagent's stream clears its preview", async ($, on) => {
  const clock = fixture(on);
  const block = pause();
  on("turn.step", async function* () {
    yield { kind: "thinking", index: 0, text: "child" };
    await block.held;
    return RESULT;
  });
  const done = drain($, { ...STEP, agentId: "child" });
  await clock.settle();
  expect(await preview($, "child")).toBe("child");
  expect(await preview($, "main")).toBeUndefined();
  block.release();
  await done;
  expect(await preview($, "child")).toBeUndefined();
});

test("a committed block clears before another chunk arrives", async ($, on) => {
  const clock = fixture(on);
  const block = pause();
  on("turn.step", async function* () {
    yield { kind: "thinking", index: 0, text: "shown" };
    await block.held;
    return RESULT;
  });
  const done = drain($, { ...STEP, agentId: "agent" });
  await clock.settle();
  expect(await preview($, "agent")).toBe("shown");
  await $.session.append({
    agentId: "agent",
    message: {
      type: "assistant",
      role: "assistant",
      content: [{ type: "thinking", thinking: "shown" }],
    },
    door: "response",
    origin: { kind: "model", model: "opus" },
    uuid: "message",
  });
  expect(await preview($, "agent")).toBeUndefined();
  block.release();
  await done;
});

test("oversized thinking stays readable up to the pre-AOT limit", async ($, on) => {
  const clock = fixture(on);
  const block = pause();
  const text = "a".repeat(959_999) + "🌔" + "b".repeat(39_998) + "Zoverflow";
  on("turn.step", async function* () {
    yield { kind: "thinking", index: 0, text };
    await block.held;
    return RESULT;
  });
  const done = drain($, { ...STEP, agentId: "large" });
  await clock.settle();
  const ui = await spinner($, "large");
  const [end] = await ui.findAll({ type: "Markdown" });
  expect(end?.text.startsWith("🌔")).toBe(true);
  expect(end?.text.endsWith("Z")).toBe(true);
  await ui.press({ key: "Earlier" });
  const [earlier] = await ui.findAll({ type: "Markdown" });
  expect(earlier?.text.length).toBe(95_999);
  await ui.press({ key: "Later" });
  expect((await ui.findAll({ type: "Markdown" }))[0]?.text).toBe(end?.text);
  await ui.unmount();
  block.release();
  await done;
});
