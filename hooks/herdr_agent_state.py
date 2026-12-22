#!/usr/bin/env python3
"""Report FreeHand agent state to Herdr (https://herdr.dev/docs/add-herdr-support).

Installed as FreeHand user hooks in ~/.freehand/config.json:

    "hooks": {
      "on_session_start": [{"command": "python3 ~/.freehand/hooks/herdr_agent_state.py session-start"}],
      "post_turn":        [{"command": "python3 ~/.freehand/hooks/herdr_agent_state.py turn-end"}]
    }

Subcommands:
  session-start  report idle + session id + resume command, then start a journal watcher
  turn-end       report idle after a turn (post_turn hook)
  watch          background loop: journal "user" -> working, "turn_end"/"interrupt" -> idle,
                 process exit -> release the pane

Outside a Herdr pane (HERDR_ENV != 1) every subcommand is a no-op.
"""
from __future__ import annotations

import fcntl
import json
import os
import signal
import socket
import subprocess
import sys
import time
from pathlib import Path

SOURCE = "freehand"
AGENT = "freehand"
RESUME_COMMAND = "freehand"


def herdr_env():
    if os.environ.get("HERDR_ENV") != "1":
        return None
    pane = os.environ.get("HERDR_PANE_ID")
    sock = os.environ.get("HERDR_SOCKET_PATH")
    if not pane or not sock:
        return None
    return pane, sock


def freehand_home() -> Path:
    return Path(os.environ.get("FREEHAND_HOME") or (Path.home() / ".freehand"))


def session_dir(sid: str) -> Path:
    return freehand_home() / "sessions" / sid


_seq = 0


def next_seq() -> int:
    global _seq
    now = int(time.time() * 1_000_000)
    _seq = max(_seq + 1, now)
    return _seq


def send(method: str, params: dict, timeout: float = 0.8) -> bool:
    env = herdr_env()
    if env is None:
        return False
    pane, sock_path = env
    body = {
        "id": "%s:%d" % (SOURCE, time.time_ns()),
        "method": method,
        "params": {"pane_id": pane, "source": SOURCE, "agent": AGENT, **params},
    }
    try:
        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        s.settimeout(timeout)
        s.connect(sock_path)
        s.sendall((json.dumps(body, ensure_ascii=False) + "\n").encode("utf-8"))
        try:
            s.recv(65536)
        except OSError:
            pass
        s.close()
        return True
    except OSError:
        return False


def report_state(state: str, sid: str = None, message: str = None) -> bool:
    params = {"state": state, "seq": next_seq()}
    if sid:
        params["agent_session_id"] = sid
        params["resume_argv"] = [RESUME_COMMAND, "--resume", sid]
    if message:
        params["message"] = message
    return send("pane.report_agent", params)


def release() -> bool:
    return send("pane.release_agent", {"seq": next_seq()})


def read_event() -> dict:
    try:
        raw = sys.stdin.read()
        data = json.loads(raw) if raw.strip() else {}
    except (OSError, ValueError):
        data = {}
    return data if isinstance(data, dict) else {}


def state_paths(pane: str):
    base = freehand_home() / "herdr"
    base.mkdir(mode=0o700, parents=True, exist_ok=True)
    safe = "".join(c if (c.isalnum() or c in "-_") else "_" for c in pane)
    return base / (safe + ".pid"), base / (safe + ".lock")


def freehand_ancestor_pid():
    """PID of the FreeHand process that ran this hook (the hook itself is a child of it)."""
    try:
        out = subprocess.check_output(["ps", "-ax", "-o", "pid=,ppid=,command="], text=True)
    except (OSError, subprocess.SubprocessError):
        return None
    table = {}
    for line in out.splitlines():
        parts = line.strip().split(None, 2)
        if len(parts) == 3:
            try:
                table[int(parts[0])] = (int(parts[1]), parts[2])
            except ValueError:
                continue
    pid = os.getpid()
    for _ in range(12):
        info = table.get(pid)
        if info is None:
            return None
        ppid, _cmd = info
        if ppid <= 1:
            return None
        parent = table.get(ppid)
        if parent:
            pcmd = parent[1].strip()
            if "herdr_agent_state" not in pcmd and pcmd.endswith("freehand"):
                return ppid
        pid = ppid
    return None


def process_alive(pid: int, verify: bool = False) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    if not verify:
        return True
    try:
        out = subprocess.check_output(
            ["ps", "-o", "command=", "-p", str(pid)], text=True, stderr=subprocess.DEVNULL
        )
    except (OSError, subprocess.SubprocessError):
        return True
    return "freehand" in out and "herdr_agent_state" not in out


def start_watcher(sid: str) -> None:
    env = herdr_env()
    if env is None:
        return
    pane = env[0]
    pid = freehand_ancestor_pid()
    if not pid:
        return
    pidfile, lockfile = state_paths(pane)
    try:
        old = int(pidfile.read_text().strip())
    except (OSError, ValueError):
        old = 0
    if old and old != os.getpid():
        try:
            os.kill(old, signal.SIGTERM)
        except OSError:
            pass
        deadline = time.time() + 0.5
        while time.time() < deadline:
            try:
                with open(lockfile, "a+") as lf:
                    fcntl.flock(lf, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    fcntl.flock(lf, fcntl.LOCK_UN)
                break
            except OSError:
                time.sleep(0.02)
    journal = session_dir(sid) / "log" / "journal.jsonl"
    try:
        offset = journal.stat().st_size
    except OSError:
        offset = 0
    subprocess.Popen(
        [sys.executable, os.path.abspath(__file__), "watch", sid, str(pid), str(offset)],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
        env=os.environ.copy(),
    )


def session_is_interactive(sid: str) -> bool:
    """TUI sessions are the ones Herdr can display; headless (-p/web/acp) sessions stay out of the sidebar."""
    try:
        data = json.loads((session_dir(sid) / "session.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return True
    return bool(data.get("interactive", True))


def cmd_session_start() -> int:
    if herdr_env() is None:
        return 0
    sid = read_event().get("session")
    if not isinstance(sid, str) or not sid:
        return 0
    if not session_is_interactive(sid):
        return 0
    report_state("idle", sid)
    start_watcher(sid)
    return 0


def cmd_turn_end() -> int:
    if herdr_env() is None:
        return 0
    sid = read_event().get("session")
    if isinstance(sid, str) and sid:
        report_state("idle", sid)
    return 0


def cmd_watch(argv) -> int:
    env = herdr_env()
    if env is None:
        return 0
    if len(argv) < 3:
        return 0
    sid, pid, offset = argv[0], int(argv[1]), int(argv[2])
    if pid <= 0:
        return 0
    pane = env[0]
    pidfile, lockfile = state_paths(pane)
    lock_fd = open(lockfile, "a+")
    try:
        fcntl.flock(lock_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        lock_fd.close()
        return 0  # another watcher already holds this pane
    try:
        pidfile.write_text(str(os.getpid()))
    except OSError:
        pass
    journal = session_dir(sid) / "log" / "journal.jsonl"
    pos = offset
    state = "idle"
    last_verify = 0.0
    try:
        while True:
            now = time.time()
            if now - last_verify >= 2.0:
                last_verify = now
                if not process_alive(pid, verify=True):
                    release()
                    return 0
            try:
                size = journal.stat().st_size
            except OSError:
                size = pos
            if size < pos:
                pos = 0
            if size > pos:
                try:
                    with journal.open("rb") as f:
                        f.seek(pos)
                        while True:
                            line = f.readline()
                            if not line:
                                break
                            if not line.endswith(b"\n"):
                                break  # partial write, read it next time
                            pos = f.tell()
                            try:
                                event = json.loads(line.decode("utf-8", "replace"))
                            except ValueError:
                                continue
                            kind = event.get("kind")
                            if kind == "user" and not event.get("context_only"):
                                want = "working"
                            elif kind in ("turn_end", "interrupt"):
                                want = "idle"
                            else:
                                continue
                            if want != state:
                                state = want
                                report_state(state, sid)
                except OSError:
                    pass
            time.sleep(0.25)
    finally:
        try:
            if pidfile.is_file() and pidfile.read_text().strip() == str(os.getpid()):
                pidfile.unlink()
        except OSError:
            pass
        lock_fd.close()


def main(argv) -> int:
    if not argv:
        return 2
    cmd = argv[0]
    if cmd == "session-start":
        return cmd_session_start()
    if cmd == "turn-end":
        return cmd_turn_end()
    if cmd == "watch":
        return cmd_watch(argv[1:])
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
