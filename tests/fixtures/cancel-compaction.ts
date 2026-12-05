import { appendFileSync } from "node:fs";
import type { ExtensionAPI } from "@earendil-works/pi-coding-agent";

export default function (pi: ExtensionAPI) {
  const log = (event: object, idle: boolean) => appendFileSync(
    `${process.env.PI_TMUX_TEST_DIR}/events.jsonl`,
    `${JSON.stringify({ time: Date.now(), ...event, idle })}\n`,
  );
  pi.on("session_before_compact", (event, ctx) => {
    log({ event: event.type, reason: event.reason }, ctx.isIdle());
    return { cancel: true };
  });
  pi.on("session_compact_failed", (event, ctx) => {
    log({ ...event, event: event.type }, ctx.isIdle());
  });
}
