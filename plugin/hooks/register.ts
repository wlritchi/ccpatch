import type { Register } from "claude-code";

import { cancelCompactSession, registerCompactSession } from "./compact-session";
import { registerModelSessionOnly } from "./model-session-only";
import { archiveAfterTurn, registerRetractionArchive } from "./retraction-archive";
import { registerThinking } from "./thinking";

export const register: Register = (on) => {
  registerModelSessionOnly(on);
  registerThinking(on);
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
