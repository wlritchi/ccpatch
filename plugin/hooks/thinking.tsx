import type { EngineInterface, On } from "claude-code";

// The most rows of live thinking that the band shows. The band shows the end
// of a longer text.
const MAX_ROWS = 12;
// The shortest time between two redraws of the band, in milliseconds.
const REDRAW_MS = 50;

let live = "";
let redrawPending = false;

function redraw($: EngineInterface): void {
  if (redrawPending) return;
  redrawPending = true;
  $.clock
    .sleep(REDRAW_MS)
    .then(() => $.ui.invalidate("ui.render"))
    // A reload of the plugin aborts the wait.
    .catch(() => {})
    .finally(() => {
      redrawPending = false;
    });
}

/**
 * Wrap `text` at `columns` and keep only the last `rows` rows, so that the
 * band shows the newest thinking.
 */
export function tailRows(text: string, columns: number, rows: number): string[] {
  const width = Math.max(1, columns);
  const out: string[] = [];
  for (const line of text.split("\n")) {
    if (line === "") out.push("");
    for (let start = 0; start < line.length; start += width) {
      out.push(line.slice(start, start + width));
    }
  }
  while (out.length > 0 && out[out.length - 1] === "") out.pop();
  return out.slice(-Math.max(1, rows));
}

/**
 * Show each thinking block in full in the main view, and show the main
 * conversation's thinking in a band above the prompt while it streams.
 */
export function registerThinking(on: On): void {
  // The transcript folds the model's thinking into a tool group's summary
  // line. An expanded group draws each thinking block and each tool call as
  // its own row.
  on("ui.render", { component: "ToolGroup" }, ($, e, next) =>
    next({ ...e, props: { ...e.props, isExpanded: true } }),
  );

  on("turn.step", async function* ($, e, next) {
    const isMain = e.agentId === undefined;
    try {
      for await (const chunk of next(e)) {
        if (isMain && chunk.kind === "thinking") {
          live += chunk.text;
          redraw($);
        } else if (isMain && live !== "" && chunk.kind !== "engine") {
          // The thinking block is complete when other output starts.
          live = "";
          redraw($);
        }
        yield chunk;
      }
    } finally {
      if (isMain && live !== "") {
        live = "";
        $.ui.invalidate("ui.render");
      }
    }
  });

  on("ui.render", { component: "AbovePrompt" }, ($, e, next) => {
    if (live === "" || e.props.view.agentId !== undefined) return next(e);
    const { Box, Text } = $.ui.resolve(e);
    const rows = Math.min(MAX_ROWS, e.props.maxRows - 1);
    if (rows < 1) return next(e);
    const lines = tailRows(live, e.props.bodyColumns - 2, rows);
    return (
      <Box flexDirection="column">
        <Text dimColor italic>
          ∴ Thinking…
        </Text>
        {lines.map((line, index) => (
          <Text key={String(index)} dimColor italic>
            {"  "}
            {line}
          </Text>
        ))}
      </Box>
    );
  });
}
