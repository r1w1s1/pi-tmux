import { randomUUID } from "node:crypto";
import type { ExtensionAPI } from "@earendil-works/pi-coding-agent";

type State = "idle" | "working" | "waiting" | "completed" | "error";

export default function (pi: ExtensionAPI) {
  const match = process.env.TMUX?.match(/^(.*),\d+,\d+$/);
  const pane = process.env.TMUX_PANE;
  if (!match?.[1] || !pane || !/^%\d+$/.test(pane)) return;
  const socket = match[1];
  const owner = `${process.pid}:${randomUUID()}`;
  let enabled = false;
  let stopped = false;
  let active = false;
  let compacting = false;
  let waiting = false;
  let outcome: State = "completed";
  let resting: State = "idle";
  let shown: State | undefined;
  let flight: Promise<void> | undefined;

  async function tmux(args: string[]): Promise<string | undefined> {
    try {
      const result = await pi.exec("tmux", ["-S", socket, ...args], {
        timeout: 1000,
        maxBuffer: 4096,
      });
      return result.code === 0 ? result.stdout.trim() : undefined;
    } catch {
      // Cosmetic integration must not interrupt the session.
      return undefined;
    }
  }

  // The comparison and writes run in one tmux queue, not a shell/check/write race.
  function guarded(expected: string, commands: string): Promise<string | undefined> {
    return tmux([
      "if-shell", "-F", "-t", pane,
      `#{==:#{@pi_tmux_owner},${expected}}`, commands,
    ]);
  }

  function desired(): State {
    if (waiting) return "waiting";
    if (active || compacting) return "working";
    return resting;
  }

  function publish(): Promise<void> {
    if (!enabled || stopped) return Promise.resolve();
    if (flight) return flight;
    // Assign flight before the worker runs, even when there is nothing to write.
    flight = Promise.resolve().then(async () => {
      try {
        // Coalesce overlapping best-effort prompt events; never queue token updates.
        while (!stopped && desired() !== shown) {
          const state = desired();
          const result = await guarded(owner, `set-option -p -t ${pane} @pi_tmux_state ${state}`);
          if (result === undefined) break;
          shown = state;
        }
      } finally {
        // Release in the same microtask as the last check, without a completion gap.
        flight = undefined;
      }
    });
    return flight;
  }

  pi.on("session_start", async (_event, ctx) => {
    // RPC also has hasUI=true; only a real TUI should claim the pane.
    if (ctx.mode !== "tui" || stopped || enabled) return;
    const previous = await tmux(["show-options", "-p", "-qv", "-t", pane, "@pi_tmux_owner"]);
    if (previous === undefined) return;
    if (previous) {
      const pid = previous.match(/^(\d+):[0-9a-f-]+$/)?.[1];
      if (!pid) return;
      try {
        process.kill(Number(pid), 0);
        return; // Do not take ownership from a live or duplicate instance.
      } catch (error) {
        if ((error as NodeJS.ErrnoException).code !== "ESRCH") return;
      }
    }
    await guarded(previous, `set-option -p -t ${pane} @pi_tmux_owner ${owner}`);
    const claimed = await tmux(["show-options", "-p", "-qv", "-t", pane, "@pi_tmux_owner"]);
    if (claimed !== owner) return;
    enabled = true;
    active = !ctx.isIdle();
    await publish();
  });

  pi.on("agent_start", () => {
    active = true;
    outcome = "completed";
    return publish();
  });
  pi.on("message_end", (event) => {
    if (event.message.role === "assistant") {
      // A successful retry replaces an earlier failed response.
      outcome = event.message.stopReason === "error" ? "error" : "completed";
    }
  });
  pi.on("agent_settled", (event) => {
    active = false;
    resting = event.aborted ? "idle" : outcome;
    return publish();
  });
  pi.on("ui_prompt_start", () => {
    waiting = true; // Pi coalesces nested UI into one outer waiting span.
    return publish();
  });
  pi.on("ui_prompt_end", () => {
    waiting = false;
    return publish();
  });
  pi.on("session_before_compact", () => {
    compacting = true;
    return publish();
  });
  pi.on("session_compact", (event) => {
    compacting = false;
    if (!active && event.reason === "manual") resting = "completed";
    return publish();
  });
  pi.on("session_compact_failed", (event) => {
    compacting = false;
    const result: State = event.aborted ? "idle" : "error";
    // Cancelling compaction does not cancel the agent or replace its response outcome.
    if (active && !event.aborted) outcome = result;
    else if (!active) resting = result;
    return publish();
  });
  pi.on("session_shutdown", async () => {
    stopped = true;
    await flight;
    if (!enabled) return;
    await guarded(owner,
      `set-option -pu -t ${pane} @pi_tmux_state ; set-option -pu -t ${pane} @pi_tmux_owner`);
    enabled = false;
  });
}
