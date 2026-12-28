# Voice call chime for stock Claude Code

This Linux prototype plays one local chime after nine minutes of silence
on a `/voice call`. Speech starts another nine-minute interval. The stock
wrapper leaves this plugin off. Keep using the external watcher for normal
calls. Enabling both on the same output can play two warnings.

To try it on a machine without a watcher, run this from the checkout,
then enter `/voice call` in the new session.

```sh
claude --plugin-dir "$PWD/experiments/voice-chime"
```

Start a fresh session without the flag to go back. The prototype uses the
host's `/usr/bin/pgrep`, `/usr/bin/pw-dump`, `/usr/bin/pw-play` and
`/usr/share/sounds/freedesktop/stereo/message.oga`. It needs a local
transcript and a direct PipeWire link from the helper to a single sink.
It skips ambiguous routes and disables fallback to other outputs.

## How it works

The mod observes the `voice` command and leaves its result intact. During a
call it checks every five seconds for a `--voice-call-helper` child of the
session's `CLAUDE_PID` and reads new complete lines from the main transcript.
It counts silence from the command until the first `system/voice_call_talk`
row, then from the latest `origin.saidAt` on either side of the conversation,
falling back to the row timestamp. It stops on `/voice hangup`, session end
or helper exit. A helper that takes over 30 seconds to appear can be missed.
Load the mod before dialing. It does not discover calls already in progress.

The deadline is an estimate. Transcript writes can lag speech and the
service's rules can change. In the 2.1.358 Linux arm64 executable the voice
disconnect table maps WebSocket close 4008 and a fatal `idle_timeout` to
`idle`. The UI renders that cause as “Call ended after a long silence.”
The helper's network path checks have a separate timeout. The mod makes
no changes to the call, microphone, service traffic or timeout.

## Verification

From the repository root, run these against the stock executable.

```sh
result-stock/libexec/claude-code/claude plugin validate experiments/voice-chime
result-stock/libexec/claude-code/claude plugin test experiments/voice-chime
```

On upgrades, check that the command hook still fires, the helper is a
direct child, the speech records retain their timestamps and the helper
still owns the PipeWire output stream. In a real call, allow nine minutes
of silence, check for one chime on the call output, then speak and check
that the warning re-arms. A call that ends early should leave no timer.

### Stock 2.1.358 trial on Linux arm64

On 2026-12-28, an isolated foreground session placed a real call with
ALSA null capture and playback routed to a private PipeWire sink. The
timer armed at 12:26:54.710 UTC. The mod launched `pw-play` once at
12:35:55.049, and the sink monitor recorded a single 0.31-second sound.
The session logged “Call ended after a long silence.” at 12:36:55.882,
60.83 seconds after playback started. Polling stopped on the next check.

This verifies the silent-call path through the virtual output. Speech
resets were tested with the plugin test clock. The debug log did not
report a wire close code for this call.
