import type { On } from "claude-code";

// The 2.1.337 policy. A forge hostname is exempt only in a URL and only
// with two further labels. Check the rest of the URL too (e.g. /git/refs).
const gitName =
  /(?<![a-z0-9])git(?![a-z0-9])(?<!:\/\/git)|(?<=:\/\/)git(?![a-z0-9]|\.[a-z0-9-]+\.[a-z])/i;
const shells = new Set([
  "bash",
  "sh",
  "dash",
  "zsh",
  "mksh",
  "ksh",
  "ash",
  "hush",
  "rbash",
  "fish",
  "tcsh",
  "csh",
  "rsh",
  "busybox",
  "toybox",
  "wsl",
  "su",
  "runuser",
  "cmd",
  "powershell",
  "pwsh",
]);
const commandFlag = /^(?:-\w*c\w*|\/{1,2}[ckr]|--(?:session-)?command(?:=.*)?)$/i;
const parser = "@shfmt@";
const failed = {
  deny: "ccpatch could not check nested shell text in this worktree. Run a plain command.",
};

// shfmt --to-json. Read only literal argv, never evaluate expansions. A
// computed argument makes the check fall back to the original source.
type Word = { Parts: Part[] };
type Part = { Type: string; Value: string; Dollar?: boolean; Parts?: Part[] };

function literal(parts: Part[], quoted = false): string | undefined {
  let value = "";
  for (const part of parts) {
    if (part.Type === "Lit") {
      value += part.Value.replace(quoted ? /\\([$"\\\x60\n])/g : /\\(.)/gs, (_, ch) =>
        ch === "\n" ? "" : ch,
      );
    } else if (part.Type === "SglQuoted" && !part.Dollar) {
      value += part.Value ?? "";
    } else if (part.Type === "DblQuoted" && !part.Dollar) {
      const text = literal(part.Parts ?? [], true);
      if (text === undefined) return;
      value += text;
    } else return;
  }
  return value;
}

function nested(args: Word[], source: string, stdin: boolean): boolean {
  const argv = args.map((word) => literal(word.Parts));
  const name = (arg: string | undefined) =>
    arg
      ?.split(/[/\\]/)
      .pop()
      ?.replace(/\.exe$/i, "") ?? "";
  if (/^git(?:\.real|-[a-z][\w~-]*)?$/i.test(name(argv[0]))) return false;
  return argv.some((arg, index) => {
    const program = name(arg);
    if (!shells.has(program.toLowerCase())) return false;
    const rest = argv.slice(index + 1);
    const flag = rest.findIndex((word) => word !== undefined && commandFlag.test(word));
    if (flag >= 0 || (index === 0 && /^(?:powershell|pwsh)$/i.test(program))) {
      return rest.slice(Math.max(0, flag)).some((word) => gitName.test(word ?? source));
    }
    // A shell reading stdin can receive the text through a pipe, heredoc
    // or here-string. The old guard checked the whole line in that case.
    return stdin && rest.every((word) => word?.startsWith("-")) && gitName.test(source);
  });
}

// shfmt 3.13 encodes operators as numbers, 3.15 as strings.
const pipes = new Set([13, 14, "|", "|&"]);
const heredocs = new Set([71, 72, 73, "<<", "<<-", "<<<"]);

export function refusesNestedGit(tree: unknown, source: string, stdin = false): boolean {
  // Calls can also be inside a compound command or command substitution.
  if (!tree || typeof tree !== "object") return false;
  if ("Type" in tree && tree.Type === "CallExpr" && "Args" in tree && Array.isArray(tree.Args)) {
    if (nested(tree.Args, source, stdin)) return true;
  }
  const pipe =
    "Type" in tree &&
    tree.Type === "BinaryCmd" &&
    "Op" in tree &&
    pipes.has(tree.Op as string | number);
  const redirected =
    "Redirs" in tree && Array.isArray(tree.Redirs) && tree.Redirs.some((r) => heredocs.has(r.Op));
  return Object.entries(tree).some(([key, child]) =>
    refusesNestedGit(
      child,
      source,
      (key === "Y" && pipe) || (key === "Cmd" && (redirected || stdin)),
    ),
  );
}

// Avoid starting a parser for ordinary Git commands. Keep command
// separators, including newlines, but join escaped line continuations.
export function mayPassGit(source: string): boolean {
  const flat = source.toLowerCase().replace(/\\\n|['"\\]/g, "");
  return flat.includes("git") && flat.split(/[^a-z]+/).some((word) => shells.has(word));
}

export function registerWorktreeNestedGit(on: On): void {
  // tool.run sees the final, pinned input after the permission checks.
  // Only deny or pass through unchanged. Never issue an allow decision.
  on("tool.run", { tool: "Bash" }, async ($, e, next) => {
    if (e.tool !== "Bash") return next(e);
    if (!mayPassGit(e.command)) return next(e);
    if (!e.agentId && (await $.env.get("CLAUDE_CODE_SESSION_KIND")) !== "bg") return next(e);
    const path = e.agentId ? await $.session.cwd() : await $.session.root();
    const copy = await $.vcs.detect({ path });
    if (!copy || copy.vcs !== "git" || copy.mainRoot === copy.root) return next(e);
    if (!parser.startsWith("/")) {
      return {
        deny: "ccpatch needs the built ccpatch-plugin to check nested shell text. Run a plain command.",
      };
    }
    const result = await $.process.run([parser, "-ln=bash", "--to-json"], {
      stdin: e.command,
      timeoutMs: 2000,
    });
    if (result.exitCode !== 0 || result.isStdoutTruncated) return failed;
    const tree = JSON.parse(result.stdout);
    if (tree.Type !== "File" || !Array.isArray(tree.Stmts)) return failed;
    if (refusesNestedGit(tree, e.command)) {
      return {
        deny: "ccpatch refused nested shell text naming git. Run the plain command inside this worktree.",
      };
    }
    return next(e);
  }).catch((_$, e, next) => (next.called ? next(e) : failed));
}
