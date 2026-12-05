#!/usr/bin/env python3
"""Exercise the unchanged extension in a real Pi TUI with a loopback model stub."""

import argparse
import http.server
import json
import os
from pathlib import Path
import queue
import shlex
import shutil
import signal
import subprocess
import tempfile
import threading
import time

REPO = Path(__file__).resolve().parent.parent
TIMEOUT = 15


def check(condition, message):
    if not condition:
        raise AssertionError(message)


class Reply:
    def __init__(self, phase, delta, finish):
        self.phase, self.delta, self.finish = phase, delta, finish
        self.ready = threading.Event()


class ModelServer(http.server.ThreadingHTTPServer):
    """Only the test driver releases responses; no model timing assumptions."""

    daemon_threads = True

    def __init__(self):
        super().__init__(("127.0.0.1", 0), ModelHandler)
        self.pending = queue.Queue()
        self.stopping = threading.Event()
        self.errors = queue.Queue()
        self.calls = 0


class ModelHandler(http.server.BaseHTTPRequestHandler):
    def log_message(self, *_args):
        pass

    def do_POST(self):
        try:
            check(self.path == "/v1/chat/completions", f"Unexpected endpoint: {self.path}")
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            last = body["messages"][-1]
            if last["role"] == "user":
                text = last["content"]
                if isinstance(text, list):
                    text = " ".join(part.get("text", "") for part in text)
                check(text.startswith("probe "), f"Unexpected prompt: {text!r}")
                self.server.calls += 1
                delta = {"role": "assistant", "tool_calls": [{
                    "index": 0, "id": f"probe-{self.server.calls}", "type": "function",
                    "function": {"name": "question", "arguments": json.dumps({"kind": text.split()[-1]})},
                }]}
                reply = Reply("tool_call", delta, "tool_calls")
            else:
                check(last["role"] == "tool", f"Unexpected message role: {last['role']}")
                reply = Reply("answer", {"role": "assistant", "content": "Probe completed."}, "stop")
            self.server.pending.put(reply)
            deadline = time.monotonic() + TIMEOUT * 2
            while not reply.ready.wait(.05):
                if self.server.stopping.is_set():
                    return
                check(time.monotonic() < deadline, "Driver did not release model response")
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.end_headers()
            for delta, finish in [(reply.delta, None), ({}, reply.finish)]:
                chunk = {"id": "probe", "object": "chat.completion.chunk", "created": 0,
                         "model": "probe", "choices": [{"index": 0, "delta": delta, "finish_reason": finish}]}
                self.wfile.write(("data: " + json.dumps(chunk) + "\n\n").encode())
            self.wfile.write(b"data: [DONE]\n\n")
            self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError):
            # Aborting the agent deliberately closes an in-flight request.
            pass
        except Exception as error:
            self.server.errors.put(repr(error))
            self.send_error(500)


class Suite:
    def __init__(self, work, extension):
        self.work = work
        self.extension = extension
        self.server = ModelServer()
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.base = ["tmux", "-S", str(work / "tmux.sock")]
        # Neither the tmux server nor Pi inherits credentials, user config, or PI_* hooks.
        self.env = {"PATH": os.environ["PATH"], "HOME": str(work / "home"),
                    "TERM": "xterm-256color", "LANG": "C.UTF-8", "PI_OFFLINE": "1",
                    "PI_TMUX_TEST_DIR": str(work)}
        self.case = "startup"
        self.count = 0

    def command(self, args):
        return subprocess.check_output(args, text=True, env=self.env, timeout=5).strip()

    def tmux(self, *args):
        return self.command(self.base + list(args))

    def state(self):
        return self.tmux("show-options", "-p", "-qv", "-t", "%0", "@pi_tmux_state")

    def events(self):
        path = self.work / "events.jsonl"
        if not path.exists():
            return []
        # Ignore an incomplete final line if the writer is currently appending it.
        lines = path.read_text().splitlines(keepends=True)
        return [json.loads(line) for line in lines if line.endswith("\n")]

    def wait(self, predicate, description):
        deadline = time.monotonic() + TIMEOUT
        while time.monotonic() < deadline:
            check(self.server.errors.empty(), f"Model stub failed: {list(self.server.errors.queue)}")
            if predicate():
                return
            time.sleep(.02)
        raise AssertionError(f"{self.case}: timed out waiting for {description}; state={self.state()!r}")

    def expect(self, expected):
        self.wait(lambda: self.state() == expected, f"state {expected!r}")
        bar = self.tmux("display-message", "-p", "-t", "%0", "#{E:window-status-current-format}")
        if expected:
            check(f"[pi: 0:{expected}]" in bar, f"Pane option and bar disagree: {bar!r}")
        else:
            check("[pi:" not in bar, f"Stale status label: {bar!r}")
        with (self.work / "states.jsonl").open("a") as output:
            output.write(json.dumps({"time": time.time_ns() // 1_000_000, "case": self.case,
                                     "state": expected, "bar": bar}) + "\n")

    def capture(self, suffix):
        (self.work / f"{self.case}-{suffix}.txt").write_text(self.tmux("capture-pane", "-p", "-t", "%0") + "\n")

    def send(self, text):
        self.tmux("send-keys", "-t", "%0", "-l", text)
        self.tmux("send-keys", "-t", "%0", "Enter")

    def model_reply(self, phase):
        self.wait(lambda: not self.server.pending.empty(), f"model request ({phase})")
        reply = self.server.pending.get_nowait()
        check(reply.phase == phase, f"Expected {phase} request, got {reply.phase}")
        return reply

    def start(self):
        agent = self.work / "agent"
        agent.mkdir()
        (self.work / "home").mkdir()
        model = {"id": "probe", "name": "Probe", "reasoning": False, "input": ["text"],
                 "contextWindow": 32000, "maxTokens": 1024,
                 "cost": {"input": 0, "output": 0, "cacheRead": 0, "cacheWrite": 0}}
        provider = {"baseUrl": f"http://127.0.0.1:{self.server.server_port}/v1", "apiKey": "local-dummy-key",
                    "api": "openai-completions", "models": [model]}
        (agent / "models.json").write_text(json.dumps({"providers": {"probe": provider}}))
        (agent / "settings.json").write_text(json.dumps({"quietStartup": True, "defaultProjectTrust": "no",
                                                        "retry": {"enabled": False}}))
        self.thread.start()
        args = ["pi", "--agent-dir", str(agent), "--offline", "--no-extensions", "--no-mcp",
                "--no-skills", "--no-context-files", "--no-prompt-templates", "--no-session",
                "--tools", "question", "--provider", "probe", "--model", "probe",
                "-e", str(self.extension), "-e", str(REPO / "tests/fixtures/prompts.ts")]
        (self.work / "launch.txt").write_text(shlex.join(args) + "\n")
        # A shell remains after graceful Pi shutdown so pane options can still be inspected.
        command = shlex.join(args) + "; exec sleep 300"
        self.tmux("-f", "/dev/null", "new-session", "-d", "-s", "probe", "-x", "120", "-y", "35",
                  "-c", str(self.work), command)
        self.tmux("set-option", "-s", "extended-keys", "on")
        self.tmux("source-file", str(REPO / "pi-tmux.conf"))
        versions = {name: self.command([name, flag]) for name, flag in [("pi", "--version"), ("tmux", "-V")]}
        (self.work / "versions.json").write_text(json.dumps(versions, indent=2) + "\n")
        self.expect("idle")

    def prompt(self, kind, action, active=True, abort=False):
        before = self.state()
        self.case = f"{'active' if active else before}-{kind}-{action}" + ("-abort" if abort else "")
        offset = len(self.events())
        self.send(f"probe {kind}" if active else f"/probe {kind}")
        if active:
            reply = self.model_reply("tool_call")
            self.expect("working")
            reply.ready.set()
        self.expect("waiting")
        self.capture("waiting")
        # Verify that an unanswered dialog remains waiting, not just a transient flash.
        deadline = time.monotonic() + .25
        while time.monotonic() < deadline:
            check(self.state() == "waiting", f"{self.case}: left waiting before interaction")
            time.sleep(.02)
        if action != "timeout":
            if action == "accept" and kind == "input":
                self.tmux("send-keys", "-t", "%0", "-l", "A")
            self.tmux("send-keys", "-t", "%0", "Escape" if action == "cancel" else "Enter")
        if active:
            reply = self.model_reply("answer")
            self.expect("working")
            if abort:
                self.tmux("send-keys", "-t", "%0", "Escape")
                self.expect("idle")
            reply.ready.set()
            self.expect("idle" if abort else "completed")
            self.wait(lambda: any(e["event"] == "agent_settled" for e in self.events()[offset:]), "agent_settled")
        else:
            self.expect(before)
        self.wait(lambda: any(e["event"] == "ui_prompt_end" for e in self.events()[offset:]), "ui_prompt_end")
        events = self.events()[offset:]
        prompts = [e for e in events if e["event"] in ("ui_prompt_start", "ui_prompt_end")]
        check([e["event"] for e in prompts] == ["ui_prompt_start", "ui_prompt_end"], f"Unbalanced prompt events: {prompts}")
        expected_kind = "confirm" if kind in ("gate", "timeout") else kind
        check(all(e["kind"] == expected_kind for e in prompts), f"Wrong prompt kind: {prompts}")
        answer_event = "permission_answer" if kind == "gate" else "answer"
        self.wait(lambda: any(e["event"] == answer_event for e in self.events()[offset:]), "fixture answer")
        answer = next(e["answer"] for e in self.events()[offset:] if e["event"] == answer_event)
        if action == "accept":
            expected_answer = True if kind in ("confirm", "gate") else "A"
        else:
            expected_answer = False if expected_kind == "confirm" else None
        check(answer == expected_answer, f"Wrong fixture answer: {answer!r}, expected {expected_answer!r}")
        self.capture("after")
        self.count += 1
        print(f"PASS {self.case}", flush=True)

    def run(self):
        self.start()
        self.prompt("select", "accept", active=False)
        for kind in ("select", "confirm", "input", "editor", "custom", "gate"):
            for action in ("accept", "cancel"):
                self.prompt(kind, action)
        self.prompt("timeout", "timeout")
        self.prompt("select", "accept", active=False)
        self.prompt("custom", "cancel", active=False)
        self.prompt("select", "accept", abort=True)
        self.case = "shutdown"
        self.send("/probe-exit")
        self.expect("")
        check(not self.tmux("show-options", "-p", "-qv", "-t", "%0", "@pi_tmux_owner"), "Owner not cleared")
        check(self.server.errors.empty(), "Model stub recorded an error")
        print(f"PASS shutdown: state and owner cleared\n{self.count} prompt cases passed", flush=True)

    def close(self):
        self.server.stopping.set()
        if self.thread.is_alive():
            self.server.shutdown()
            self.thread.join(timeout=5)
        self.server.server_close()
        subprocess.run(self.base + ["kill-server"], env=self.env, stdout=subprocess.DEVNULL,
                       stderr=subprocess.DEVNULL, timeout=5, check=False)


def interrupted(_number, _frame):
    raise KeyboardInterrupt


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--keep", action="store_true", help="retain evidence on success (failures always retain it)")
    parser.add_argument("--extension", type=Path, default=REPO / "pi-tmux.ts", help="extension under test")
    args = parser.parse_args()
    for command in ("pi", "tmux", "sleep"):
        if not shutil.which(command):
            parser.error(f"Required command not found: {command}")
    if not args.extension.is_file():
        parser.error(f"Extension not found: {args.extension}")
    signal.signal(signal.SIGTERM, interrupted)
    work = Path(tempfile.mkdtemp(prefix="pi-tmux-tests-"))
    suite = Suite(work, args.extension.resolve())
    success = False
    try:
        suite.run()
        success = True
        return 0
    except (Exception, KeyboardInterrupt) as error:
        reason = str(error) or type(error).__name__
        print(f"FAIL {suite.case}: {reason}", flush=True)
        try:
            suite.capture("failure")
        except Exception:
            pass
        return 1
    finally:
        suite.close()
        if success and not args.keep:
            shutil.rmtree(work)
        else:
            print(f"Evidence: {work}", flush=True)


if __name__ == "__main__":
    raise SystemExit(main())
