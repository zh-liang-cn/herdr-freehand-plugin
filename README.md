# herdr-freehand-plugin

[中文说明](README.zh-CN.md)

Local [Herdr](https://herdr.dev) plugin for [FreeHand](https://github.com/microsoft/FreeHand).

- `start` — split the current pane to the right (same cwd) and run `freehand`. If the
  selected text is a FreeHand session id or unique prefix, it runs `freehand --resume <id>`.
- `install-hooks` — copy `hooks/herdr_agent_state.py` to `~/.freehand/hooks/` and add
  `on_session_start` / `post_turn` hooks to `~/.freehand/config.json` (idempotent; backs up
  config once to `config.json.bak-freehand-plugin`).
- `status` — show hook installation and panes currently reporting `agent=freehand`.
- `remove-hooks` — remove the hooks and the deployed script.

Requires Herdr 0.9.2+ (for `--agent-session-id` / `resume_argv`) and FreeHand on `PATH`.
macOS and Linux only (the reporter uses Unix sockets and `fcntl`).

## Install

```bash
herdr plugin install zh-liang-cn/herdr-freehand-plugin --yes
herdr plugin action invoke freehand.install-hooks
herdr plugin action invoke freehand.status
```

For local development, link the working tree instead of installing:

```bash
git clone https://github.com/zh-liang-cn/herdr-freehand-plugin
herdr plugin link ./herdr-freehand-plugin
herdr plugin action invoke freehand.install-hooks
```

## Usage

```bash
herdr plugin action invoke freehand.start        # new pane in the focused pane's cwd
```

Or invoke "Start FreeHand" from Herdr's action UI.

Once running, FreeHand reports its state through Herdr's socket API
(`pane.report_agent` / `pane.release_agent`) and resumes after a Herdr restart with
`freehand --resume <session-id>`. Herdr itself needs no binary change; only the
`--kind freehand` shortcut of `herdr agent start` is unavailable because Herdr's
kind enum is compiled in.

How it works:

- `hooks/herdr_agent_state.py` is installed as FreeHand user hooks. `on_session_start`
  reports `idle` with the session id and resume command, then starts a per-pane journal
  watcher (`log/journal.jsonl`): every non-context `kind: "user"` -> `working` (reported on
  every user message so an external `post_turn` `idle` never desyncs it), `turn_end`/`interrupt`
  -> `idle`, FreeHand process exit -> `pane.release_agent`. `post_turn` reports `idle`.
  FreeHand itself is detected among hook ancestors even with flags such as `--resume <id>`.
- Everything is guarded by `HERDR_ENV=1`; headless (`-p` / web / ACP) sessions are not
  reported. Nothing happens outside a Herdr pane.

## Uninstall

```bash
herdr plugin action invoke freehand.remove-hooks
herdr plugin unlink freehand        # or: herdr plugin uninstall freehand
```
