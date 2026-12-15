"""Offline tests. No real models, user conversations, port file or HTTP server."""
import json
import threading
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch, Mock

import bridge


class BridgeTests(unittest.TestCase):
    def setUp(self):
        self.b = bridge.Bridge()
        self.b._POLL = .15
        self.pool = self.enterContext(ThreadPoolExecutor(max_workers=3))
        self.stop = threading.Event()
        self.addCleanup(self.stop.set)

    def pair(self, agent="codex"):
        code = self.b.issue("room", agent)
        self.assertEqual(self.b.status("room", agent), "invited")
        request = {"op": "join", "code": code}
        token = self.b.handle(request)["token"]
        self.assertFalse(self.b.handle(request)["ok"])
        self.assertEqual(self.b.status("room", agent), "joined")
        return token

    def start(self, timeout=1):
        return self.pool.submit(self.b.reply, "room", "codex", "议题", self.stop, timeout)

    def ask(self, token, op="wait", **kw):
        return self.b.handle({"op": op, "token": token, **kw})

    def test_exact_turn_only(self):
        token = self.pair()
        other = self.pair("claude")
        running = self.start()
        turn = self.ask(token)
        self.assertEqual(turn["prompt"], "议题")
        uid = turn["turn_id"]
        for auth, key, text in [(other, uid, "错席"), (token, "bad", "错轮"),
                                (token, uid, "  "), (token, uid, "a" * 24001)]:
            self.assertFalse(self.ask(auth, "say", turn_id=key, text=text)["ok"])
        self.assertTrue(self.ask(token, "say", turn_id=uid, text="赞同")["ok"])
        self.assertFalse(self.ask(token, "say", turn_id=uid, text="重复")["ok"])
        self.assertEqual(running.result(2), "赞同")

    def test_wait_until_discussion_ends_and_reuse_pairing(self):
        token = self.pair()
        self.b.start_meeting("room")
        self.assertEqual(self.ask(token), {"ok": True, "meeting": True})
        self.b._POLL = 2
        pending = self.pool.submit(self.ask, token)
        for _ in range(100):
            if self.b.status("room", "codex") == "waiting":
                break
            time.sleep(.005)
        self.b.finish_meeting("room")
        self.assertEqual(pending.result(1), {"ok": True, "finished": True})
        self.b.start_meeting("room")
        future = self.start()
        turn = self.ask(token)
        self.assertTrue(self.ask(token, "say", turn_id=turn["turn_id"], text="第二场")["ok"])
        self.assertEqual(future.result(1), "第二场")

    def test_cancel_and_timeout_invalidate_old_turns(self):
        token = self.pair()
        for cancel in (False, True):
            running = self.start(.1 if not cancel else 1)
            uid = self.ask(token)["turn_id"]
            if cancel:
                self.stop.set()
            with self.assertRaises(RuntimeError):
                running.result(2)
            self.assertFalse(self.ask(token, "say", turn_id=uid, text="迟到")["ok"])
        self.assertEqual(self.b.status("room", "codex"), "joined")

    def test_waiting_and_revoke(self):
        token = self.pair()
        self.b._POLL = 2
        pending = self.pool.submit(self.ask, token)
        for _ in range(100):
            if self.b.status("room", "codex") == "waiting":
                break
            time.sleep(.005)
        self.assertEqual(self.b.status("room", "codex"), "waiting")
        self.assertFalse(self.ask(token)["ok"])
        self.b.revoke("room", "codex")
        self.assertFalse(pending.result(1)["ok"])
        self.assertEqual(self.b.status("room", "codex"), "offline")
        self.assertFalse(self.ask(token)["ok"])

    def test_reissue_kills_old_grant_and_running_reply(self):
        token = self.pair()
        running = self.start()
        uid = self.ask(token)["turn_id"]
        self.pair()
        with self.assertRaises(RuntimeError):
            running.result(1)
        self.assertFalse(self.ask(token, "say", turn_id=uid, text="旧回答")["ok"])

    def test_invalid_requests_and_expiry(self):
        self.b._INVITE = 0
        code = self.b.issue("room", "codex")
        for req in [None, {}, {"op":"wait", "token":""}, {"op":"join", "code":code},
                    {"op":"wait","token":"非凭据"}, {"op":"read","room":"room"}]:
            self.assertFalse(self.b.handle(req)["ok"])
        with self.assertRaises(RuntimeError):
            self.b.reply("room", "codex", "?", None, .1)

    def test_mcp_stdio_and_credential_boundary(self):
        client = bridge._Client()
        def request(method, params=None):
            return client.process({"id": 1, "method": method, "params": params or {}})["result"]
        self.assertIn("tools", request("initialize")["capabilities"])
        self.assertIsNone(client.process({"method":"notifications/initialized"}))
        self.assertEqual(len(request("tools/list")["tools"]), 3)
        with patch.object(bridge, "_PORT", Mock(read_text=Mock(return_value="8765"))), \
             patch.object(bridge, "_post", side_effect=lambda port, body: self.b.handle(body)):
            code = self.b.issue("room", "codex")
            result = request("tools/call", {"name":"brainstorm_join","arguments":{"code":code}})
            self.assertFalse(result["isError"])
            self.assertNotIn(client.token, str(result))
            self.assertNotIn(code, str(result))
            self.assertTrue(client.call("brainstorm_wait", {"token":"spoof"})["isError"])
            running = self.start()
            turn = json.loads(client.call("brainstorm_wait", {})["content"][0]["text"])
            result = client.call("brainstorm_say", {"turn_id":turn["turn_id"], "text":"收到"})
            self.assertFalse(result["isError"])
            self.assertEqual(running.result(1), "收到")
            self.assertTrue(client.call("brainstorm_join", {"code":code})["isError"])
            self.assertIsNone(client.token)
            self.assertTrue(client.call("brainstorm_wait", {})["isError"])


if __name__ == "__main__":
    unittest.main()
