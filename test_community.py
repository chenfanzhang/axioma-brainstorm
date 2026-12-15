"""Public defaults, transport boundaries and isolation. All sessions are synthetic."""
from __future__ import annotations

from contextlib import redirect_stdout, redirect_stderr
from io import StringIO
from pathlib import Path
import json
import os
import tempfile
import time
import unittest
from unittest.mock import patch
import uuid

import brainstorm
import bridge
import demo
import sessions


def token():
    return str(uuid.uuid4())


class CommunityTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))

    def start(self, **kw):
        r = brainstorm.Rooms(self.root, **kw)
        self.addCleanup(r.db.close)
        return r, r.state()["room"]

    def wait(self, r, room):
        until = time.monotonic() + 4
        while time.monotonic() < until:
            state = r.state(room)
            if not state["busy"]:
                return state
            time.sleep(.005)
        self.fail("The offline discussion did not finish.")

    def test_new_rooms_never_inherit_a_source_or_a_window(self):
        r, rid = self.start()
        for room in (rid, r.create("Another topic")):
            state = r.state(room)
            self.assertFalse(state["mcpEnabled"])
            self.assertFalse(state["demo"])
            self.assertEqual(state["msgs"], [])
            for a, seat in state["seats"].items():
                self.assertIsNone(seat["source"])
                self.assertIsNone(seat["sid"])
                self.assertEqual(seat["bridge"], "offline")
                with self.assertRaises(ValueError):
                    r.change(dict(action="invite", room=room, agent=a))

    def test_demo_cannot_connect_even_if_clients_and_mcp_are_available(self):
        def forbidden(*args, **kwargs):
            raise AssertionError("Unexpected client or session lookup")
        with patch.object(brainstorm, "binary", forbidden), patch.object(sessions, "list_sources", forbidden), \
             patch.object(demo, "DELAY_SECONDS", 0):
            r, rid = self.start(demo=True, enable_mcp=True, ask=forbidden)
            self.assertTrue(r.state()["demo"])
            self.assertFalse(r.state()["mcpEnabled"])
            for action in ("invite", "revoke", "bind", "choose_model", "sources"):
                with self.assertRaises(ValueError):
                    r.change(dict(action=action, agent="codex", source=token(), room=rid))
            self.assertEqual(r.change(dict(action="models", agent="claude"))["options"], [])
            for language, phrase in (("en", "ten testers"), ("zh", "十位")):
                r.change(dict(action="send", key=token(), room=rid, body="Test", language=language))
                st = self.wait(r, rid)
                self.assertEqual(st["floor"]["outcome"], "resolved")
                self.assertEqual(st["floor"]["calls"], 6)
                self.assertEqual(st["msgs"][-1]["phase"], "conclusion")
                self.assertIn(phrase, st["msgs"][-1]["body"])

    def test_cross_room_metadata_and_unselected_markers_stay_out_of_prompts(self):
        private, other, credential = token(), token(), token()
        original = self.root / "unselected"
        original.write_text(private, encoding="utf-8")
        requests = []
        def ask(a, folder, prompt, sid, src, stop, **options):
            requests.append((a, str(folder), prompt, sid, src))
            info = json.loads(prompt.split("\n", 1)[1])
            if info["发言阶段"] == "chair":
                return sid, json.dumps(dict(verdict="resolved", summary="Use the pilot",
                    reasons="Lower risk", disagreement="", next_step="Invite testers", speakers=[], question=""))
            return sid or token(), a + " recommends a pilot."
        out = StringIO()
        with patch.dict(os.environ, OPENAI_API_KEY=credential), redirect_stdout(out), redirect_stderr(out):
            r, rid = self.start(ask=ask)
            second = r.create(other)
            r.change(dict(action="send", room=second, body=other, key=token(), who="note"))
            r.change(dict(action="send", room=rid, body="Plan the pilot", key=token(), who="free"))
            state = self.wait(r, rid)
        self.assertEqual(len(requests), 4)
        self.assertEqual(state["floor"]["outcome"], "resolved")
        self.assertTrue(all(src is None and rid in path for _,path,_,_,src in requests))
        # Other titles appear only in navigation, never in the room feed or prompts.
        exposed = json.dumps([requests, state["msgs"], state["floor"], state["seats"], out.getvalue()])
        for marker in (private, other, credential):
            self.assertNotIn(marker, exposed)

    def test_paired_access_is_explicit_and_is_revocable(self):
        r, rid = self.start(enable_mcp=True)
        receipt = r.change(dict(action="invite", room=rid, agent="claude"))
        token_value = r.bridge.handle(dict(op="join", code=receipt["code"]))["token"]
        self.assertNotIn(token_value, str(r.state(rid)))
        r.change(dict(action="revoke", room=rid, agent="claude"))
        self.assertFalse(r.bridge.handle(dict(op="say", token=token_value, text="old", turn_id="x"))["ok"])
        self.assertFalse(r.bridge.handle(dict(op="wait", token=token_value))["ok"])
        self.assertEqual(bridge._PORT.parent, brainstorm.DATA)

    def test_unrecognized_language_and_invalid_unicode_never_start_a_thread(self):
        r, rid = self.start(ask=lambda *args: self.fail("Unexpected call"))
        for text, language in [("test", "other"), ("\ud808", "en"), ("\x00", "zh")]:
            with self.assertRaises(ValueError):
                r.change(dict(action="send", room=rid, key=token(), body=text, language=language))
        self.assertEqual(r.state(rid)["msgs"], [])


if __name__ == "__main__":
    unittest.main()
