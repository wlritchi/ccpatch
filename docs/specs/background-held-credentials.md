# Extra credentials for background agents on Claude Code 2.1.337

Status: approved, 2026-12-14.

## Problem

Up to Claude Code 2.1.336, the `background-provider-environment` patch set
sends a provider environment snapshot with each authenticated socket dispatch.
The daemon gives this snapshot to the worker as a transient value and never
saves it in job state. Claude Code 2.1.337 reimplemented the background
environment, and that patch set now stops at `max_version=(2, 1, 337)`. On
2.1.337, background agents get only what stock Claude Code sends them, so these
features do not work in background agents:

- numbered Anthropic accounts (`CLAUDE_CODE_OAUTH_TOKEN_<N>`,
  `anthropic<N>:<model>`)
- the OpenAI proxy (`openai:*` models)
- the Kimi, Z.ai and MiniMax providers

2.1.337 is the last upstream release with JavaScript source. This design covers
2.1.337 only. Versions up to 2.1.336 keep the existing patch set.

## Requirements

These requirements come from the user on 2026-12-14.

- **Credentials.** The design carries these to background agents:
  - every nonblank `CLAUDE_CODE_OAUTH_TOKEN_<N>`
  - the `tokenEnv`, `baseURLEnv` and `availabilityEnv` keys of each ccpatch
    provider definition. Today these are `CC_OPENAI_PROXY_AUTH_TOKEN`,
    `CC_OPENAI_PROXY_EFFECTIVE_URL`, `CC_OPENAI_AVAILABLE`, `CC_KIMI_AUTH_TOKEN`,
    `CC_ZAI_AUTH_TOKEN` and `CC_MINIMAX_AUTH_TOKEN`.

  This document calls these the *extra credentials*. Upstream's own provider
  keys stay with upstream's mechanism.
- **Never on disk.** No extra credential value goes into `state.json`,
  `roster.json`, the sign-in records, dispatch files or logs.
- **Not to tool children.** Tool child processes of a background agent do not
  inherit the extra credentials.
- **Authenticated socket only.** Values travel only over the daemon control
  socket with the daemon control key, and over the claim socket with the claim
  key. They never travel in argv or in files.
- **Daemon holds the values in memory.** The daemon keeps the latest values in
  memory, so respawns work without a client. The values end with the daemon
  process.
- **Newest wins.** Each dispatch replaces the values that the daemon holds. New
  and respawned workers use the replaced values. Running workers keep the
  values that they started with.

## How 2.1.337 works

These facts come from the extracted 2.1.337 source. Minified names are from that
build. The patch finds them by shape, not by name.

- **Client snapshot.** The dispatch builder (`bn`) builds `d.env` from:
  - the `wan` allowlist, which has no credential or base-URL keys
  - the current endpoint and its companions (`Ct`)
  - a credential *pin*, `CLAUDE_BG_SESSION_CREDENTIAL`

  It also builds `d.reattachEnv`.
- **Pins.** A pin is `kind:nonce:scrypt(secret)`. Before a dispatch, the client
  asks the daemon (`check-credential`) whether the daemon's own `process.env`
  holds the same primary credential. The client refuses the dispatch if it does
  not. On a respawn, the daemon refuses a pin-kind mismatch against
  `sign-in/<short>`, and the client reports `sign_in_unknown`.
- **Daemon env.** A transient daemon inherits the env of the client that starts
  it (`Ae()`, from the pre-settings launch snapshot). That env keeps
  `CC_*` and `CLAUDE_CODE_OAUTH_TOKEN_<N>`. Nothing changes the daemon's env
  later.
- **Worker env.** `we(job, …)` starts from the daemon's `process.env`, overlays
  `d.env`, and then removes keys by upstream's rules. `we` builds the env for a
  fresh spawn, a respawn and the claim frame of a prewarmed spare. A spare
  starts with `Ci()`, which is the daemon env minus some keys. The claim frame
  then sends the job env as one JSON line on the claim socket, behind
  `claimAuth`. The spare applies it with `Object.assign(process.env, …)`.
- **Persistence.**
  - `state.json` keeps only the `wan` allowlist.
  - `roster.json` keeps `cappedDispatch()`. This drops `reattachEnv` and the
    endpoint keys, but **keeps every other `d.env` key**.
  - So an extra credential in `d.env` would be written to disk.
- **`d.reattachEnv`.** This field travels only over the socket when it has a key
  outside `cZn`:
  - such a key also makes the client use the socket before it has seen the
    daemon
  - if the socket dispatch fails, the dispatch file leaves the key out and warns
    with the key name only
  - it is never persisted
  - the daemon applies only keys in the `I` allowlist to a worker
- **Tool children.** `hi()` builds the env of a tool child. If any key in
  `process.env` matches the secret predicate (`t3t`), it removes every matching
  key. ccpatch's `multi-provider-sdk` set already adds
  `CLAUDE_CODE_OAUTH_TOKEN_<N>` to `t3t`. The `CC_*` tokens do not match
  `t3t` today, in the foreground or in the background.

The extra credentials do not interact with pins. `check-credential`,
`sign-in/<short>` and `sign_in_unknown` look only at the primary credential
keys (`ANTHROPIC_API_KEY`, `ANTHROPIC_AUTH_TOKEN`, `CLAUDE_CODE_OAUTH_TOKEN` and
the federation keys). This design does not change them.

## Design

The design adds a new patch set, `background-held-credentials`, with
`min_version=(2, 1, 337)` and no upper bound. Releases after 2.1.337 have no
JavaScript source, so later versions fail at extraction, before patching.

The key set is generated in Python from the provider definitions
(`tokenEnv`, `baseURLEnv`, `availabilityEnv`) and the numbered-account pattern.
A new provider is then carried with no further change.

### 1. Client: send the values in `reattachEnv`

In the dispatch builder, append the extra credentials of the client's
`process.env` to `d.reattachEnv`, followed by the marker
`CCPATCH_BG_CREDENTIALS=1`. Blank values are left out.

- The marker tells the daemon that the dispatch carries the client's complete
  set, so keys that are absent are removed.
- A client with `CLAUDECODE` or `CLAUDE_CODE_CHILD_SESSION` set does not send
  the marker. Such a client runs in a tool or hook environment of a session,
  for example `claude --bg` in a Bash tool or `hyperspace launch`. Section 4
  removes the tokens from that environment, so its set is not complete. Without
  the marker, the daemon adds the client's values to the map and removes none.
  Without this rule, each background launch from a tool would remove the
  numbered accounts from the daemon. Upstream uses the same two variables to
  find a client that a session started.
- The values come from `process.env`, which is what the dispatching session
  itself uses.
- This applies to every dispatch source, also to `exec` launches and to client
  respawns.
- The marker is outside `cZn`, so every patched dispatch uses the socket. This
  includes a dispatch with no extra credentials. Upstream already uses this
  rule for its own socket-only reattach keys.

If the socket dispatch fails, upstream writes the dispatch file without these
keys and warns with their names. The daemon then keeps the values that it
already holds. This is the only possible result without the socket. Stock
Claude Code uses the same rule for its own reattach values.

### 2. Daemon: hold the values in memory

Add a daemon-only variable, `globalThis.__ccHeldCredentials`, which is a frozen
`{key: value}` map. It is a global because the control server and the worker
code are in different bundle modules.

- **At daemon start**, in the control-server setup next to
  `holdsCredential:HWd(process.env)`:
  - copy the extra credentials from the daemon's `process.env` into the map
  - delete those keys from `process.env`

  A daemon started by a ccpatch client thus starts with that client's values.
  Its own child processes, such as git probes, do not inherit them.
- **In the authenticated `dispatch` case**, after the `j6(auth, controlKey)`
  check:
  - remove every extra-credential key and the marker from `g.d.reattachEnv`
  - if the marker is present, replace the map with the removed values
  - if the marker is absent, add the removed values to the map. A provider's
    `baseURLEnv` or `availabilityEnv` value is added only if the same dispatch
    also carries that provider's `tokenEnv`. Otherwise such a dispatch could
    send a held token to a different URL.

  The job handle's in-memory `dispatch` then holds no copy, and the map is the
  daemon's only copy. The change occurs after the stale-socket check, so a
  dispatch that the daemon drops does not change the map.
- A dispatch without extra-credential keys and without the marker leaves the
  map unchanged. Examples are an internal redispatch, a dispatch file, and a
  dispatch from an unpatched client.

### 3. Worker env: overlay the held values

At the end of `we()`:
- delete every extra-credential key from the env that `we()` built
- copy in `globalThis.__ccHeldCredentials`, except for an `exec` job. An `exec` job runs a
  command, not Claude Code, so it gets no held values.

`we()` builds the fresh-spawn env, the respawn env and the claim frame. So every
new and respawned worker gets the newest held values, and no key can come from
`d.env` or from the daemon's start env. In `Ci()`, which builds a spare's
startup env, delete the extra-credential keys. A spare then gets the values
only in its claim frame.

### 4. Tool children: extend the secret predicate

Extend the `multi-provider-sdk` patch that adds `CLAUDE_CODE_OAUTH_TOKEN_<N>` to
`t3t`, so that it also matches each provider `tokenEnv` key. `hi()` then removes
these keys from every tool child env, in foreground and background sessions.

- The existing patch matches both the 2.1.301 and 2.1.337 shapes of `t3t`, so
  the change applies to every version.
- The URL and availability keys are not secrets. They stay, as they do for
  numbered accounts now.
- A nested `claude` in a Bash tool still gets the OpenAI proxy: the launcher
  reads the managed bearer from its token file again. A nested `claude` does
  not get the Kimi, Z.ai and MiniMax tokens, as it already does not get the
  numbered tokens.

Other child processes, such as hooks, MCP servers and the status line command,
use their own env builders. They keep stock behavior.

## Behavior

| Case | Result |
| --- | --- |
| Dispatch from a ccpatch session | Daemon map = client's set; worker gets it. |
| Respawn by the daemon (crash, upgrade, roster adoption) | Worker gets the current map. |
| Daemon restarted by a client | Map = that client's start env, then newest dispatch. |
| Client without `CLAUDE_CODE_OAUTH_TOKEN_2` dispatches | Account 2 is removed from the map. Later respawns of other jobs that use account 2 fail with the stock missing-token error, without fallback. |
| `claude --bg` from a Bash tool | Its values are added to the map; nothing is removed. |
| `exec` job | No extra credentials. |
| Socket dispatch fails, file fallback | Map unchanged; warning names the keys. |
| Primary credential pin mismatch | Stock refusal, unchanged. |
| Tool child of any session | No `CLAUDE_CODE_OAUTH_TOKEN_<N>`, no provider `tokenEnv` keys. |

The fourth row follows from "newest wins". Removing a key means that a revoked
or deleted token does not stay in the daemon.

## Patches and fail-loud anchors

Every patch requires exactly one match, and raises `PatchError` otherwise:

1. `send-held-credentials-in-reattach-env`: anchor
   `reattachEnv:{...c,...!o?.exec&&{...`.
2. `hold-credentials-at-daemon-start`: the control-server setup with
   `holdsCredential:<fn>(process.env)`.
3. `accept-held-credentials-on-dispatch`: `case"dispatch":if(!<j6>(<g>.auth,<key>))return <x>(…);`.
4. `overlay-held-credentials-on-worker-env`: the return of
   `function <we>(e,s,n,h,a){let o={...process.env};…`.
5. `strip-held-credentials-from-spare-env`: `function <Ci>(e){let s=…({...process.env}));`.

`verify_absent` checks fail if the unpatched daemon setup or worker-env return
is still present after patching. `verify_present` checks fail if the
extra-credential code is missing after patching.

These facts were confirmed in the 2.1.337 source:

- The claim-frame receiver and the `reattachEnv` schema (`l_s`, `Q`) drop
  only:
  - names that are not valid
  - values that are not strings
  - values that contain NUL

  The warning names the key, not the value.
- No log line prints `reattachEnv` values. The file-fallback warning prints key
  names only.
- `roster.json` gets `cappedDispatch()`, which drops `reattachEnv`.
  `adopt` deletes `reattachEnv`. Daemon-internal respawns set it to
  `void 0`. The dispatch file filters it to `cZn`.

## Tests

- Unit tests in `tests/ccpatch/test_background_held_credentials_337.py`. They
  run node on minimal excerpts of each anchor:
  - the client adds the values and the marker
  - the daemon replaces the map with the marker, merges without it, and
    strips the keys from `reattachEnv`
  - `we` overlays the map and removes stale keys from `d.env` and the daemon
    env
  - the spare env has no keys
  - the startup capture deletes the keys from `process.env`
  - `t3t` matches the provider token keys
- A native test gated on `CCPATCH_337_SOURCE` applies the set to pristine
  2.1.337. It checks the markers and runs `node --check` on the changed modules.
- Tests of version selection:
  - the set is in `default_patch_sets((2, 1, 337))` and later versions
  - it is absent at 2.1.336 and earlier
  - `background-provider-environment` is unchanged there
- **Host smoke test of the built executable:**
  - start a fresh daemon from a session with `CLAUDE_CODE_OAUTH_TOKEN_1` and
    the proxy variables
  - dispatch a background agent on `anthropic1:…` and one on an `openai:*`
    model
  - check that `state.json`, `roster.json` and the daemon log under the job and
    daemon dirs do not contain any token value
  - check that `env` in the agent's Bash tool shows no token
  - kill the worker and check that the respawn still works
  - check that a dispatch with a changed token value replaces the old value

## Release

- Bump the revision (`.postN`) in `pyproject.toml`.
- Update the README sections "Additional Anthropic accounts" and the background
  agent notes to describe the held values and the newest-wins rule.
