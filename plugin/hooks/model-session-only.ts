import type { EngineInterface, On } from "claude-code";

// A model switch writes these settings. The picker also writes the effort of
// the chosen model under `modelSettings.<model id>.effortLevel`.
const TOP_LEVEL_KEYS = ["model", "effortLevel"] as const;
const PER_MODEL_KEYS = ["effortLevel"] as const;

type JsonObject = Record<string, unknown>;

function isObject(value: unknown): value is JsonObject {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function same(a: unknown, b: unknown): boolean {
  return JSON.stringify(a) === JSON.stringify(b);
}

// Set `key` of `target` to its value in `source`, or remove it if `source`
// does not have it. Return true if `target` changed.
function restoreKey(target: JsonObject, source: JsonObject, key: string): boolean {
  if (same(target[key], source[key])) return false;
  if (key in source) target[key] = source[key];
  else delete target[key];
  return true;
}

/**
 * Return the settings `after` a model switch with the model keys of `before`,
 * or undefined if the switch changed no model key. Other keys keep their
 * values in `after`, so a concurrent change to another key stays.
 */
export function restoreModelKeys(before: JsonObject, after: JsonObject): JsonObject | undefined {
  const restored: JsonObject = structuredClone(after);
  let changed = false;
  for (const key of TOP_LEVEL_KEYS) changed = restoreKey(restored, before, key) || changed;

  const beforeModels = isObject(before.modelSettings) ? before.modelSettings : {};
  const afterModels = restored.modelSettings;
  if (isObject(afterModels)) {
    for (const id of Object.keys(afterModels)) {
      const entry = afterModels[id];
      if (!isObject(entry)) continue;
      const old = isObject(beforeModels[id]) ? beforeModels[id] : {};
      for (const key of PER_MODEL_KEYS) changed = restoreKey(entry, old, key) || changed;
      // Remove an entry that the switch added and that is now empty.
      if (Object.keys(entry).length === 0 && !(id in beforeModels)) delete afterModels[id];
    }
    if (Object.keys(afterModels).length === 0 && !("modelSettings" in before)) {
      delete restored.modelSettings;
    }
  }
  return changed ? restored : undefined;
}

async function settingsPath($: EngineInterface): Promise<string> {
  const configDir = await $.env.get("CLAUDE_CONFIG_DIR");
  const dir = configDir ? configDir : `${await $.env.get("HOME")}/.claude`;
  const path = `${dir}/settings.json`;
  // `$.fs.write` refuses a symbolic link, so write to the file it leads to.
  const stat = await $.fs.stat(path, { resolve: true }).catch(() => undefined);
  return stat?.realPath ?? path;
}

async function readSettings($: EngineInterface, path: string): Promise<JsonObject | undefined> {
  const text = await $.fs.read(path).catch(() => undefined);
  if (text === undefined || text.trim() === "") return {};
  const parsed: unknown = JSON.parse(text);
  return isObject(parsed) ? parsed : undefined;
}

async function restore($: EngineInterface, path: string, before: JsonObject): Promise<boolean> {
  // Retry if another conditional writer changes the file between the read and
  // the write.
  for (let attempt = 0; attempt < 3; attempt++) {
    const stat = await $.fs.stat(path).catch(() => undefined);
    if (stat === undefined) return false;
    const after = await readSettings($, path);
    if (after === undefined) return false;
    const restored = restoreModelKeys(before, after);
    if (restored === undefined) return false;
    const text = `${JSON.stringify(restored, null, 2)}\n`;
    if (stat.version === undefined) {
      await $.fs.write(path, text);
      return true;
    }
    const { isSet } = await $.fs.write(path, text, { ifVersion: stat.version });
    if (isSet) return true;
  }
  throw new Error("settings.json changed during each of 3 restore attempts");
}

/**
 * Keep a model switch (`/model`, the picker, `/config`) in the current
 * session. The engine switches the model and writes it to the user settings
 * in one step, so the hook lets the write happen and then puts back the model
 * keys that the user settings had before.
 */
export function registerModelSessionOnly(on: On): void {
  on("config.set", { key: "model" }, async ($, e, next) => {
    const path = await settingsPath($);
    const before = await readSettings($, path).catch(() => undefined);
    const result = await next(e);
    if (result.deny !== undefined) return result;
    if (before === undefined) {
      $.ui.toast("cannot read settings.json; the model is saved as the default");
      return result;
    }
    try {
      if (await restore($, path, before)) {
        $.ui.toast("model changed for this session only; the default is unchanged");
      }
    } catch (error) {
      $.ui.toast(`cannot restore the default model in settings.json: ${String(error)}`);
    }
    return result;
  }).catch((_$, e, next) => next(e));
}
