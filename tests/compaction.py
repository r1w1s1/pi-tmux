#!/usr/bin/env python3
"""Verify that real Pi auto-compaction cancellation does not cancel the agent."""

import json
from pathlib import Path
import shlex
import signal
import tempfile

from run import REPO, Suite, check, interrupted


class CompactionSuite(Suite):
    def tmux(self, *args):
        if args[0] == "-f":
            settings = self.work / "agent/settings.json"
            data = json.loads(settings.read_text())
            # Trigger threshold compaction on a short transcript, without a summary request.
            data["compaction"] = {"enabled": True, "reserveTokens": 31999, "keepRecentTokens": 1}
            settings.write_text(json.dumps(data))
            command = args[-1].removesuffix("; exec sleep 300")
            command += " -e " + shlex.quote(str(REPO / "tests/fixtures/cancel-compaction.ts"))
            args = (*args[:-1], command + "; exec sleep 300")
            (self.work / "launch.txt").write_text(command + "\n")
        return super().tmux(*args)

    def run(self):
        self.start()
        self.prompt("select", "accept")
        events = self.events()
        failures = [e for e in events if e["event"] == "session_compact_failed"]
        check(failures, "Pi must actually attempt and cancel auto-compaction")
        check(all(e["reason"] == "threshold" and e["aborted"] and not e["idle"] for e in failures),
              "Expected cancelled threshold compaction during an active run")
        settled = [e for e in events if e["event"] == "agent_settled"]
        check(len(settled) == 1 and not settled[0]["aborted"], "The agent itself must not be aborted")
        self.send("/probe-exit")
        self.expect("")
        print("PASS real cancelled auto-compaction settles completed, not idle", flush=True)


def main():
    signal.signal(signal.SIGTERM, interrupted)
    work = Path(tempfile.mkdtemp(prefix="pi-tmux-compaction-"))
    suite = CompactionSuite(work, REPO / "pi-tmux.ts")
    try:
        suite.run()
        return 0
    except (Exception, KeyboardInterrupt) as error:
        print(f"FAIL {suite.case}: {str(error) or type(error).__name__}", flush=True)
        try:
            suite.capture("failure")
        except Exception:
            pass
        return 1
    finally:
        suite.close()
        print(f"Evidence: {work}", flush=True)


if __name__ == "__main__":
    raise SystemExit(main())
