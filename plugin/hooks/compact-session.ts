import type { EngineInterface, On, TurnCompleteInput } from "claude-code";

export const TOOL_NAME = "compact_session";

// A second call within this time does not schedule another compaction.
export const COOLDOWN_MS = 300_000;

export const DESCRIPTION =
  "Schedule compaction of this session: summarize the conversation so far to free " +
  "up context. Compaction runs when the current turn ends, so end your turn soon " +
  "after you call this tool. When the compaction is done, a message asks you to " +
  "continue the task. Use proactively when context is filling up instead of waiting " +
  "for the automatic threshold.";

export const SCHEDULED =
  "Compaction is scheduled. It runs when this turn ends. Finish the step that is " +
  "under way, then end your turn. A message asks you to continue the task after the " +
  "compaction.";

export const CONTINUE =
  "The compaction that you scheduled with compact_session is done. Continue the task.";

let toolName: string | undefined;
let pending = false;
let lastScheduled: number | undefined;

/**
 * Run a scheduled compaction after the main conversation's turn. The caller
 * is the plugin's `turn.complete` hook, after `next(e)`.
 */
export function compactAfterTurn($: EngineInterface, e: TurnCompleteInput): void {
  if (!pending || e.agentId !== undefined) return;
  pending = false;
  if (e.isAborted) {
    $.ui.toast("the turn was interrupted, so the scheduled compaction did not run");
    return;
  }
  // The session is idle only after the hooks of this event return.
  $.session.waitUntil(
    $.clock.sleep(0).then(async () => {
      const compacted = await $.session.compact({});
      if (compacted.skip === undefined) await $.prompt.submit({ text: CONTINUE });
    }),
    { label: "compact_session" },
  );
}

/**
 * Give the model a tool that compacts the session. A mod can compact only
 * between turns, so the tool marks a compaction as pending, and the end of the
 * main conversation's turn runs it and then asks the model to continue.
 */
export function registerCompactSession(on: On): void {
  on("session.start", async ($, e, next) => {
    const result = await next(e);
    // A `-p` run ends with its last turn, before a compaction could run, so
    // it gets no tool.
    if (e.isInteractive || e.surface !== null) {
      const { tool } = await $.tool.register({
        name: TOOL_NAME,
        description: DESCRIPTION,
        inputSchema: { type: "object", properties: {} },
        isDeferred: false,
        isConcurrencySafe: true,
        searchHint: "schedule end-of-turn compaction to free up context",
      });
      toolName = tool;
    }
    return result;
  });

  // An answer at `tool.call` comes before the permission check, so the tool
  // needs no permission rule.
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
    pending = true;
    lastScheduled = now;
    return { result: SCHEDULED };
  }).catch((_$, e, next) => next(e));
}
