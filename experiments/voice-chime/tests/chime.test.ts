import type { On } from "claude-code";
import { expect, mock, test } from "claude-code/testing";
import { outputSerial, Silence } from "../hooks/register";

const route = [
  { id: 1, type: "PipeWire:Interface:Client", info: { props: { "application.process.id": 700 } } },
  {
    id: 2,
    type: "PipeWire:Interface:Node",
    info: { props: { "media.class": "Stream/Output/Audio", "client.id": 1 } },
  },
  { id: 3, type: "PipeWire:Interface:Link", info: { "input-node-id": 4, "output-node-id": 2 } },
  {
    id: 4,
    type: "PipeWire:Interface:Node",
    info: { props: { "media.class": "Audio/Sink", "object.serial": 51 } },
  },
  {
    id: 5,
    type: "PipeWire:Interface:Node",
    info: { props: { "media.class": "Audio/Sink", "object.serial": 52 } },
  },
];

test("only a unique live link from the call helper selects an output", () => {
  expect(outputSerial(route, "700")).toBe("51");
  expect(outputSerial(route, "701")).toBeUndefined();
  expect(
    outputSerial(
      route.filter((item) => item.id !== 4),
      "700",
    ),
  ).toBeUndefined();
  expect(
    outputSerial(
      [
        ...route,
        {
          id: 6,
          type: "PipeWire:Interface:Link",
          info: { "input-node-id": 5, "output-node-id": 2 },
        },
      ],
      "700",
    ),
  ).toBeUndefined();
});

function speech(at: number, said?: number) {
  return JSON.stringify({
    type: "system",
    subtype: "voice_call_talk",
    timestamp: new Date(at).toISOString(),
    origin: said === undefined ? {} : { saidAt: new Date(said).toISOString() },
  });
}

test("use speech time over append time and ignore stale, invalid and unrelated rows", () => {
  const state = new Silence(1000);
  state.observe(speech(15000, 2000), 15000);
  expect(state.last).toBe(2000);
  state.warned = true;
  for (const row of [
    speech(16000, 1000),
    speech(17000, 2000),
    speech(30000),
    speech(16000).replace('"system"', '"user"'),
    '"voice_call_talk" malformed',
  ])
    state.observe(row, 18000);
  expect(state.last).toBe(2000);
  expect(state.warned).toBe(true);
  state.observe(speech(17000), 18000);
  expect(state.warned).toBe(false);
  expect(state.due(556999)).toBe(false);
  expect(state.due(557000)).toBe(true);
});

function voice(args: string) {
  return {
    command: "voice",
    args,
    origin: { kind: "composer" as const },
    presentation: { isFullscreen: false, columns: 80 },
  };
}

function setup(on: On) {
  const clock = mock.clock(on);
  const w = { clock, pid: "700", log: "", plays: [] as string[][], checks: 0 };
  on("command.run", (_$, e) => ({ text: e.args }));
  on("session.info", () => ({
    value: { isHosted: false, isWorkspaceRemote: false, transcriptPath: "/tmp/s.jsonl" },
  }));
  on("process.hookEnv", () => ({ value: { CLAUDE_PID: "123" } }));
  on("process.run", (_$, e) => {
    const argv = e.argv;
    let stdout = "";
    if (argv[0] === "/usr/bin/pgrep" && argv[1] === "-P" && argv[2] === "123") {
      w.checks++;
      stdout = w.pid;
    }
    if (argv[0] === "/usr/bin/pw-dump") stdout = JSON.stringify(route);
    if (argv[0] === "/usr/bin/pw-play") w.plays.push([...argv]);
    return {
      value: {
        exitCode: 0,
        stdout,
        stderr: "",
        isStdoutTruncated: false,
        isStderrTruncated: false,
      },
    };
  });
  on("fs.stat", () => ({
    value: {
      kind: "file",
      isLink: false,
      mtimeMs: 0,
      size: new TextEncoder().encode(w.log).length,
    },
  }));
  on("fs.read", (_$, e) => ({
    value: new TextDecoder().decode(new TextEncoder().encode(w.log).slice(e.offset)),
  }));
  on("ui.log", () => ({ value: undefined }));
  return w;
}

test("silent from start, one chime per stretch, re-arm after a delayed speech row", async ($, on) => {
  const w = setup(on);
  const result = await $.command.run(voice("call"));
  expect(result.text).toBe("call");
  await w.clock.advance(539999);
  expect(w.plays).toHaveLength(0);
  await w.clock.advance(1);
  expect(w.plays).toHaveLength(1);
  expect(w.plays[0]?.slice(1, 5)).toEqual([
    "--target",
    "51",
    "-P",
    "{ node.dont-fallback = true, node.dont-reconnect = true }",
  ]);
  await w.clock.advance(20000);
  expect(w.plays).toHaveLength(1);
  w.log += '"雪"\n' + speech(560000, 550000);
  await w.clock.advance(5000);
  w.log += "\n";
  await w.clock.advance(524999);
  expect(w.plays).toHaveLength(1);
  await w.clock.advance(1);
  expect(w.plays).toHaveLength(2);
});

test("stop checking on hangup or a replaced helper", async ($, on) => {
  const w = setup(on);
  await $.command.run(voice("call"));
  await w.clock.advance(5000);
  w.pid = "701";
  await w.clock.advance(540000);
  expect(w.checks).toBe(2);
  await $.command.run(voice("call"));
  await $.command.run(voice("hangup"));
  await w.clock.advance(540000);
  expect(w.checks).toBe(2);
  expect(w.plays).toHaveLength(0);
});

test("an unsuccessful dial stops polling and other voice commands leave it off", async ($, on) => {
  const w = setup(on);
  w.pid = "";
  await $.command.run(voice("call"));
  await w.clock.advance(60000);
  expect(w.checks).toBe(6);
  await $.command.run(voice("mute"));
  await w.clock.advance(540000);
  expect(w.checks).toBe(6);
  expect(w.plays).toHaveLength(0);
});

test("speech arriving just before the warning postpones it even across split writes", async ($, on) => {
  const w = setup(on);
  await $.command.run(voice("call"));
  await w.clock.advance(535000);
  w.log = '"雪"\n' + speech(539000);
  await w.clock.advance(5000);
  expect(w.plays).toHaveLength(0);
  w.log += "\n";
  await w.clock.advance(539999);
  expect(w.plays).toHaveLength(0);
  await w.clock.advance(1);
  expect(w.plays).toHaveLength(1);
});
