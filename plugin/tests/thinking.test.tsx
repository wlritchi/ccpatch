import { expect, test } from "claude-code/testing";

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
