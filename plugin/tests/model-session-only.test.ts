import type { ConfigSetInput, On } from "claude-code";
import { describe, expect, mock, test } from "claude-code/testing";

import { restoreModelKeys } from "../hooks/model-session-only";

const LINK = "/config/settings.json";
const FILE = "/dotfiles/settings.json";

// A file system with one settings file that `LINK` leads to, and an engine
// whose `config.set` writes `write` into it as the model switch does.
function engine(
  on: On,
  initial: string,
  write: (settings: Record<string, unknown>) => void,
): { text: () => string; toasts: string[] } {
  let text = initial;
  let version = 1;
  const toasts: string[] = [];
  mock.env(on, { CLAUDE_CONFIG_DIR: "/config" });
  on("fs.stat", (_$, e) => {
    if (e.path !== LINK && e.path !== FILE) throw new Error(`${e.path} failed: ENOENT`);
    return {
      value: {
        kind: "file",
        size: text.length,
        mtimeMs: 0,
        isLink: e.path === LINK,
        version,
        ...(e.resolve ? { realPath: FILE } : {}),
      },
    };
  });
  on("fs.read", (_$, e) => {
    if (e.path !== FILE) throw new Error(`unexpected read of ${e.path}`);
    return { value: text };
  });
  on("fs.write", (_$, e) => {
    if (e.path !== FILE) throw new Error(`unexpected write of ${e.path}`);
    if (e.ifVersion !== undefined && e.ifVersion !== version) {
      return { value: { isSet: false, version } };
    }
    text = e.text;
    version += 1;
    return { value: { isSet: true, version } };
  });
  on("config.set", (_$, e) => {
    const settings = JSON.parse(text) as Record<string, unknown>;
    write(settings);
    text = JSON.stringify(settings, null, 2);
    version += 1;
    return { value: e.value };
  });
  on("ui.toast", (_$, e) => {
    toasts.push(e.text);
    return { value: undefined };
  });
  return { text: () => text, toasts };
}

// The `config.set` input of a switch in the `/model` command.
function modelSwitch(value: string, previous: string): ConfigSetInput {
  return {
    key: "model",
    value,
    previous,
    provider: { plugin: "engine", tier: "core" },
    origin: { kind: "composer" },
  };
}

describe("restoreModelKeys", () => {
  test("restores only the model keys", () => {
    const before = { model: "opus", theme: "dark", modelSettings: { a: { effortLevel: "high" } } };
    const after = {
      model: "haiku",
      theme: "light",
      modelSettings: { a: { effortLevel: "low", other: 1 }, b: { effortLevel: "max" } },
    };
    expect(restoreModelKeys(before, after)).toEqual({
      model: "opus",
      theme: "light",
      modelSettings: { a: { effortLevel: "high", other: 1 } },
    });
  });

  test("removes keys that the switch added", () => {
    expect(
      restoreModelKeys(
        {},
        { model: "haiku", effortLevel: "low", modelSettings: { b: { effortLevel: "max" } } },
      ),
    ).toEqual({});
  });

  test("returns undefined when no model key changed", () => {
    expect(restoreModelKeys({ model: "opus" }, { model: "opus", theme: "dark" })).toBeUndefined();
  });
});

test("a model switch keeps the saved default", async ($, on) => {
  const initial = JSON.stringify({ model: "opus", theme: "dark" }, null, 2);
  const fs = engine(on, initial, (s) => {
    s.model = "haiku";
    s.modelSettings = { "claude-haiku-5-5": { effortLevel: "low" } };
  });
  const result = await $.config.set(modelSwitch("haiku", "opus"));
  expect(result).toEqual({ value: "haiku" });
  expect(JSON.parse(fs.text())).toEqual({ model: "opus", theme: "dark" });
  expect(fs.toasts).toEqual(["model changed for this session only; the default is unchanged"]);
});

test("a switch that writes nothing leaves the file alone", async ($, on) => {
  const initial = '{"model":"opus"}';
  const fs = engine(on, initial, () => {});
  await $.config.set(modelSwitch("opus", "opus"));
  expect(JSON.parse(fs.text())).toEqual({ model: "opus" });
  expect(fs.toasts).toEqual([]);
});

test("other settings rows pass through", async ($, on) => {
  const fs = engine(on, '{"model":"opus"}', (s) => {
    s.theme = "light";
  });
  await $.config.set({ ...modelSwitch("light", "dark"), key: "theme" });
  expect(JSON.parse(fs.text())).toEqual({ model: "opus", theme: "light" });
});
