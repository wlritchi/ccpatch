import type { On } from "claude-code";

import { registerLiveThinking } from "./live-thinking";

export function registerThinking(on: On): void {
  // The transcript folds the model's thinking into a tool group's summary
  // line. An expanded group draws each thinking block and each tool call as
  // its own row.
  on("ui.render", { component: "ToolGroup" }, ($, e, next) =>
    next({ ...e, props: { ...e.props, isExpanded: true } }),
  );

  registerLiveThinking(on);
}
