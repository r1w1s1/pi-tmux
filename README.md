# pi-tmux

Lightweight, event-driven [Pi coding agent](https://github.com/earendil-works/pi)
integration for [tmux](https://github.com/tmux/tmux). Pane-level agent status
without polling, daemons, or additional dependencies.

Each interactive Pi pane contributes a plain-text label to its window in the
status bar. Multiple panes and windows are independent. No window renaming,
animations, color changes, keybindings, or Nerd Font is required.

```text
Without Pi:  0:code  1:shell
With Pi:     0:code [pi 0:working]  1:shell
Two panes:   0:code [pi 0:working] [pi 1:waiting]  1:shell
After exit:  0:code  1:shell
```

## Requirements

- Pi with its public extension API and `agent_settled` / `ui_prompt_*` events.
- tmux available on Pi's `PATH`, with pane user options and pane format loops.
- Pi running interactively inside a local tmux server.

Tested with **Pi 1.8.0** and **tmux 3.8** on Linux. Other versions and operating
systems have not been verified. No platform-specific package manager or system
configuration is required.

## Installation

Clone and copy the two files; no package installation or build step is needed:

```sh
git clone git@github.com:r1w1s1/pi-tmux.git
cd pi-tmux
mkdir -p ~/.pi/agent/extensions ~/.config/tmux
cp -i pi-tmux.ts ~/.pi/agent/extensions/pi-tmux.ts
cp -i pi-tmux.conf ~/.config/tmux/pi-tmux.conf
```

Back up `~/.tmux.conf` before editing it. For a minimal index/name status bar,
add this line **after** your existing window-format settings:

```tmux
source-file -q ~/.config/tmux/pi-tmux.conf
```

Then reload tmux configuration from inside the intended server:

```sh
tmux source-file ~/.tmux.conf
```

Start a new Pi instance, or use `/reload` in an existing instance when convenient.
Neither the tmux server nor existing sessions need restarting. Do not load the
extension both through auto-discovery and another explicit extension path.

**Customized status bar?** Read the next section before sourcing the supplied
configuration: it replaces both window formats with a minimal index/name layout.

## Configuration and customization

`pi-tmux.conf` only sets `window-status-format` and
`window-status-current-format`. Its base layout is ` #I:#W `, with bold text for
the current window. Shell-only windows keep that layout; the configuration does
not change styles, status-left/right, names, or keybindings.

To preserve an existing customized layout, **do not source the supplied file
unchanged**. Instead append this expression to each of your existing normal and
current window formats, preserving all other text, flags, spacing, and styling:

```tmux
#{P:#{?#{&&:#{@pi_tmux_owner},#{@pi_tmux_state}}, [pi #P:#{@pi_tmux_state}],}}
```

The `P` loop visits all panes in the window, including inactive panes. Each
registered Pi contributes its pane index (`#P`) and state. With no registered Pi,
the expression contributes nothing. This avoids competing window-level writes
when several Pi instances share a window.

For example, an existing normal format with window flags could become:

```tmux
setw -g window-status-format ' #I:#W#F#{P:#{?#{&&:#{@pi_tmux_owner},#{@pi_tmux_state}}, [pi #P:#{@pi_tmux_state}],}} '
```

Edit the label text or add tmux styling in your own format as desired. Keep the
`@pi_tmux_owner` and `@pi_tmux_state` option names consistent with the extension.
Status-bar plugins may overwrite these formats: customize the plugin's format
setting or load your final formats afterward. Labels consume width and may
cause earlier truncation of the window list on narrow terminals.

## Agent states

| State | Meaning |
| --- | --- |
| `idle` | Pi has started, or the agent run was cancelled. |
| `working` | The agent is running, retrying, continuing queued work, or compacting. |
| `waiting` | A blocking extension UI prompt is waiting for interaction. |
| `completed` | The agent run settled, or manual compaction succeeded. |
| `error` | The settled response or compaction failed. |

Example labels: `[pi 0:idle]`, `[pi 0:working]`, `[pi 0:waiting]`,
`[pi 0:completed]`, `[pi 0:error]`.

Closing a prompt restores the underlying state. Completed/error labels persist
until another lifecycle transition or shutdown; they do not fade or clear on
focus. Completed means the run settled, not that its work was independently
verified. A recovered tool failure does not itself mark the whole run as Error.

## Architecture

The single-file extension subscribes to Pi's **public extension API**. It observes
`session_start`, `agent_start`, `message_end`, `agent_settled`, `ui_prompt_start`,
`ui_prompt_end`, compaction events, and `session_shutdown`. It does not patch Pi,
parse terminal output, or inspect response text to guess whether interaction is
needed. `agent_settled`, rather than `agent_end`, avoids premature completion
while retries or queued runs remain. A successful retry replaces an earlier
failed response.

The extension targets the exact socket from `$TMUX` and pane from `$TMUX_PANE`.
Only TUI mode may claim ownership; RPC, JSON, and print modes stay inactive.
It writes two pane options:

- `@pi_tmux_owner`: process ID plus a random runtime token.
- `@pi_tmux_state`: one of the five fixed state words.

Writes are serialized/coalesced and guarded by ownership comparisons inside
tmux. Unchanged states do not spawn tmux clients. Transitions use short-lived,
time-limited clients through `pi.exec`; native option changes redraw the status
bar. No polling, timers, background service, or extra runtime library is added.
Prompts, responses, session paths, and credentials are not published into tmux.

Normal shutdown, reload, and session replacement release ownership. A live owner
is not displaced, and stale owners can be reclaimed on a later startup. The
extension does not edit other extensions or install global tmux hooks.

## Limitations and testing

- **SIGKILL cannot run cleanup.** A stale label may remain until Pi starts again
  in that pane, the pane is destroyed, or its two options are manually cleared.
  PID reuse can conservatively prevent reclamation; verify no owning Pi remains
  before manually clearing state.
- **Waiting is not semantic question detection.** It covers public blocking
  extension UI prompt events, not all built-in dialogs, ordinary assistant
  questions, external permission systems, or arbitrary extension-specific events.
- Ownership assumes a local server and shared PID namespace. Remote/shared-server
  PID namespaces are not supported.
- tmux failures are cosmetic and do not interrupt Pi. Failed writes or cleanup
  can leave stale state; there is no periodic repair.
- A second live Pi in the same pane cannot claim an already-owned pane. Use
  separate panes for independent instances.

Validation covered all five states with actual Pi TUI events and an offline test
provider; concurrent windows/panes, retries, cancellation, compaction, ownership,
reload, shutdown, SIGTERM, and SIGKILL reclamation were also exercised. Native
redraw worked with `status-interval=0`; idle event replay spawned no tmux clients.
These were development checks, not a bundled portable test suite. No fixed CPU
or memory guarantee is claimed.

## Removal

1. Remove the `source-file` line, or remove the label expression from your custom
   window formats. Restore your previous formats or tmux configuration backup.
2. Move `pi-tmux.ts` out of `~/.pi/agent/extensions/`, or delete only that file.
3. Use `/reload` in Pi instances that loaded it, or exit them normally, to run
   cleanup. Moving the file alone does not unload already-running code.
4. Run `tmux source-file ~/.tmux.conf`. Remove the unused
   `~/.config/tmux/pi-tmux.conf` if desired.

No server restart is needed. After verifying a pane has no owning Pi, hard-kill
residue can be removed from the intended tmux server with:

```sh
tmux set-option -pu -t %PANE_ID @pi_tmux_state
tmux set-option -pu -t %PANE_ID @pi_tmux_owner
```

Replace `%PANE_ID` with the exact pane ID from `tmux list-panes`. For another
server, pass `-S /path/to/socket` to each tmux command. Do not remove unrelated
extensions or user options.

## License and credits

[MIT](LICENSE). This is an original integration developed against Pi's public
API and tmux's native commands/formats; no third-party extension source is
vendored. Pi is MIT-licensed; tmux uses the ISC license.

Thanks to the [Pi contributors](https://github.com/earendil-works/pi) and
[tmux contributors](https://github.com/tmux/tmux). Related integrations reviewed
during design include [pi-tmux-extensions](https://github.com/enlavin/pi-tmux-extensions),
[bhenriq/pi-tmux-status](https://github.com/bhenriq/pi-tmux-status), and
[muzammil-iftikhar/pi-tmux-status](https://github.com/muzammil-iftikhar/pi-tmux-status).
