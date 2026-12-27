import type { Register } from "claude-code";

import { cancelCompactSession, registerCompactSession } from "./compact-session";
import { registerLiveThinking } from "./live-thinking";
import { archiveAfterTurn, registerRetractionArchive } from "./retraction-archive";
import { registerWorktreeNestedGit } from "./worktree-nested-git";

export const register: Register = (on) => {
  registerLiveThinking(on);
  registerWorktreeNestedGit(on);
  registerCompactSession(on);
  registerRetractionArchive(on);

  // A plugin hooks an event without a matcher only once, so the mods that act
  // at the end of a turn share this hook.
  on("turn.complete", async ($, e, next) => {
    if (e.agentId === undefined) await cancelCompactSession($);
    const result = await next(e);
    await archiveAfterTurn($, e);
    return result;
  });
};
