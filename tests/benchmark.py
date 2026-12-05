#!/usr/bin/env python3
"""Measure real Pi with/without pi-tmux; Linux /proc and the existing local stub only."""

import json
import os
from pathlib import Path
import signal
import statistics
import tempfile
import time

from run import REPO, Suite, check, interrupted

SECONDS = 2
REPEATS = 3
CYCLES = 10
TICKS = os.sysconf("SC_CLK_TCK")

# Both modes have identical observers; only one loads the production integration.
OBSERVER = '''import { appendFileSync } from "node:fs";
import integration from PRODUCTION;
export default function (pi) {
  const log = data => appendFileSync(process.env.PI_TMUX_TEST_DIR + "/metrics.jsonl", JSON.stringify(data) + "\\n");
  const since = {};
  for (const [event, state] of Object.entries({session_start: "idle", agent_start: "working", ui_prompt_start: "waiting", ui_prompt_end: "working", agent_settled: "completed"})) {
    pi.on(event, () => { since[state] = performance.now(); log({event, pid: process.pid}); });
  }
  if (ENABLED) integration({...pi, exec: async (command, args, options) => {
    const start = performance.now();
    const result = await pi.exec(command, args, options);
    const end = performance.now();
    const state = args.at(-1).match(/@pi_tmux_state (\\w+)$/)?.[1];
    log({exec: command, state, durationMs: end - start, latencyMs: state ? end - since[state] : undefined, code: result.code});
    return result;
  }});
}
'''


def usage(pid):
    stat = Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()
    rss = next(line for line in Path(f"/proc/{pid}/status").read_text().splitlines() if line.startswith("VmRSS:"))
    return {"cpu": (int(stat[11]) + int(stat[12])) / TICKS,
            "childCpu": (int(stat[13]) + int(stat[14])) / TICKS,
            "rssMiB": int(rss.split()[1]) / 1024}


class BenchmarkSuite(Suite):
    def __init__(self, work, enabled):
        self.enabled = enabled
        observer = work / "observer.ts"
        source = OBSERVER if enabled else OBSERVER.replace("import integration from PRODUCTION;", "")
        observer.write_text(source.replace("PRODUCTION", json.dumps(str(REPO / "pi-tmux.ts")))
                            .replace("ENABLED", "true" if enabled else "false"))
        super().__init__(work, observer)

    def expect(self, state):
        if self.enabled:
            super().expect(state)
        else:
            self.wait(lambda: (self.work / "metrics.jsonl").exists(), "observer startup")
            check(not self.state(), "baseline must not load pi-tmux")

    def metrics(self):
        return [json.loads(line) for line in (self.work / "metrics.jsonl").read_text().splitlines()]

    def phase(self, name, pid, server_pid):
        self.case = name
        before, server_before = usage(pid), usage(server_pid)
        calls = sum("exec" in row for row in self.metrics())
        start = time.monotonic()
        memory = []
        while time.monotonic() - start < SECONDS:
            memory.append(usage(pid)["rssMiB"])
            time.sleep(.05)
        elapsed = time.monotonic() - start
        after, server_after = usage(pid), usage(server_pid)
        new_calls = sum("exec" in row for row in self.metrics()) - calls
        check(new_calls == 0, f"Unexpected integration subprocesses during stable {name}")
        return {"phase": name, "wallSeconds": elapsed,
                "piCpuPercent": 100 * (after["cpu"] - before["cpu"]) / elapsed,
                "tmuxCpuPercent": 100 * (server_after["cpu"] - server_before["cpu"]) / elapsed,
                "piChildCpuSeconds": after["childCpu"] - before["childCpu"],
                "rssMiB": statistics.median(memory), "quiescentExecs": new_calls}

    def run(self):
        self.start()
        pid = self.metrics()[0]["pid"]
        server_pid = int(self.tmux("display-message", "-p", "#{pid}"))
        initial = usage(pid)
        started = time.monotonic()
        phases = [self.phase("idle", pid, server_pid)]
        self.send("probe select")
        reply = self.model_reply("tool_call")
        self.expect("working")
        phases.append(self.phase("working", pid, server_pid))
        reply.ready.set()
        self.wait(lambda: any(e["event"] == "ui_prompt_start" for e in self.events()), "question")
        self.expect("waiting")
        phases.append(self.phase("waiting", pid, server_pid))
        self.tmux("send-keys", "-t", "%0", "Enter")
        reply = self.model_reply("answer")
        self.expect("working")
        reply.ready.set()
        self.wait(lambda: any(e["event"] == "agent_settled" for e in self.events()), "settled")
        self.expect("completed")
        phases.append(self.phase("completed", pid, server_pid))
        for _ in range(CYCLES - 1):
            offset = len(self.events())
            self.send("probe select")
            reply = self.model_reply("tool_call")
            self.expect("working")
            reply.ready.set()
            self.wait(lambda: any(e["event"] == "ui_prompt_start" for e in self.events()[offset:]), "question")
            self.expect("waiting")
            self.tmux("send-keys", "-t", "%0", "Enter")
            reply = self.model_reply("answer")
            self.expect("working")
            reply.ready.set()
            self.wait(lambda: any(e["event"] == "agent_settled" for e in self.events()[offset:]), "settled")
            self.expect("completed")
        final = usage(pid)
        wall = time.monotonic() - started
        self.send("/probe-exit")
        self.wait(lambda: any(e["event"] == "session_shutdown" for e in self.events()), "shutdown")
        self.expect("")
        metrics = self.metrics()
        execs = [row for row in metrics if "exec" in row]
        check(all(row["code"] == 0 for row in execs), "tmux invocation failed")
        check(len(execs) == (5 + 4 * CYCLES if self.enabled else 0), "Unexpected integration subprocess count")
        return {"enabled": self.enabled, "phases": phases, "execs": execs,
                "workload": {"wallSeconds": wall, "piCpuSeconds": final["cpu"] - initial["cpu"],
                             "piChildCpuSeconds": final["childCpu"] - initial["childCpu"]}}


def main():
    signal.signal(signal.SIGTERM, interrupted)
    root = Path(tempfile.mkdtemp(prefix="pi-tmux-benchmark-"))
    results = []
    try:
        for repeat in range(REPEATS):
            # Alternate order to reduce warm-cache/order bias.
            for enabled in ([False, True] if repeat % 2 == 0 else [True, False]):
                work = root / f"{repeat}-{'with' if enabled else 'without'}"
                work.mkdir()
                suite = BenchmarkSuite(work, enabled)
                try:
                    results.append(suite.run())
                finally:
                    suite.close()
                (root / "results.json").write_text(json.dumps(results, indent=2))
                print(f"PASS repeat {repeat + 1}, enabled={enabled}", flush=True)
        summary = {}
        for enabled in (False, True):
            runs = [r for r in results if r["enabled"] == enabled]
            summary[str(enabled)] = {
                name: {metric: statistics.median(p[metric] for r in runs for p in r["phases"] if p["phase"] == name)
                       for metric in ("piCpuPercent", "tmuxCpuPercent", "rssMiB")}
                for name in ("idle", "working", "waiting", "completed")
            }
            summary[str(enabled)]["workload"] = {
                key: statistics.median(r["workload"][key] for r in runs)
                for key in ("wallSeconds", "piCpuSeconds", "piChildCpuSeconds")
            }
        latencies = sorted(row["latencyMs"] for r in results for row in r["execs"] if row.get("state") not in (None, "idle"))
        durations = [row["durationMs"] for r in results for row in r["execs"]]
        summary["publication"] = {"samples": len(latencies), "medianMs": statistics.median(latencies),
                                  "p95Ms": latencies[max(0, int(.95 * len(latencies) + .999) - 1)], "maxMs": max(latencies)}
        summary["tmuxClient"] = {"samples": len(durations), "medianMs": statistics.median(durations)}
        (root / "summary.json").write_text(json.dumps(summary, indent=2))
        print(json.dumps(summary, indent=2), flush=True)
        return 0
    except (Exception, KeyboardInterrupt) as error:
        print(f"FAIL benchmark: {str(error) or type(error).__name__}", flush=True)
        return 1
    finally:
        print(f"Evidence: {root}", flush=True)


if __name__ == "__main__":
    raise SystemExit(main())
