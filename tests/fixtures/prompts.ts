import { appendFileSync } from "node:fs";
import { Type } from "typebox";
import type { ExtensionAPI, ExtensionContext } from "@earendil-works/pi-coding-agent";

export default function (pi: ExtensionAPI) {
  const log = (data: object) => appendFileSync(
    `${process.env.PI_TMUX_TEST_DIR}/events.jsonl`,
    `${JSON.stringify({ time: Date.now(), ...data })}\n`,
  );

  for (const type of [
    "session_start", "agent_start", "agent_settled", "ui_prompt_start", "ui_prompt_end", "session_shutdown",
  ] as const) {
    pi.on(type, (event, ctx) => {
      log({ event: type, idle: ctx.isIdle(), ...event });
    });
  }

  async function prompt(kind: string, ctx: ExtensionContext) {
    switch (kind) {
      case "select": return ctx.ui.select("Repro: pick one", ["A", "B"]);
      case "confirm": return ctx.ui.confirm("Permission Required", "Allow harmless probe?");
      case "input": return ctx.ui.input("Repro: type a value");
      case "editor": return ctx.ui.editor("Repro: edit a value", "A");
      case "timeout": return ctx.ui.confirm("Repro: timeout", "Wait for automatic dismissal", { timeout: 1500 });
      case "custom": return ctx.ui.custom<string | undefined>((_tui, _theme, keys, done) => ({
        render: () => ["Repro: custom question. Enter selects A; Escape cancels."],
        invalidate() {},
        handleInput(data: string) {
          if (keys.matches(data, "tui.select.confirm")) done("A");
          else if (keys.matches(data, "tui.select.cancel")) done(undefined);
        },
      }));
      default: throw new Error(`Unknown probe kind: ${kind}`);
    }
  }

  pi.registerCommand("probe", {
    description: "Regression fixture: prompt without starting an agent run",
    handler: async (args, ctx) => {
      const answer = await prompt(args.trim(), ctx);
      log({ event: "answer", kind: args.trim(), answer: answer ?? null });
    },
  });
  pi.registerCommand("probe-exit", {
    description: "Regression fixture: shut down normally",
    handler: async (_args, ctx) => ctx.shutdown(),
  });
  pi.registerTool({
    name: "question",
    label: "Question",
    description: "Regression fixture: ask the user once",
    parameters: Type.Object({ kind: Type.String() }),
    async execute(_id, args, _signal, _update, ctx) {
      const answer = args.kind === "gate" ? "approved" : await prompt(args.kind, ctx);
      log({ event: "answer", kind: args.kind, answer: answer ?? null });
      return { content: [{ type: "text", text: JSON.stringify({ answer: answer ?? null }) }], details: {} };
    },
  });
  pi.on("tool_call", async (event, ctx) => {
    if (event.toolName === "question" && event.input.kind === "gate") {
      const answer = await ctx.ui.confirm("Permission Required", "Allow harmless question tool?");
      log({ event: "permission_answer", answer });
      if (!answer) return { block: true, reason: "User declined" };
    }
  });
}
