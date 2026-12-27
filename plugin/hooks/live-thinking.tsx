import type { EngineInterface, On } from "claude-code";

// Match the pre-AOT preview bound. Stock draws only 100,000 characters per
// render tree, including the spinner. Page unusually large blocks in place.
const MAX_LENGTH = 1_000_000;
const PAGE_SIZE = 96_000;

type Preview = {
  index: number;
  text: string;
  page?: number; // Follow the end unless the reader has selected an earlier page.
};

// Prefer paragraph breaks near a page boundary, and never split a surrogate
// pair. Each boundary depends only on text already received.
function pageStart(text: string, page: number): number {
  const offset = page * PAGE_SIZE;
  if (offset === 0 || offset >= text.length) return Math.min(offset, text.length);
  const paragraph = text.slice(offset - 2000, offset).lastIndexOf("\n\n");
  if (paragraph >= 0) return offset - 2000 + paragraph + 2;
  return /[\uDC00-\uDFFF]/.test(text.charAt(offset)) ? offset - 1 : offset;
}

let redrawPending = false;

function redraw($: EngineInterface) {
  if (redrawPending) return;
  redrawPending = true;
  $.clock
    .sleep(50)
    .then(() => $.ui.invalidate("ui.render"))
    .catch(() => {}) // Reloading the plugin aborts the wait.
    .finally(() => {
      redrawPending = false;
    });
}

export function registerLiveThinking(on: On): void {
  const live = new Map<string | undefined, Preview>();
  let sessionId: string | undefined;

  on("turn.step", async function* ($, e, next) {
    const stream = next(e);
    let block: Preview | undefined;
    function clear() {
      if (block && live.get(e.agentId) === block) {
        live.delete(e.agentId);
        $.ui.invalidate("ui.render");
      }
      block = undefined;
    }

    try {
      for await (const chunk of stream) {
        if (chunk.kind === "thinking") {
          if (block && chunk.index !== block.index) clear();
          if (typeof chunk.text === "string" && chunk.text) {
            if (!block) {
              if (e.agentId === undefined) sessionId = await $.session.id();
              block = { index: chunk.index, text: "" };
              live.set(e.agentId, block);
            }
            // Markdown accepts only tab and newline among control characters.
            const part = chunk.text.slice(0, MAX_LENGTH - block.text.length);
            block.text += part.replace(/[\x00-\x08\x0b-\x1f\x7f-\x9f]/g, "");
            if (part) redraw($);
          }
        } else if (chunk.kind !== "engine") {
          clear();
        }
        yield chunk;
      }
      return await stream.result;
    } finally {
      clear();
    }
  });

  // Block stops are opaque engine chunks. Retire the preview when stock
  // commits the block, even if the next delta hasn't arrived.
  on("session.append", { door: "response" }, ($, e, next) => {
    if (live.has(e.agentId) && e.message.content.some((c) => c.type === "thinking")) {
      live.delete(e.agentId);
      $.ui.invalidate("ui.render");
    }
    return next(e);
  }).catch((_$, e, next) => next(e));

  // The spinner is the last scrollable row of the active transcript. Its
  // requestId is the agent id, or the session id ("main" on older builds).
  on("ui.render", { component: "Spinner", surface: "terminal" }, async ($, e, next) => {
    const spinner = await next(e);
    const main = e.requestId === sessionId || e.requestId === "main";
    const block = live.get(main ? undefined : e.requestId);
    if (!block?.text) return spinner;

    const { Box, Text, Markdown, Button } = $.ui.resolve(e);
    const last = Math.ceil(block.text.length / PAGE_SIZE) - 1;
    const page = block.page ?? last;
    const select = (index: number) => {
      block.page = index === last ? undefined : index;
      $.ui.invalidate("ui.render");
    };
    const text = block.text.slice(pageStart(block.text, page), pageStart(block.text, page + 1));
    return (
      <Box flexDirection="column">
        <Box marginTop={1}>
          <Text dimColor>∴ </Text>
          <Box flexDirection="column" flexGrow={1}>
            <Markdown dimColor text={text} />
          </Box>
        </Box>
        {last > 0 && (
          <Box gap={1}>
            {page > 0 && <Button label="Earlier" onPress={() => select(page - 1)} />}
            <Text dimColor>
              Thinking {page + 1}/{last + 1}
            </Text>
            {page < last && <Button label="Later" onPress={() => select(page + 1)} />}
          </Box>
        )}
        {spinner}
      </Box>
    );
  });
}
