import assert from "node:assert/strict";
import { setImmediate as drainMicrotasks } from "node:timers/promises";
import test from "node:test";
import piTmux from "../pi-tmux.ts";

// The production extension is imported unchanged; only external boundaries are faked.
async function setup(t, { owner = "", state = "", start = true } = {}) {
  const saved = { TMUX: process.env.TMUX, TMUX_PANE: process.env.TMUX_PANE };
  process.env.TMUX = "/test/pi-tmux.sock,1,0";
  process.env.TMUX_PANE = "%0";
  t.after(() => {
    for (const [key, value] of Object.entries(saved)) {
      if (value === undefined) delete process.env[key];
      else process.env[key] = value;
    }
  });

  const handlers = new Map();
  const h = {
    owner, state, writes: [], calls: [], pending: [], paused: false, failure: undefined,
    emit(type, event = {}) {
      return handlers.get(type)(event, { mode: "tui", isIdle: () => true });
    },
    finish(request) {
      const { args, resolve, reject, failure } = request;
      if (failure === "throw") return reject(new Error("simulated exec rejection/timeout"));
      if (failure === "nonzero") return resolve({ code: 1, stdout: "" });
      const [condition, commands] = args.slice(-2);
      // Model the atomic server-side owner comparison before any mutation.
      if (condition === `#{==:#{@pi_tmux_owner},${h.owner}}`) {
        if (commands.includes("set-option -pu")) {
          h.owner = "";
          h.state = "";
        } else {
          const match = commands.match(/^set-option -p -t %0 @pi_tmux_(owner|state) (\S+)$/);
          assert.ok(match, `Unexpected tmux command: ${commands}`);
          h[match[1]] = match[2];
          if (match[1] === "state") h.writes.push(match[2]);
        }
      }
      resolve({ code: 0, stdout: "" });
    },
  };
  piTmux({
    on(type, handler) { handlers.set(type, handler); },
    exec(command, args, options) {
      assert.equal(command, "tmux");
      assert.deepEqual(args.slice(0, 2), ["-S", "/test/pi-tmux.sock"]);
      assert.equal(options.timeout, 1000);
      h.calls.push(args);
      const failure = h.failure;
      h.failure = undefined;
      if (args[2] === "show-options") {
        if (failure === "throw") return Promise.reject(new Error("simulated read failure"));
        return Promise.resolve({ code: failure === "nonzero" ? 1 : 0, stdout: h.owner });
      }
      assert.deepEqual(args.slice(2, 6), ["if-shell", "-F", "-t", "%0"]);
      const { promise, resolve, reject } = Promise.withResolvers();
      const request = { args, resolve, reject, failure };
      if (h.paused) h.pending.push(request);
      else h.finish(request);
      return promise;
    },
  });
  if (start) {
    await h.emit("session_start");
    assert.equal(h.state, "idle");
    assert.match(h.owner, new RegExp(`^${process.pid}:[0-9a-f-]+$`));
    h.writes.length = 0;
    h.calls.length = 0;
  }
  return h;
}

for (const outcome of ["ESRCH", "live", "EPERM"]) {
  test(`startup ${outcome === "ESRCH" ? "reclaims" : "preserves"} an existing owner: ${outcome}`, async (t) => {
    const previous = `${process.pid}:00000000-0000-0000-0000-000000000000`;
    const h = await setup(t, { owner: previous, state: "working", start: false });
    // No real signal/probe is sent, and no PID is assumed to be nonexistent.
    // Node restores the mock automatically when this test finishes.
    const probe = t.mock.method(process, "kill", () => {
      if (outcome !== "live") throw Object.assign(new Error(outcome), { code: outcome });
      return true;
    });
    await h.emit("session_start");
    assert.equal(probe.mock.callCount(), 1);
    assert.deepEqual(probe.mock.calls[0].arguments, [process.pid, 0]);

    if (outcome === "ESRCH") {
      assert.notEqual(h.owner, previous);
      assert.match(h.owner, new RegExp(`^${process.pid}:[0-9a-f-]+$`));
      assert.equal(h.state, "idle");
      assert.deepEqual(h.writes, ["idle"]);
      assert.equal(h.calls.length, 4, "read, guarded claim, readback, initial state");
      assert.equal(h.calls[1][6], `#{==:#{@pi_tmux_owner},${previous}}`);
      assert.equal(h.calls[3][6], `#{==:#{@pi_tmux_owner},${h.owner}}`);
      await h.emit("agent_start");
      assert.equal(h.state, "working", "the reclaimed instance must be enabled");
      await h.emit("session_shutdown");
      assert.equal(h.owner, "");
      assert.equal(h.state, "");
    } else {
      await h.emit("agent_start");
      await h.emit("ui_prompt_start");
      await h.emit("session_shutdown");
      assert.equal(h.owner, previous);
      assert.equal(h.state, "working");
      assert.deepEqual(h.writes, []);
      assert.equal(h.calls.length, 1, "a refused instance must not claim, publish, or clean up");
      assert.equal(h.calls[0][2], "show-options");
    }
  });
}

async function assertUnclaimed(h, owner, state, calls) {
  await h.emit("agent_start");
  await h.emit("ui_prompt_start");
  await h.emit("session_shutdown");
  assert.equal(h.owner, owner);
  assert.equal(h.state, state);
  assert.deepEqual(h.writes, []);
  assert.equal(h.calls.length, calls, "the instance must remain disabled, including during shutdown");
}

for (const owner of ["lixo", "123:XYZ"]) {
  test(`startup preserves malformed owner ${JSON.stringify(owner)} without probing its PID`, async (t) => {
    const h = await setup(t, { owner, state: "working", start: false });
    const probe = t.mock.method(process, "kill", () => {
      throw Object.assign(new Error("ESRCH"), { code: "ESRCH" });
    });
    await h.emit("session_start");
    assert.equal(probe.mock.callCount(), 0);
    await assertUnclaimed(h, owner, "working", 1);
  });
}

for (const failure of ["nonzero", "throw"]) {
  test(`startup leaves options untouched when show-options fails: ${failure}`, async (t) => {
    const owner = `${process.pid}:00000000-0000-0000-0000-000000000000`;
    const h = await setup(t, { owner, state: "working", start: false });
    const probe = t.mock.method(process, "kill", () => {
      throw Object.assign(new Error("ESRCH"), { code: "ESRCH" });
    });
    h.failure = failure;
    await h.emit("session_start");
    assert.equal(probe.mock.callCount(), 0);
    await assertUnclaimed(h, owner, "working", 1);
  });
}

for (const when of ["before", "after"]) {
  test(`startup stays disabled when another owner wins ${when} the claim comparison`, async (t) => {
    const h = await setup(t, { start: false });
    h.paused = true;
    const startup = h.emit("session_start");
    await drainMicrotasks();
    assert.equal(h.pending.length, 1);
    assert.equal(h.pending[0].args[6], "#{==:#{@pi_tmux_owner},}");
    assert.match(h.pending[0].args[7], /^set-option -p -t %0 @pi_tmux_owner /);
    const replacement = `${process.pid}:00000000-0000-0000-0000-000000000000`;
    if (when === "before") h.owner = replacement;
    h.paused = false;
    h.finish(h.pending.shift());
    if (when === "after") {
      assert.match(h.owner, new RegExp(`^${process.pid}:[0-9a-f-]+$`));
      assert.notEqual(h.owner, replacement, "the claim must succeed before it is superseded");
      // Change ownership synchronously, before startup can resume and read it back.
      h.owner = replacement;
    }
    h.state = "replacement-state";
    await startup;
    assert.equal(h.calls[2][2], "show-options", "startup must read back the claim");
    await assertUnclaimed(h, replacement, "replacement-state", 3);
  });
}

test("publishes an update arriving at the worker completion boundary", async (t) => {
  const h = await setup(t);
  h.paused = true;
  const working = h.emit("agent_start");
  await drainMicrotasks();
  assert.equal(h.pending.length, 1);
  h.paused = false;
  h.finish(h.pending.shift());
  let waiting;
  // exec resolves -> tmux() resumes -> the publishing worker resumes.
  // With the old code this event precedes its separate .finally() cleanup.
  queueMicrotask(() => queueMicrotask(() => {
    waiting = h.emit("ui_prompt_start");
  }));
  await drainMicrotasks();
  await Promise.all([working, waiting]);
  assert.equal(h.state, "waiting", "the last event must publish without another event rescuing it");
  assert.deepEqual(h.writes, ["working", "waiting"]);
});

test("coalesces events during a pending write into the latest state", async (t) => {
  const h = await setup(t);
  h.paused = true;
  const working = h.emit("agent_start");
  await drainMicrotasks();
  for (const type of ["ui_prompt_start", "ui_prompt_end", "ui_prompt_start"]) {
    assert.equal(h.emit(type), working, "pending events must share one publisher");
  }
  assert.equal(h.pending.length, 1);
  assert.equal(h.calls.length, 1, "do not enqueue a tmux call per event");
  h.paused = false;
  h.finish(h.pending.shift());
  await working;
  assert.deepEqual(h.writes, ["working", "waiting"]);
  await h.emit("ui_prompt_end");
  assert.equal(h.state, "working");
});

test("a no-op publication does not leave flight stuck", async (t) => {
  const h = await setup(t);
  await h.emit("ui_prompt_end");
  assert.equal(h.calls.length, 0);
  await h.emit("agent_start");
  assert.deepEqual(h.writes, ["working"]);
});

for (const failure of ["nonzero", "throw"]) {
  test(`exec ${failure} stops the worker without spinning and permits a later event`, async (t) => {
    const h = await setup(t);
    h.failure = failure;
    await h.emit("agent_start");
    assert.equal(h.state, "idle");
    assert.equal(h.calls.length, 1, "failure must not cause automatic retries");
    assert.deepEqual(h.writes, []);
    await h.emit("ui_prompt_start");
    assert.equal(h.state, "waiting");
    assert.equal(h.calls.length, 2, "a later event must be able to publish again");
  });
}

test("a pending write and shutdown cannot overwrite a replacement owner", async (t) => {
  const h = await setup(t);
  const original = h.owner;
  h.paused = true;
  const working = h.emit("agent_start");
  await drainMicrotasks();
  h.owner = "replacement-owner";
  h.state = "replacement-state";
  h.paused = false;
  h.finish(h.pending.shift());
  await working;
  await h.emit("session_shutdown");
  assert.equal(h.owner, "replacement-owner");
  assert.equal(h.state, "replacement-state");
  assert.deepEqual(h.writes, []);
  assert.equal(h.calls.length, 2);
  for (const call of h.calls) {
    assert.equal(call[6], `#{==:#{@pi_tmux_owner},${original}}`);
  }
});

for (const scenario of [
  { name: "cancelled compaction preserves a successful active run", active: true, stopReason: "stop", aborted: true, expected: "completed" },
  { name: "cancelled compaction preserves a failed active response", active: true, stopReason: "error", aborted: true, expected: "error" },
  { name: "failed compaction marks an active run as failed", active: true, stopReason: "stop", aborted: false, expected: "error" },
  { name: "an aborted agent still settles idle", active: true, stopReason: "stop", aborted: true, agentAborted: true, expected: "idle" },
  { name: "cancelled manual compaction returns idle", active: false, aborted: true, expected: "idle" },
  { name: "failed manual compaction returns error", active: false, aborted: false, expected: "error" },
]) {
  test(scenario.name, async (t) => {
    const h = await setup(t);
    if (scenario.active) {
      await h.emit("agent_start");
      h.emit("message_end", { message: { role: "assistant", stopReason: scenario.stopReason } });
    }
    await h.emit("session_before_compact");
    assert.equal(h.state, "working");
    await h.emit("session_compact_failed", { aborted: scenario.aborted });
    if (scenario.active) {
      assert.equal(h.state, "working", "compaction cancellation alone does not settle the agent");
      await h.emit("agent_settled", { aborted: scenario.agentAborted ?? false });
    }
    assert.equal(h.state, scenario.expected);
  });
}

test("shutdown waits for the pending write, clears ownership, and prevents later writes", async (t) => {
  const h = await setup(t);
  h.paused = true;
  const working = h.emit("agent_start");
  await drainMicrotasks();
  const shutdown = h.emit("session_shutdown");
  h.emit("ui_prompt_start");
  h.paused = false;
  h.finish(h.pending.shift());
  await Promise.all([working, shutdown]);
  assert.deepEqual(h.writes, ["working"], "do not publish another state after shutdown starts");
  assert.equal(h.owner, "");
  assert.equal(h.state, "");
  const calls = h.calls.length;
  await h.emit("agent_start");
  assert.equal(h.calls.length, calls);
});
