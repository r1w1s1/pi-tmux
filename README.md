# pi-tmux

Lightweight, event-driven integration for the [Pi coding agent](https://github.com/earendil-works/pi)
and [tmux](https://github.com/tmux/tmux). Displays agent status directly in the tmux
status bar, without polling, daemons, or additional dependencies.

```text
Without Pi:  0:code  1:shell
With Pi:     [pi: 0:working]  1:shell
Two panes:   [pi: 0:working] [pi: 1:waiting]  1:shell
After exit:  0:code  1:shell
```

## Requirements

Tested with Pi 1.8.0 and tmux 3.8 on Linux. Requires Pi's `agent_settled` and
`ui_prompt_*` events, tmux pane options and format loops, and `tmux` on `PATH`.
Only interactive Pi inside a local tmux server is supported.

## Installation

```sh
git clone https://github.com/r1w1s1/pi-tmux.git
cd pi-tmux
mkdir -p ~/.pi/agent/extensions ~/.config/tmux
cp -i pi-tmux.ts ~/.pi/agent/extensions/
cp -i pi-tmux.conf ~/.config/tmux/
```

Back up `~/.tmux.conf`. The supplied configuration replaces both window formats
with compact Pi labels and an index/name fallback for windows without Pi;
for a customized bar, see below instead. Add this
line after existing window-format settings:

```tmux
source-file -q ~/.config/tmux/pi-tmux.conf
```

Run `tmux source-file ~/.tmux.conf`, then start Pi or use `/reload` in Pi.
No server restart is needed. Load the extension only once.

### Install with Pi

Already using Pi? Copy the following prompt into your agent:

> Install pi-tmux from https://github.com/r1w1s1/pi-tmux following the README instructions. Check compatibility, preserve my existing tmux configuration, ask whether I prefer monochrome or colored states, and verify the installation without restarting tmux or interrupting running sessions.

### NixOS installation

Keep a checkout at `/etc/nixos/pi-tmux` and merge this into your existing
`configuration.nix`. Replace `alice` with your existing username; keep your
current compatible Pi package if it is already configured:

```nix
{ pkgs, ... }:
let
  piTmux = pkgs.callPackage ./pi-tmux/package.nix { };
in
{
  environment.systemPackages = [ pkgs.pi-coding-agent ];
  environment.etc."pi-tmux".source = "${piTmux}/share/pi-tmux";

  systemd.user.tmpfiles.users.alice.rules = [
    "L %h/.pi/agent/extensions/pi-tmux.ts - - - - /etc/pi-tmux/pi-tmux.ts"
  ];

  programs.tmux = {
    enable = true;
    extraConfig = "source-file /etc/pi-tmux/pi-tmux.conf";
  };
}
```

The package installs only the extension, tmux configuration, and license; it
adds no runtime dependencies. No flake or Home Manager is needed. Rules run
when the systemd user manager starts and during NixOS user activation;
`nixos-rebuild switch` also runs user activation for existing user managers.
To apply the rules immediately in an existing login session if needed, run
`systemd-tmpfiles --user --create` without sudo; no logout is required. Then
start Pi or use `/reload` to load the symlinked extension.

The `L` rule preserves existing files and links. If you installed manually,
back up and move only the old extension out of Pi's extension directory first;
do not load it twice. The stable `/etc/pi-tmux` link follows system upgrades.
This example assumes Pi's default `~/.pi/agent` directory.

For a running tmux server, use `tmux source-file /etc/pi-tmux/pi-tmux.conf`.
Your `~/.tmux.conf` is not changed, but its settings may override the system
formats; add that same source line at its end if needed. The packaged formats
replace window labels as described above; see Customization to retain yours.

## Customization

The supplied configuration shows `[pi: pane-index:state]` for each Pi pane,
replacing the window index/name while Pi is present. The number is the pane
index, not the window index. Windows without Pi retain their index/name, which
also returns when Pi exits. The current window remains bold.

To keep an existing status bar, append this expression to both
`window-status-format` and `window-status-current-format` instead of sourcing
`pi-tmux.conf`:

```tmux
#{P:#{?#{&&:#{@pi_tmux_owner},#{@pi_tmux_state}}, [pi: #P:#{?#{==:#{@pi_tmux_color},on},#[fg=#{s/^idle$/brightblack/;s/^working$/yellow/;s/^waiting$/blue/;s/^completed$/green/;s/^error$/red/:@pi_tmux_state}]#{@pi_tmux_state}#[fg=default],#{@pi_tmux_state}}],}}
```

Each Pi pane adds its index and state; without Pi, the expression adds nothing.
Keep your existing text and styling. Label text may be changed, but retain the
option names. With status-bar plugins, edit their format settings or apply your
formats afterward. Window names, base styles, and keybindings are not changed.

## Optional color

Monochrome is the default. To color only the state word, add this to
`~/.tmux.conf` and reload it:

```tmux
set -g @pi_tmux_color on
```

Use `off` to return to monochrome. An unset option, or any value other than
`on`, also keeps the original unstyled state text. To switch immediately:

```sh
tmux set -g @pi_tmux_color on
tmux set -g @pi_tmux_color off
```

No Pi reload is needed. Reloading `~/.tmux.conf` reapplies any value set there.
Colors are gray (`brightblack`) for idle, yellow for working, blue for waiting,
green for completed, and red for error; actual shades depend on the terminal
palette. Prefixes, pane indexes, brackets, backgrounds, and current-window bold
are unchanged. No extra processes or polling are used.

The color branch restores the foreground with `#[fg=default]`, preserving bold
and other attributes. For a custom format with an inline foreground before the
Pi label, replace that reset in the expression with the original foreground
(for example, `#[fg=cyan]`) to preserve the color of following text. A custom
`status-format` must provide the appropriate window default.

## Agent states

| State | Meaning |
| --- | --- |
| `idle` | Pi has started, or an agent run/manual compaction was cancelled. |
| `working` | The agent is running, retrying, continuing queued work, or compacting. |
| `waiting` | A blocking extension UI prompt is waiting for interaction. |
| `completed` | The agent run settled, or manual compaction succeeded. |
| `error` | The settled response or compaction failed. |

Completed/error labels remain until another transition or exit, not until focus.
Cancelling compaction alone preserves an active agent's response outcome; only
cancelling the agent itself makes that run settle to `idle`.
Completed does not mean the work was independently verified.

## Limitations

- Waiting covers extension UI prompts, not ordinary assistant questions or all
  built-in dialogs.
- SIGKILL can leave stale labels. Restart Pi in that pane, destroy the pane, or
  clear its `@pi_tmux_state` and `@pi_tmux_owner` pane options after verifying no
  owning Pi remains. PID reuse may prevent automatic reclamation.
- Use separate panes for concurrent instances. Remote/shared PID namespaces are
  unsupported; tmux failures may leave stale labels.

## Removal

Remove the source line or label expression and restore your previous window
formats. Remove `~/.pi/agent/extensions/pi-tmux.ts`, then `/reload` affected Pi
instances or exit them normally to clean up. Reload `~/.tmux.conf` and remove
the unused `~/.config/tmux/pi-tmux.conf`. No server restart is needed.

## Regression tests

Run `python3 tests/run.py` to exercise interactive prompt status transitions in
an isolated Pi TUI and tmux server. The suite uses a deterministic local model
stub, with no external LLM service or credentials. Run
`node --test tests/publish.test.mjs` for deterministic lifecycle tests and
`python3 tests/compaction.py` for real auto-compaction cancellation.
See [tests/README.md](tests/README.md) for coverage, execution requirements,
limitations, and the optional CPU/memory/publication benchmark.

## License and credits

[MIT](LICENSE). Original implementation; no third-party extension code is vendored.
Thanks to the Pi and tmux contributors. Related projects reviewed during design:
[pi-tmux-extensions](https://github.com/enlavin/pi-tmux-extensions),
[bhenriq/pi-tmux-status](https://github.com/bhenriq/pi-tmux-status), and
[muzammil-iftikhar/pi-tmux-status](https://github.com/muzammil-iftikhar/pi-tmux-status).
