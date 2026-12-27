import type { RenderPropsOf, TurnStepInput, TurnStepResult } from "claude-code";
import type { Engine } from "claude-code/testing";
import { expect, mock, test } from "claude-code/testing";

import { tailRows } from "../hooks/thinking";

const STEP: TurnStepInput = { turnId: "t1", index: 0, model: "opus", messageCount: 1 };

function stepResult(e: TurnStepInput, answer: string): TurnStepResult {
  return {
    turnId: e.turnId,
    index: e.index,
    answer,
    toolUses: [],
    stopReason: "end_turn",
    usage: null,
  };
}

const BAND: RenderPropsOf["AbovePrompt"] = {
  hasSurvey: false,
  isCollapsed: false,
  isWorking: true,
  maxRows: 20,
  bodyColumns: 80,
  scroll: { offset: 0, bodyRows: 19 },
  view: {},
};

async function bandText($: Engine): Promise<string[]> {
  const band = await $.ui.mount({
    plugin: "ccpatch",
    surface: "terminal",
    component: "AbovePrompt",
    props: BAND,
  });
  const texts = await band.findAll({ type: "Text" });
  await band.unmount();
  return texts.map((t) => t.text);
}

test("tool groups keep the host expansion state", async ($, on) => {
  let isExpanded: boolean | undefined;
  on("ui.render", { component: "ToolGroup" }, (_$, e, next) => {
    isExpanded = e.props.isExpanded;
    return next(e);
  });
  await $.ui.mount({
    plugin: "ccpatch",
    surface: "terminal",
    component: "ToolGroup",
    props: { calls: [], isActive: false, isExpanded: false },
  });
  expect(isExpanded).toBe(false);
});

test("the band shows thinking while it streams", async ($, on) => {
  const clock = mock.clock(on);
  let release: () => void = () => {};
  const held = new Promise<void>((resolve) => {
    release = resolve;
  });
  on("turn.step", async function* (_$, e) {
    yield { kind: "thinking", index: 0, text: "first idea. " };
    yield { kind: "thinking", index: 0, text: "second idea." };
    await held;
    yield { kind: "text", index: 1, text: "answer" };
    return stepResult(e, "answer");
  });

  expect(await bandText($)).toEqual([]);
  const stream = $.turn.step(STEP);
  const done = (async () => {
    for await (const _chunk of stream) {
      // The step ends only when its stream is read to the end.
    }
  })();
  await clock.settle();
  expect(await bandText($)).toEqual(["∴ Thinking…", "  first idea. second idea."]);

  release();
  await done;
  expect(await bandText($)).toEqual([]);
});

test("a subagent thinking does not show in the band", async ($, on) => {
  mock.clock(on);
  on("turn.step", async function* (_$, e) {
    yield { kind: "thinking", index: 0, text: "sub" };
    return stepResult(e, "");
  });
  for await (const _chunk of $.turn.step({ ...STEP, agentId: "a1" })) {
    expect(await bandText($)).toEqual([]);
  }
});

test("tailRows wraps and keeps the end", () => {
  expect(tailRows("abcdef\n\nxy\n", 4, 3)).toEqual(["ef", "", "xy"]);
  expect(tailRows("abc", 10, 5)).toEqual(["abc"]);
});
