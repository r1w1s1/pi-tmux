# Interactive prompt regression tests

This suite protects pi-tmux against the failure described in
[Herdr #4143](https://github.com/herdrdev/herdr/issues/4143): a blocking extension
UI dialog must report `waiting`, not remain `working`.

It loads the **unchanged production extension** into a real Pi TUI on a private
tmux server. It tests both the `@pi_tmux_state` pane option and the expanded
status-bar format from `pi-tmux.conf`. No Herdr installation is involved.

## Run

Requirements: Python 3.9+ (standard library only), `pi`, `tmux`, and `sleep` on
`PATH`. No npm install, Python packages, LLM credentials, or external model
service is required. The suite has been exercised on Linux with Pi 1.8.0,
tmux 3.8, and Python 3.14.10. Other versions/platforms are not yet verified;
Pi must support the CLI options and extension APIs used by the fixtures.

From the repository root:

```sh
python3 tests/run.py
python3 tests/run.py --keep
```

The first command removes temporary artifacts on success. `--keep` preserves
them and prints their directory. Failures always preserve artifacts and return
exit status 1. CLI/dependency errors return 2. A successful run prints 17 prompt
case passes plus a shutdown pass and returns 0. Expect roughly 10–30 seconds on
the tested system; each checkpoint has a 15-second deadline, not a performance
requirement.

The runner may also be invoked by absolute path from another directory.
To check a different revision or a disposable negative-control copy:

```sh
python3 tests/run.py --extension /absolute/path/to/pi-tmux.ts --keep
```

The status-bar configuration still comes from this checkout.

## Coverage and expected transitions

Every active case starts from `idle` or the previous `completed` state.
`agent_start` must publish `working` before the fixture opens its dialog.

| Cases | Expected pane states |
| --- | --- |
| `select`, `confirm`, `input`, `editor`, `custom`: accept and cancel (10) | `working → waiting → working → completed` |
| Permission confirmation in a `tool_call` hook: approve and decline (2) | `working → waiting → working → completed` |
| Confirmation automatically dismissed by timeout (1) | `working → waiting → working → completed` |
| Slash-command selection before any agent run (1) | `idle → waiting → idle` |
| Slash-command selection after completion (1) | `completed → waiting → completed` |
| Slash-command custom UI cancelled after completion (1) | `completed → waiting → completed` |
| Answer a selection, then abort the subsequent model request (1) | `working → waiting → working → idle` |
| Graceful shutdown | State and owner options removed; Pi label disappears |

Each prompt case also checks:

- An unanswered dialog stays `waiting` for a short observation window.
- Exactly one `ui_prompt_start` and matching `ui_prompt_end` are emitted, with
  the expected prompt kind.
- The fixture receives the intended answer (`A`, approval, rejection, or
  cancellation). Merely closing a dialog is not enough to pass.
- The status-bar label agrees with the pane state at every expected checkpoint.

Cancelling or declining a dialog is not the same as aborting the agent. The
fixture continues after a cancelled dialog, so its final state is `completed`.
Only the explicit agent-abort case expects `idle`.

## How it stays deterministic and isolated

`run.py` supplies a tiny OpenAI-compatible streaming endpoint bound only to
`127.0.0.1` on an ephemeral port. It emits a scripted `question` tool call,
then a fixed final response. The driver explicitly releases each response:

1. Hold the first model request until `working` is verified.
2. Release the tool call; verify the real blocking UI and `waiting` state.
3. Answer/cancel the UI, or let its timeout expire.
4. Hold the follow-up model request until resumed `working` is verified.
5. Release the final response and verify `completed`, or abort and verify `idle`.

These barriers avoid relying on model speed or arbitrary delays to catch
transitions. Polling is used only by the test driver, not by pi-tmux.

`fixtures/prompts.ts` registers the harmless question tool, a confirmation hook,
idle UI commands, and a lifecycle event recorder. It does not synthesize
`ui_prompt_*` or agent lifecycle events and never writes tmux status options.

Every run creates a fresh temporary HOME, Pi agent directory, cwd, settings,
and tmux socket. The child environment is allowlisted: user credentials,
`PI_*` session/hook settings, and user configuration are not inherited. Pi runs
with startup network operations, extension discovery, MCP, skills, context
files, prompt templates, and session persistence disabled. Only the two explicit
extensions and the `question` tool are loaded. The model key is a dummy value
used exclusively for the local stub.

Cleanup stops the HTTP server and **only the private test tmux server**, also
on failure, Ctrl+C, or SIGTERM. It never installs extensions or changes the
user's tmux/Pi settings. SIGKILL cannot run cleanup.

## Evidence and diagnosis

Retained directories contain:

- `versions.json`: Pi and tmux versions.
- `launch.txt`: the exact Pi command, with no real credentials.
- `states.jsonl`: timestamped expected-state checkpoints and expanded bar labels.
- `events.jsonl`: actual Pi lifecycle events and fixture answers.
- `*-waiting.txt`, `*-after.txt`: pane screen captures.
- `*-failure.txt`: the pane at failure, when capture was possible.

A timeout reports the case, expected checkpoint, and last pane state. Inspect
its screen capture for extension loading errors or unexpected dialogs. Files
live outside the repository; remove retained evidence when no longer needed.

## Focused publisher and ownership regression tests

Run the focused tests with Node.js 22.19+ (the minimum required by Pi 1.8.0):

```sh
node --test tests/publish.test.mjs
```

These tests import `pi-tmux.ts` directly using Node's built-in TypeScript
support. No transpiler, installed npm package, real tmux server, model, or Pi
process is needed. Pi's event registration and `exec` boundary are faked;
startup ownership tests also stub `process.kill`. The production implementation
is not copied or rewritten.

The race test resolves a controlled `exec` promise and schedules an event at
the worker-completion boundary using microtasks. It asserts that `waiting` is
published without a subsequent event rescuing it. The original implementation
fails deterministically, leaving `working`. `setImmediate` only drains the
microtask queue; no elapsed-time sleeps or probabilistic stress loop are used.

Startup ownership cases seed pane options before emitting `session_start`.
Node's built-in test mocks make `process.kill(pid, 0)` return success (live
owner), throw `ESRCH`, or throw `EPERM`, and restore the method after each test.
No real signal/probe is sent and no PID is assumed absent.

- `ESRCH`: reclaim through the previous-owner guard, verify the claim by
  readback, publish `idle`, then allow normal work and shutdown cleanup.
- Live owner or `EPERM`: preserve both pane options; subsequent work, prompt,
  and shutdown events must neither publish nor clear another instance's state.
- Malformed owner (`lixo` or `123:XYZ`): do not probe a PID or change pane options.
- Initial `show-options` failure (nonzero exit or rejected promise): do not
  probe a PID, claim ownership, publish, or clear pane options.
- Claim contention: pause the claim and change the owner either before its
  atomic comparison or after a successful claim but before readback. Both
  cases must leave the losing instance disabled, including during shutdown.

The live-owner behavior also describes PID reuse: a successful probe cannot
identify whether the PID still belongs to the original process. These tests
control the probe result; they do not reproduce kernel-level PID reuse.

The other tests verify coalescing while a write is pending, no-op recovery,
nonzero and rejected `exec` results without automatic retry loops, guarded
writes/cleanup after ownership changes, and shutdown during a pending write.
Six compaction cases check that an active response's success/error survives
compaction cancellation, real compaction failures still report error, agent
abort still settles idle, and manual compaction cancellation/failure keeps its
existing behavior.

The fake models the owner comparison but does not verify tmux's implementation
of that comparison. Keep running the real-TUI suite as well. Reproducing the
scheduler interleaving here does not establish how often it occurs in Pi.

## Real auto-compaction cancellation

```sh
python3 tests/compaction.py
```

This reuses the real-TUI harness with a small compaction threshold and an extra
fixture that cancels compaction. It verifies actual `session_compact_failed`
events with `aborted=true` during a run, followed by `agent_settled` with
`aborted=false` and a `completed` label. No summary request or external model
is needed. It always prints a retained evidence directory; no user settings
are changed.

## Optional performance measurement (Linux)

```sh
python3 tests/benchmark.py
```

This uses the same local stub and real Pi/tmux processes, with three paired
runs with/without the production extension and alternating order. Each run
samples two seconds of idle, working (waiting on the local model), waiting for
user input, and completed states, and performs ten question/answer cycles.
It retains raw results and a summary in a printed temporary directory.

- CPU is from `/proc` ticks, as percent of one core. RSS is the Pi process's
  resident memory, not the extension's retained heap. Summaries use medians
  across three runs. Short samples and JIT/allocator behavior are noisy;
  small CPU/RSS differences are not reliable isolated extension costs.
- Workload CPU includes the held phases and ten cycles, excluding startup and
  shutdown. Child CPU comes from Pi's waited-for children and is tick-quantized.
- Both modes have the same event observer. The enabled mode also times the
  real `pi.exec` boundary. Counts cover integration tmux clients only: four at
  startup, four per question cycle, one for cleanup, and none during stable
  observation windows. Observer overhead is included in the measurements.
- Publication latency is event notification to successful tmux client return,
  an upper bound on the pane-option update, not status-bar repaint latency.
  Startup is excluded; p95 uses nearest rank. Client duration includes process
  startup and IPC. These are measurements, not performance pass/fail limits.

## Known limitations

- This reproduces the same core UI lifecycle as the Herdr report, not Herdr or
  the third-party `pi-code`/`pi-automode` packages themselves.
- The real-TUI suite covers blocking extension UI, not ordinary assistant
  questions or every built-in dialog. RPC/print modes, nesting/overlap, reload,
  general compaction/retry/error handling, ownership contention, tmux failures,
  and remote sessions are not covered by that suite. The separate compaction
  test covers automatic cancellation only.
- Checks use controlled stable checkpoints, not an exhaustive trace of every
  intermediate write. Sub-poll-interval glitches and all possible concurrency
  interleavings are outside its guarantees. It does not simulate an hour-long
  wait.
- The expanded status-bar format is checked, not terminal pixels, colors, or
  subjective visual appearance.
- The allowlisted environment and local provider prevent dependence on real
  services/credentials; they are not an OS-level network or security sandbox.
- Tests require local loopback TCP and Unix sockets. A heavily loaded host can
  exceed checkpoint deadlines. Long custom temporary-directory paths can also
  exceed the platform's Unix-socket path limit.
