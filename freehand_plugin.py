#!/usr/bin/env python3
"""FreeHand plugin for Herdr.

Actions:
  start          split the current pane and run FreeHand there (resumes a session when the
                 selected text is a FreeHand session id or prefix)
  install-hooks  install the state-reporting hooks and script under ~/.freehand
  status         show whether the hooks are installed and which panes report FreeHand
  remove-hooks   remove the reporting hooks and script from ~/.freehand
"""
from __future__ import annotations

import json
import os
import re
import shlex
import shutil
import subprocess
import sys
from pathlib import Path

PLUGIN_ROOT = Path(__file__).resolve().parent
REPORTER_NAME = "herdr_agent_state.py"
REPORTER_SRC = PLUGIN_ROOT / "hooks" / REPORTER_NAME


def env(name, default=""):
    return os.environ.get(name) or default


def herdr_bin():
    return env("HERDR_BIN_PATH", "herdr")


def herdr(args, timeout=20):
    proc = subprocess.run([herdr_bin(), *args], capture_output=True, text=True, timeout=timeout)
    out = proc.stdout.strip()
    data = None
    if out:
        try:
            data = json.loads(out)
        except ValueError:
            data = None
    return proc.returncode, out, proc.stderr.strip(), data


def context():
    raw = env("HERDR_PLUGIN_CONTEXT_JSON")
    if not raw:
        return {}
    try:
        data = json.loads(raw)
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}


def freehand_home():
    return Path(env("FREEHAND_HOME") or (Path.home() / ".freehand"))


def current_pane():
    ctx = context()
    for candidate in (
        ctx.get("focused_pane_id"),
        env("HERDR_PANE_ID"),
        env("HERDR_ACTIVE_PANE_ID"),
    ):
        if candidate:
            return candidate
    return ""


def current_cwd(pane):
    ctx = context()
    for candidate in (
        ctx.get("focused_pane_cwd"),
        ctx.get("workspace_cwd"),
        env("HERDR_ACTIVE_PANE_CWD"),
    ):
        if candidate and Path(candidate).is_dir():
            return candidate
    if pane:
        rc, _out, _err, data = herdr(["pane", "get", pane])
        if rc == 0 and isinstance(data, dict):
            p = (data.get("result") or {}).get("pane") or {}
            for key in ("cwd", "foreground_cwd"):
                cwd = p.get(key)
                if cwd and Path(cwd).is_dir():
                    return cwd
    rc, _out, _err, data = herdr(["workspace", "list"])
    if rc == 0 and isinstance(data, dict):
        for ws in (data.get("result") or {}).get("workspaces") or []:
            if ws.get("focused"):
                for key in ("cwd", "identity_cwd"):
                    cwd = ws.get(key)
                    if cwd and Path(cwd).is_dir():
                        return cwd
    return str(Path.home())


def resolve_session(text):
    """Return the full session id when *text* uniquely prefixes one under ~/.freehand/sessions."""
    text = (text or "").strip()
    if not 6 <= len(text) <= 64 or not re.match(r"^[0-9a-zA-Z][0-9a-zA-Z-]*$", text):
        return None
    root = freehand_home() / "sessions"
    try:
        matches = [p.name for p in root.iterdir() if p.is_dir() and p.name.startswith(text)]
    except OSError:
        return None
    return matches[0] if len(matches) == 1 else None


def cmd_start():
    pane = current_pane()
    cwd = current_cwd(pane)
    split_args = ["pane", "split"]
    if pane:
        split_args.append(pane)
    split_args += ["--direction", "right", "--cwd", cwd, "--focus"]
    rc, out, err, data = herdr(split_args)
    if rc != 0:
        sys.stderr.write(err or out or "pane split failed\n")
        return 1
    new_pane = (((data or {}).get("result") or {}).get("pane") or {}).get("pane_id")
    if not new_pane:
        sys.stderr.write("pane split returned no pane_id: %s\n" % out)
        return 1
    sid = resolve_session(context().get("selected_text"))
    command = "freehand"
    if sid:
        command += " --resume " + shlex.quote(sid)
    rc, out, err, _ = herdr(["pane", "run", new_pane, command])
    if rc != 0:
        sys.stderr.write(err or out or "pane run failed\n")
        return 1
    print(json.dumps({"pane_id": new_pane, "cwd": cwd, "command": command}, ensure_ascii=False))
    return 0


def hook_command(sub, python_bin=None, script=None):
    py = python_bin or shutil.which("python3") or sys.executable
    script = script or (freehand_home() / "hooks" / REPORTER_NAME)
    return "%s %s %s" % (shlex.quote(py), shlex.quote(str(script)), sub)


def _strip_ours(entries):
    kept = []
    for item in entries or []:
        cmd = item.get("command") if isinstance(item, dict) else item
        if isinstance(cmd, str) and REPORTER_NAME in cmd:
            continue
        kept.append(item)
    return kept


def load_config():
    path = freehand_home() / "config.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return path, {}
    except ValueError as exc:
        raise SystemExit("%s is not valid JSON: %s" % (path, exc))
    if not isinstance(data, dict):
        raise SystemExit("%s is not a JSON object" % path)
    return path, data


def save_config(path, data):
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(data, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    os.replace(tmp, path)


def cmd_install_hooks():
    home = freehand_home()
    hooks_dir = home / "hooks"
    hooks_dir.mkdir(parents=True, exist_ok=True)
    dst = hooks_dir / REPORTER_NAME
    if dst.resolve() != REPORTER_SRC.resolve():
        shutil.copyfile(REPORTER_SRC, dst)
    os.chmod(dst, 0o755)
    path, cfg = load_config()
    hooks = cfg.get("hooks")
    if not isinstance(hooks, dict):
        hooks = {}
    for event, sub in (("on_session_start", "session-start"), ("post_turn", "turn-end")):
        entries = _strip_ours(hooks.get(event))
        entries.append({"command": hook_command(sub), "timeout_s": 5})
        hooks[event] = entries
    cfg["hooks"] = hooks
    if path.exists():
        backup = path.with_name(path.name + ".bak-freehand-plugin")
        if not backup.exists():
            shutil.copyfile(path, backup)
    save_config(path, cfg)
    print(json.dumps({
        "script": str(dst),
        "config": str(path),
        "on_session_start": hook_command("session-start"),
        "post_turn": hook_command("turn-end"),
    }, ensure_ascii=False))
    return 0


def cmd_remove_hooks():
    path, cfg = load_config()
    hooks = cfg.get("hooks")
    if isinstance(hooks, dict):
        for event in ("on_session_start", "post_turn"):
            if event in hooks:
                kept = _strip_ours(hooks.get(event))
                if kept:
                    hooks[event] = kept
                else:
                    del hooks[event]
        if not hooks:
            cfg.pop("hooks", None)
        save_config(path, cfg)
    dst = freehand_home() / "hooks" / REPORTER_NAME
    try:
        dst.unlink()
    except OSError:
        pass
    print(json.dumps({"removed": str(dst), "config": str(path)}, ensure_ascii=False))
    return 0


def cmd_status():
    path, cfg = load_config()
    hooks = cfg.get("hooks") if isinstance(cfg.get("hooks"), dict) else {}

    def installed(event):
        for item in hooks.get(event) or []:
            cmd = item.get("command") if isinstance(item, dict) else item
            if isinstance(cmd, str) and REPORTER_NAME in cmd:
                return cmd
        return None

    agents = []
    rc, _out, _err, data = herdr(["agent", "list"])
    if rc == 0 and isinstance(data, dict):
        for a in (data.get("result") or {}).get("agents") or []:
            if a.get("agent") == "freehand":
                agents.append({
                    "pane_id": a.get("pane_id"),
                    "status": a.get("agent_status"),
                    "name": a.get("name"),
                    "cwd": a.get("cwd"),
                })
    print(json.dumps({
        "config": str(path),
        "script": str(freehand_home() / "hooks" / REPORTER_NAME),
        "script_exists": (freehand_home() / "hooks" / REPORTER_NAME).is_file(),
        "on_session_start": installed("on_session_start"),
        "post_turn": installed("post_turn"),
        "freehand_agents": agents,
    }, ensure_ascii=False, indent=1))
    return 0


def main(argv):
    if not argv:
        return 2
    cmd = argv[0]
    if cmd == "start":
        return cmd_start()
    if cmd == "install-hooks":
        return cmd_install_hooks()
    if cmd == "remove-hooks":
        return cmd_remove_hooks()
    if cmd == "status":
        return cmd_status()
    sys.stderr.write("unknown subcommand: %s\n" % cmd)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
