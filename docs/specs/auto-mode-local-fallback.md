# Auto mode when a server review is missing

On Linux arm64 and amd64, stock 2.1.358 can already continue after a completed
response omits the entire review. The client issues its own Messages
request for the pending action and obeys the result. "Local" describes
who starts the review. The classifier still needs model access and can
incur charges.

Keep the native decision. A mod that supplied its own permission decision
could override a refusal, miss a changed input or lose the client's retry
state. No change to the stock wrapper, plugin, defaults or proxy is needed
for the supported fallback.

## What the old patch did

In the pinned 2.1.337 source, the first-party `arbiter` considers a missing
result or an unsupported session eligible for local review. The
[patch](../../src/ccpatch/patches.py) replaces the `tengu_quiet_lantern`
read (default true) with true. It leaves the verdict parser, permission
checks, local classifier, session state and backoff in place. The alternate
`arbiterWithLocalFallback` path for a custom URL has a different predicate.
That explains why testing only a gateway cannot establish what the patch
changes.

The difference is observable with a synthetic false value in the test
cache. Pristine 2.1.337 and stock 2.1.358 deny and back off on a missing
review. Patched 2.1.337 requests local review. There is no evidence that a
live account with this switch off is entitled to fallback. We leave it off
on stock. The old patch also cannot restore a classifier when independent
server-only enforcement applies.

## Loopback results

Tested on 2026-12-27 with an Opus 5 print session, the same Bash command
writing a temporary file, and fake credentials. The native-origin tests
use the default API URL with TLS in a private Linux network and a mock
policy response with empty restrictions. These are client observations.
No Anthropic service authenticated the credentials or granted a plan.

| Response at the native origin                                            | Result when client review is available                                    |
| ------------------------------------------------------------------------ | ------------------------------------------------------------------------- |
| Evaluated, `not_flagged`                                                 | Write succeeds unless a deny rule blocks it                               |
| Evaluated, `flagged`                                                     | Denied without a second opinion                                           |
| No `delta.safeguard_results` or session `unsupported`                    | Sonnet 5 reviews the command. The next model request omits safeguards     |
| Per-call refusal                                                         | Denied without another classifier request                                 |
| Per-call timeout, unavailable review or malformed status                 | Denied with native backoff, the next request still asks for server review |
| Local denial, unreadable answer, refusal or HTTP 403 from the classifier | No write                                                                  |

A completed response with no review differs from a review that failed to
judge the action. See Anthropic's [server-side classifier review](https://code.claude.com/docs/en/permission-modes#server-side-classifier-review).
An ordinary in-directory edit can skip classification. The test checks
the request context, actual classifier traffic, tool result, file contents,
next sampling request and reported backoff against elapsed time. A CLI
exit code alone cannot distinguish a denial from a successful action.

### Why results differ

- With `CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC=1` and no disk flag
  loading, both endpoints denied a missing review without a side request,
  even on patched 2.1.337. This reproduces the earlier loopback result.
- With the same environment and the existing disk flag reader enabled
  against an empty fixture, both endpoints requested classification.
  The native origin also requested it with ordinary startup in the
  isolated network and no real flag service. These fixtures model client
  branches only. Do not change telemetry or inject a flag to obtain review.
- API key, OAuth token and generic bearer fixtures agreed on missing
  reviews under those controlled conditions. The native API key and OAuth
  runs fetched policy limits. The generic bearer run did not. A pending
  policy lookup can change the result, so returning arbitrary JSON for
  every GET does not give a reliable control.
- On a custom URL with the cache fixture, stock also requested a local
  check for an unavailable review and a per-call `unavailable/refused`
  status. A positive mock classifier result could then let the write run.
  This differs from the native origin. The regression cases send negative
  local results for both. Do not substitute a gateway for native routing.

## Repeat on a new pin

From the repository root, build on the target host and use a fresh test
process. The custom URL suite works without binding privileged ports.

```sh
uv sync --locked
nix build .#claude-code-stock -o result-stock
CCPATCH_STOCK_CLAUDE="$PWD/result-stock/bin/claude" \
  uv run pytest -q tests/ccpatch/test_auto_mode_host.py
```

On Linux, also run the default-origin matrix. It needs unprivileged user
namespaces, util-linux, iproute2 and OpenSSL. The script creates a
loopback-only network, private host resolution and an ephemeral test
certificate trusted only by the child. It leaves the host configuration
alone. Run without sudo.

```sh
CCPATCH_STOCK_CLAUDE="$PWD/result-stock/bin/claude" bash tests/auto-mode-direct.sh -q
nix build .#claude-code-patched -o result-patched
CCPATCH_TEST_LEGACY_PATCH=1 \
  CCPATCH_STOCK_CLAUDE="$PWD/result-patched/libexec/claude-code/claude" \
  bash tests/auto-mode-direct.sh -q
```

The legacy test variable changes only the expected result for the false
flag. To compare pristine 2.1.337, use its verified `package/claude`
executable without that variable. Recheck any change in the classifier
model, response syntax, credential selection, session transition or timing.
Investigate a missing review request before updating expectations.

Anthropic [documents the transition to server checks](https://code.claude.com/docs/en/auto-mode-classifier-billing#when-claude-codes-own-classifier-requests-end)
on February 16, 2027. Access can end earlier. Where review is unavailable,
keep the denial or use manual review. For package rollback, follow
[Switching and rollback](../../README.md#switching-and-rollback). Returning
to 2.1.337 cannot restore retired service access.

## Evidence still needed

macOS arm64 still needs a native build and host run. The Linux
namespace script does not run on macOS. For production confirmation, use
an authorized fresh first-party session for each relevant account and
entry point, including a background worker. Record the version, credential
kind, policy load state, auto mode server status, whether a completed
response naturally lacked review, whether a classifier request started
and was accepted, and the final decision. Retain only redacted observations.
Do not strip verdicts, force the fallback switch, or share transcripts,
tokens or raw logs. An ordinary server-reviewed success alone cannot
establish fallback availability.
