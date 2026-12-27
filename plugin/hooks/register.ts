import type { Register } from "claude-code";

import { compactAfterTurn, registerCompactSession } from "./compact-session";
import { registerLiveThinking } from "./live-thinking";
import { registerModelSessionOnly } from "./model-session-only";
import { archiveAfterTurn, registerRetractionArchive } from "./retraction-archive";

export const register: Register = (on) => {
  registerModelSessionOnly(on);
  registerLiveThinking(on);
  registerCompactSession(on);
  registerRetractionArchive(on);

  // A plugin hooks an event without a matcher only once, so the mods that act
  // at the end of a turn share this hook.
  on("turn.complete", async ($, e, next) => {
    const result = await next(e);
    await archiveAfterTurn($, e);
    compactAfterTurn($, e);
    return result;
  });
};
