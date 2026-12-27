#!/usr/bin/env python3
"""Regression tests for FreeHand -> Herdr state reporting."""
from __future__ import annotations

import importlib.util
import io
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("herdr_agent_state", ROOT / "hooks" / "herdr_agent_state.py")
assert SPEC is not None and SPEC.loader is not None
mod = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(mod)


class _Done(Exception):
    pass


class FreeHandAncestorTests(unittest.TestCase):
    def run_with_table(self, lines, start_pid=3200):
        out = "\n".join(lines) + "\n"
        with mock.patch.object(mod.subprocess, "check_output", return_value=out), \
                mock.patch("os.getpid", return_value=start_pid):
            return mod.freehand_ancestor_pid()

    def test_plain_freehand(self):
        lines = [
            "1 0 /sbin/launchd",
            "2000 1 -zsh",
            "3000 2000 /Users/x/.local/share/uv/tools/freehand-ai/bin/python /Users/x/.local/bin/freehand",
            "3100 3000 /bin/sh -c /Users/x/.local/bin/python3 /Users/x/.freehand/hooks/herdr_agent_state.py session-start",
            "3200 3100 /Users/x/.local/bin/python3 /Users/x/.freehand/hooks/herdr_agent_state.py session-start",
        ]
        self.assertEqual(self.run_with_table(lines), 3000)

    def test_resume_freehand_with_arguments(self):
        # Herdr restore and `start` with a session id run `freehand --resume <id>` (plus possible flags).
        lines = [
            "1 0 /sbin/launchd",
            "2000 1 -zsh",
            "3000 2000 /Users/x/.local/share/uv/tools/freehand-ai/bin/python /Users/x/.local/bin/freehand --resume 20261228-020149-8fcb84",
            "3100 3000 /bin/sh -c /Users/x/.local/bin/python3 /Users/x/.freehand/hooks/herdr_agent_state.py session-start",
            "3200 3100 /Users/x/.local/bin/python3 /Users/x/.freehand/hooks/herdr_agent_state.py session-start",
        ]
        self.assertEqual(self.run_with_table(lines), 3000)

    def test_module_invocation(self):
        lines = [
            "1 0 /sbin/launchd",
            "2000 1 -zsh",
            "3000 2000 python3 -m freehand --model kimi",
            "3100 3000 /bin/sh -c /Users/x/.local/bin/python3 /Users/x/.freehand/hooks/herdr_agent_state.py session-start",
            "3200 3100 /Users/x/.local/bin/python3 /Users/x/.freehand/hooks/herdr_agent_state.py session-start",
        ]
        self.assertEqual(self.run_with_table(lines), 3000)


class WatcherTurnReportingTests(unittest.TestCase):
    def test_second_turn_after_post_turn_reports_working(self):
        with tempfile.TemporaryDirectory() as tmp:
            env = {
                "HERDR_ENV": "1",
                "HERDR_PANE_ID": "wTEST:p1",
                "HERDR_SOCKET_PATH": str(Path(tmp) / "nonexistent.sock"),
                "FREEHAND_HOME": tmp,
            }
            sid = "20261228-test-session"
            sdir = Path(tmp) / "sessions" / sid
            (sdir / "log").mkdir(parents=True)
            journal = sdir / "log" / "journal.jsonl"
            journal.write_text("", encoding="utf-8")

            reports = []

            def fake_report(state, session_id=None, message=None):
                reports.append(state)
                return True

            def append_event(obj):
                with journal.open("a", encoding="utf-8") as f:
                    f.write(json.dumps(obj) + "\n")

            sleeps = []

            def on_sleep(_seconds):
                idx = len(sleeps)
                sleeps.append(idx)
                if idx == 0:
                    append_event({"kind": "user", "turn": 1, "text": "first"})
                elif idx == 1:
                    # Normal turn completion reports idle via the external post_turn hook, not the journal.
                    stdin = io.StringIO(json.dumps({"session": sid, "status": "replied"}))
                    with mock.patch.object(sys, "stdin", stdin):
                        mod.cmd_turn_end()

                elif idx == 2:
                    append_event({"kind": "user", "turn": 2, "text": "second"})
                elif idx >= 3:
                    raise _Done

            with mock.patch.dict(os.environ, env, clear=False), \
                    mock.patch.object(mod, "report_state", side_effect=fake_report), \
                    mock.patch.object(mod, "process_alive", return_value=True), \
                    mock.patch("time.sleep", side_effect=on_sleep), \
                    self.assertRaises(_Done):
                mod.cmd_watch([sid, str(os.getpid()), "0"])

            # Turn 1 must go idle and turn 2 must report working again (was stuck at local state="working").
            self.assertEqual(reports, ["working", "idle", "working"])


if __name__ == "__main__":
    unittest.main()
