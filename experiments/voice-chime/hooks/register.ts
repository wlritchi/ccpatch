import type { EngineInterface, Register, Timer } from "claude-code";

const WARNING_MS = 9 * 60 * 1000;
const SOUND = "/usr/share/sounds/freedesktop/stereo/message.oga";

type Item = {
  id: number;
  type: string;
  info?: {
    props?: Record<string, unknown>;
    "input-node-id"?: number;
    "output-node-id"?: number;
  };
};

// Target the serial, which unlike a node ID cannot be reused after unplugging.
export function outputSerial(graph: Item[], pid: string): string | undefined {
  const clients = graph.filter(
    (item) =>
      item.type === "PipeWire:Interface:Client" &&
      String(item.info?.props?.["application.process.id"]) === pid,
  );
  const streams = graph.filter(
    ({ info }) =>
      info?.props?.["media.class"] === "Stream/Output/Audio" &&
      clients.some((client) => client.id === info.props?.["client.id"]),
  );
  const sinks = graph.filter(
    ({ id, info }) =>
      info?.props?.["media.class"] === "Audio/Sink" &&
      graph.some(
        (link) =>
          link.type === "PipeWire:Interface:Link" &&
          link.info?.["input-node-id"] === id &&
          streams.some((stream) => stream.id === link.info?.["output-node-id"]),
      ),
  );
  const serial = sinks[0]?.info?.props?.["object.serial"];
  if (
    sinks.length === 1 &&
    typeof serial === "number" &&
    Number.isSafeInteger(serial) &&
    serial > 0
  )
    return String(serial);
}

export class Silence {
  warned = false;
  constructor(public last: number) {}

  observe(line: string, now: number) {
    if (!line.includes('"voice_call_talk"')) return;
    try {
      const row = JSON.parse(line);
      if (row?.type !== "system" || row.subtype !== "voice_call_talk") return;
      const said = Date.parse(row.origin?.saidAt);
      const at = Number.isFinite(said) ? said : Date.parse(row.timestamp);
      if (at > this.last && at <= now) {
        this.last = at;
        this.warned = false;
      }
    } catch {
      // Ignore malformed records. Never log transcript contents.
    }
  }

  due(now: number) {
    return !this.warned && now - this.last >= WARNING_MS;
  }
}

async function helper($: EngineInterface, worker: string) {
  const result = await $.process.run(
    ["/usr/bin/pgrep", "-P", worker, "-f", "(^|/)claude --voice-call-helper( |$)"],
    { timeoutMs: 3000 },
  );
  const pid = result.stdout.trim();
  return result.exitCode === 0 && /^\d+$/.test(pid) ? pid : undefined;
}

class Call {
  timer?: Timer;
  pid?: string;
  busy = false;
  offset = 0;
  silence: Silence;

  constructor(
    readonly started: number,
    readonly worker: string,
    readonly path: string,
  ) {
    this.silence = new Silence(started);
  }

  stop() {
    this.timer?.cancel();
    this.timer = undefined;
  }
}

async function poll($: EngineInterface, call: Call) {
  if (call.busy || !call.timer) return;
  call.busy = true;
  try {
    const pid = await helper($, call.worker);
    const now = await $.clock.now();
    if (!pid || (call.pid && pid !== call.pid)) {
      if (call.pid || now - call.started >= 30000) call.stop();
      return;
    }
    call.pid = pid;
    const file = await $.fs.stat(call.path);
    if (file.isLink || file.kind !== "file") return;
    if (file.size < call.offset) call.offset = 0;
    // Read only complete lines, counting bytes through the final newline.
    while (call.offset < file.size) {
      const length = Math.min(4 * 1024 * 1024, file.size - call.offset);
      const chunk = await $.fs.read(call.path, { offset: call.offset, length });
      const end = chunk.lastIndexOf("\n") + 1;
      if (!end) {
        if (length < 4 * 1024 * 1024) return;
        call.offset += length;
        continue;
      }
      const complete = chunk.slice(0, end);
      for (const line of complete.split("\n")) call.silence.observe(line, now);
      call.offset += new TextEncoder().encode(complete).length;
    }
    if (!call.timer || !call.silence.due(now)) return;
    const dump = await $.process.run(["/usr/bin/pw-dump"], { timeoutMs: 3000 });
    const serial = outputSerial(JSON.parse(dump.stdout), pid);
    if (!serial || (await helper($, call.worker)) !== pid || !call.timer) return;
    call.silence.warned = true;
    const played = await $.process.run(
      [
        "/usr/bin/pw-play",
        "--target",
        serial,
        "-P",
        "{ node.dont-fallback = true, node.dont-reconnect = true }",
        SOUND,
      ],
      { timeoutMs: 5000 },
    );
    $.ui.log(played.exitCode === 0 ? "Played silence warning" : "Silence warning failed", {
      to: "debug",
    });
  } finally {
    call.busy = false;
  }
}

export const register: Register = (on) => {
  let call: Call | undefined;
  on("command.run", { command: "voice" }, async ($, e, next) => {
    const result = await next(e);
    if (e.args.trim() === "hangup") call?.stop();
    if (e.args.trim() !== "call") return result;
    const worker = (await $.process.hookEnv()).CLAUDE_PID;
    const info = await $.session.info();
    if (
      !worker ||
      !/^\d+$/.test(worker) ||
      info.isHosted ||
      info.isWorkspaceRemote ||
      !info.transcriptPath
    )
      return result;
    if (call?.timer && call.pid && call.pid === (await helper($, worker))) return result;
    call?.stop();
    const current = new Call(await $.clock.now(), worker, info.transcriptPath);
    call = current;
    current.offset = (await $.fs.stat(current.path).catch(() => undefined))?.size ?? 0;
    current.timer = $.clock.every(5000, () => {
      void poll($, current).catch(() => $.ui.log("Could not check voice call", { to: "debug" }));
    });
    $.ui.log("Watching for nine minutes of silence", { to: "debug" });
    return result;
  }).catch((_$, e, next) => next(e));

  on("session.end", ($, e, next) => {
    call?.stop();
    return next(e);
  });
};
