import type { Register } from "claude-code";

import { registerCompactSession } from "./compact-session";
import { registerModelSessionOnly } from "./model-session-only";
import { registerThinking } from "./thinking";

export const register: Register = (on) => {
  registerModelSessionOnly(on);
  registerThinking(on);
  registerCompactSession(on);
};
