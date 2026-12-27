import type { EngineInterface, On } from "claude-code";

export const TOOL_NAME = "compact_session";
export const COOLDOWN_MS = 300_000;

const DESCRIPTION =
  "Summarize this session to free up context before your next model request. " +
  "Use proactively when context is filling up. Continue working in this turn.";

export const SCHEDULED =
  "Compaction scheduled after this batch of tools, if auto-compaction is enabled " +
  "and healthy. Continue the task in this turn.";

let toolName: string | undefined;
let pending: string | undefined;
let lastScheduled: number | undefined;

// The proactive check runs between PostToolBatch and turn.step. A model with
// an implicit window can skip the percentage check altogether. Supply both
// inputs for that one check, leaving the engine's enable and health gates,
// summary request, kept tool pairs and transcript writer in charge.
const PERCENT = "0.0001";
type Override = { window: string; previousWindow?: string; previousPercent?: string };
let active: Override | undefined;

async function restore($: EngineInterface): Promise<void> {
  const saved = active;
  if (!saved) return;
  // Don't overwrite a newer setting. Try both even if a write is refused,
  // and keep the snapshot for another attempt at the next cleanup event.
  const results = await Promise.allSettled([
    (async () => {
      if ((await $.env.get("CLAUDE_AUTOCOMPACT_PCT_OVERRIDE")) === PERCENT) {
        return $.env.set("CLAUDE_AUTOCOMPACT_PCT_OVERRIDE", saved.previousPercent);
      }
    })(),
    (async () => {
      if ((await $.env.get("CLAUDE_CODE_AUTO_COMPACT_WINDOW")) === saved.window) {
        return $.env.set("CLAUDE_CODE_AUTO_COMPACT_WINDOW", saved.previousWindow);
      }
    })(),
  ]);
  if (results.some((r) => r.status === "rejected" || r.value?.deny !== undefined)) {
    $.ui.toast("compact_session could not restore the auto-compaction environment");
  } else if (active === saved) {
    active = undefined;
  }
}

async function arm($: EngineInterface, window: string): Promise<void> {
  try {
    const previousWindow = await $.env.get("CLAUDE_CODE_AUTO_COMPACT_WINDOW");
    const previousPercent = await $.env.get("CLAUDE_AUTOCOMPACT_PCT_OVERRIDE");
    active = { window, previousWindow, previousPercent };
    const first = await $.env.set("CLAUDE_CODE_AUTO_COMPACT_WINDOW", window);
    if (first.deny !== undefined) throw new Error(first.deny);
    const second = await $.env.set("CLAUDE_AUTOCOMPACT_PCT_OVERRIDE", PERCENT);
    if (second.deny !== undefined) throw new Error(second.deny);
  } catch {
    await restore($);
    $.ui.toast("compact_session could not set the auto-compaction threshold");
  }
}

// Also handles an interrupted turn that never gets another step.
export async function cancelCompactSession($: EngineInterface): Promise<void> {
  pending = undefined;
  await restore($);
}

export function registerCompactSession(on: On): void {
  on("session.start", async ($, e, next) => {
    const result = await next(e);
    const { tool } = await $.tool.register({
      name: TOOL_NAME,
      description: DESCRIPTION,
      inputSchema: { type: "object", properties: {} },
      isDeferred: false,
      isConcurrencySafe: true,
      searchHint: "compact this session to free up context",
    });
    toolName = tool;
    return result;
  });

  // As on 2.1.337, leave this out of an agent's own list. A fork can
  // inherit the main list, so still check the caller at dispatch.
  on("tool.offer", { tool: /__compact_session$/ }, (_$, e, next) =>
    e.tool === toolName && e.agentId !== undefined ? { isOffered: false } : next(e),
  );

  // Answer before the permission check. Only a matching completed batch
  // can arm the threshold, so sibling tools run with their usual environment.
  on("tool.call", async ($, e, next) => {
    if (toolName === undefined || e.tool !== toolName) return next(e);
    if (e.agentId !== undefined) {
      return { deny: "compact_session compacts only the main conversation, not a subagent." };
    }
    const now = await $.clock.now();
    if (lastScheduled !== undefined && now - lastScheduled < COOLDOWN_MS) {
      const seconds = Math.round((now - lastScheduled) / 1000);
      return {
        result: `compact_session was called ${seconds}s ago; not rescheduling within the ${COOLDOWN_MS / 1000}s cooldown.`,
      };
    }
    pending = e.tool_use_id;
    lastScheduled = now;
    return { result: SCHEDULED };
  }).catch((_$, e, next) => next(e));

  on("classic.PostToolBatch", async ($, e, next) => {
    const result = await next(e);
    if (
      pending !== undefined &&
      e.agent_id === undefined &&
      e.tool_calls.some((t) => t.tool_use_id === pending && t.tool_name === toolName)
    ) {
      pending = undefined;
      if (!next.signal.aborted && !result.preventContinuation && !result.block && !active) {
        await arm($, String(e.context_window?.context_window_size ?? 1_000_000));
      }
    }
    return result;
  });

  // The environment is process-wide. Release it before the summarizer
  // runs, or before the next request if the engine skipped compaction.
  on("session.compact", { trigger: "auto" }, async ($, e, next) => {
    if (active && e.agentId !== undefined) return { skip: "Main session is compacting" };
    await restore($);
    return next(e);
  });
  // Explicit matchers let these coexist with the display and archive hooks.
  on("turn.step", {}, async function* ($, e, next) {
    if (e.agentId === undefined) await cancelCompactSession($);
    yield* next(e);
  });
  on("session.end", {}, async ($, e, next) => {
    await cancelCompactSession($);
    return next(e);
  });
}
