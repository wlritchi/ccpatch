import { expect, test } from "claude-code/testing";

test("tool groups draw expanded", async ($, on) => {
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
  expect(isExpanded).toBe(true);
});
