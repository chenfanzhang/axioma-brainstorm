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

    def stream(self, peer="claude-code"):
        from queue import Queue
        inbox = Queue()
        io = bridge._Stdio(inbox.put)
        self.enterContext(patch.object(bridge, "_post", side_effect=lambda port, body: self.b.handle(body)))
        self.addCleanup(self.close_stream, io)
        io.dispatch(dict(id=0, method="initialize", params={"clientInfo": {"name": peer}}))
        self.assertIn("result", inbox.get(timeout=1))
        io.client.port, io.client.token = 8123, self.pair()
        return io, inbox

    def close_stream(self, io):
        io.close()
        self.b.revoke("room", "codex")
        worker = io.worker
        if worker:
            worker.join(1)
            self.assertFalse(worker.is_alive())

    def listen(self, io, ident=1, progress=None, *, resume=False):
        params = {"name": "brainstorm_wait", "arguments": {"resume": True} if resume else {}}
        if progress is not None:
            params["_meta"] = {"progressToken": progress}
        io.dispatch({"id": ident, "method": "tools/call", "params": params})

    def result(self, inbox, ident):
        deadline = time.monotonic() + 2
        while time.monotonic() < deadline:
            item = inbox.get(timeout=1)
            if "id" in item:
                self.assertEqual(item["id"], ident)
                self.assertFalse(item["result"]["isError"])
                return item["result"]["content"][0]["text"]
            self.assertEqual(item["method"], "notifications/progress")
        self.fail("The original window did not finish listening")

    def test_long_claude_calls_end_at_each_meeting_and_reuse_same_pairing(self):
        self.b._POLL = .004
        self.b._PRE_MEETING = .012
        io, inbox = self.stream()
        original_token = io.client.token
        for ident in [1, 3]:
            self.b.start_meeting("room")
            self.listen(io, ident=ident, progress=0)
            # Even 27 intervals without speaking must not drop an active seat.
            for n in range(1, 28):
                notification = inbox.get(timeout=1)
                self.assertEqual(notification["method"], "notifications/progress")
                self.assertEqual(notification["params"], {"progressToken": 0, "progress": n})
            task = self.start()
            turn = json.loads(self.result(inbox, ident))
            self.assertEqual(turn["prompt"], "议题")
            self.assertFalse(io.client.call("brainstorm_say", dict(turn_id=turn["turn_id"], text="OK"))["isError"])
            self.assertEqual(task.result(1), "OK")
            self.listen(io, ident=ident+1, progress="alive")
            self.b.finish_meeting("room")
            self.assertEqual(self.result(inbox, ident+1), bridge._FINISHED)
            self.assertIsNone(io.pending)
            self.assertEqual(io.client.token, original_token)
            self.assertEqual(self.b.status("room", "codex"), "joined")

    def test_claude_idle_deadline_does_not_depend_on_progress_support(self):
        self.b._POLL = .006
        self.b._PRE_MEETING = .025
        io, inbox = self.stream()
        for ident, progress in [(1, None), (2, "alive")]:
            self.listen(io, ident, progress)
            self.assertEqual(self.result(inbox, ident), bridge._IDLE)
            self.assertIsNone(io.pending)
            self.assertEqual(self.b.status("room", "codex"), "joined")
        self.b.start_meeting("room")
        self.listen(io, ident=3)
        running = self.start()
        turn = json.loads(self.result(inbox, 3))
        self.assertTrue(self.ask(io.client.token, "say", turn_id=turn["turn_id"], text="resumed")["ok"])
        self.assertEqual(running.result(1), "resumed")

    def test_expired_pre_meeting_deadline_cleared_by_start_during_wait(self):
        # Keep real transport polls but advance the bridge clock only after
        # start_meeting. A slow CI worker must not race a 60 ms idle deadline.
        self.b._POLL = .01
        offset = 0
        clock = Mock(monotonic=lambda: time.monotonic() + offset)
        self.enterContext(patch.object(bridge, "time", clock))
        io, inbox = self.stream()
        self.listen(io, progress="test")
        self.assertEqual(inbox.get(timeout=2).get("method"), "notifications/progress")
        with self.b._cv:
            seat = self.b._seats["room", "codex"]
            deadline = seat.idle_until
            self.assertGreater(deadline, clock.monotonic())
            self.assertIsNone(self.b.start_meeting("room", required=["codex"]))
            offset = self.b._PRE_MEETING + 1
            self.assertGreater(clock.monotonic(), deadline)
            self.assertEqual(seat.idle_until, 0)
        for _ in range(5):
            self.assertEqual(inbox.get(timeout=2).get("method"), "notifications/progress")
        self.b.finish_meeting("room")
        self.assertEqual(self.result(inbox, 1), bridge._FINISHED)

    def test_finish_followed_by_instant_restart_still_releases_old_wait(self):
        self.b._POLL = 2
        token = self.pair()
        self.b.start_meeting("room")
        pending = self.pool.submit(self.ask, token)
        for _ in range(100):
            if self.b.status("room", "codex") == "waiting":
                break
            time.sleep(.003)
        self.assertEqual(self.b.status("room", "codex"), "waiting")
        with self.b._cv:
            self.b.finish_meeting("room")
            self.b.start_meeting("room")
        self.assertEqual(pending.result(1), {"ok": True, "finished": True})
        self.assertEqual(self.ask(token, immediate=True), {"ok": True, "meeting": True})

    def test_cancelled_wait_cannot_take_a_turn_and_ping_stays_live(self):
        io, inbox = self.stream("Claude Code")
        self.listen(io)
        for _ in range(100):
            if self.b.status("room", "codex") == "waiting":
                break
            time.sleep(.003)
        self.assertEqual(self.b.status("room", "codex"), "waiting")
        io.dispatch({"method": "ping", "id": 7})
        self.assertEqual(inbox.get(timeout=1)["id"], 7)
        self.listen(io, ident=8)
        self.assertIn("error", inbox.get(timeout=1))
        io.dispatch({"method":"notifications/cancelled", "params":{"requestId":1}})
        running = self.start()
        self.listen(io, ident=9)
        result = inbox.get(timeout=1)
        self.assertEqual(result["id"], 9)
        turn = json.loads(result["result"]["content"][0]["text"])
        self.assertTrue(self.ask(io.client.token, "say", turn_id=turn["turn_id"], text="new")["ok"])
        self.assertEqual(running.result(1), "new")

    def test_revocation_ends_listener_without_progress(self):
        self.b._POLL = .005
        io, inbox = self.stream()
        self.listen(io)
        time.sleep(.05)
        self.assertTrue(inbox.empty())
        self.b.revoke("room", "codex")
        self.assertTrue(inbox.get(timeout=1)["result"]["isError"])

    def test_short_client_renews_within_one_budget_then_stops(self):
        # Avoid depending on how fast CI can schedule a 5 ms poll.
        self.b._POLL = 0
        clock = self.enterContext(patch.object(bridge, "time"))
        clock.monotonic.return_value = 100
        io, inbox = self.stream("another-client")
        for ident, elapsed in enumerate((0, 22, 44, 66, 88, 110, 119), 1):
            clock.monotonic.return_value = 100 + elapsed
            self.listen(io, ident=ident)
            self.assertEqual(self.result(inbox, ident), bridge._RENEW)
        clock.monotonic.return_value = 100 + 120
        self.listen(io, ident=8)
        self.assertEqual(self.result(inbox, 8), bridge._IDLE)
        self.assertEqual(self.b.status("room", "codex"), "joined")
        self.b.start_meeting("room")
        self.listen(io, ident=20)
        self.assertEqual(self.result(inbox, 20), bridge._RENEW)
        self.b.finish_meeting("room")
        self.listen(io, ident=21)
        self.assertEqual(self.result(inbox, 21), bridge._FINISHED)

    def test_direct_client_terminal_results_have_no_automatic_renewal(self):
        io, _ = self.stream("short")
        self.b._PRE_MEETING = .005

        def wait():
            return io.client.call("brainstorm_wait", {})["content"][0]["text"]

        self.assertTrue(wait().startswith("IDLE"))
        self.b.start_meeting("room")
        self.assertTrue(wait().startswith("WAIT_AGAIN"))
        self.b.finish_meeting("room")
        self.assertTrue(wait().startswith("FINISHED"))
        for msg in (bridge._IDLE,bridge._FINISHED):
            self.assertNotIn("brainstorm_wait", msg)
            self.assertNotIn(io.client.token, msg)
        self.assertTrue(bridge._wait_content({"ok":True})["isError"])
        self.assertTrue(io.client.call("brainstorm_wait", {"restart_idle":True})["isError"])

    def test_explicit_resume_skips_a_stale_end_notice_only_once(self):
        self.b._POLL = .005
        io, inbox = self.stream("short")
        self.b.start_meeting("room")
        self.b.finish_meeting("room")  # no wait was in flight
        self.assertEqual(self.b.status("room", "codex"), "joined")
        self.listen(io, ident=1, resume=True)
        self.assertEqual(self.result(inbox, 1), bridge._RENEW)
        self.b.start_meeting("room")
        self.b.finish_meeting("room")
        self.assertEqual(self.b.status("room", "codex"), "joined")
        self.listen(io, ident=2)
        self.assertEqual(self.result(inbox, 2), bridge._FINISHED)

    def test_late_automatic_wait_cannot_take_a_new_meetings_opening(self):
        io, _ = self.stream()

        def wait(args):
            return io.client.call("brainstorm_wait", args)["content"][0]["text"]

        self.b.start_meeting("room")
        self.b.finish_meeting("room")
        self.b.start_meeting("room")
        task = self.start()
        self.assertEqual(wait({}), bridge._FINISHED)
        turn = json.loads(wait({"resume":True}))
        self.assertTrue(self.ask(io.client.token, "say", turn_id=turn["turn_id"], text="ok")["ok"])
        self.assertEqual(task.result(1),"ok")

    def test_wait_schema_only_accepts_an_optional_boolean(self):
        io, inbox = self.stream()
        names = io.client.process({"id":1, "method":"tools/list"})["result"]["tools"]
        schema = next(t["inputSchema"] for t in names if t["name"] == "brainstorm_wait")
        self.assertEqual(schema["required"], [])
        self.assertEqual(schema["properties"]["resume"]["type"], "boolean")
        for bad in (None,1,0,True,"true",{"resume":"true"},{"resume":1},
                    {"resume":True,"token":"spoof"},{"immediate":True}):
            io.dispatch(dict(method="tools/call",id=3,params={"name":"brainstorm_wait","arguments":bad}))
            self.assertTrue(inbox.get(timeout=1)["result"]["isError"])
            self.assertIsNone(io.pending)
        self.assertEqual(self.b.status("room","codex"),"joined")

    def test_retry_after_cancel_refreshes_pre_meeting_budget_once(self):
        self.b._POLL = .01
        io, inbox = self.stream()
        self.listen(io,progress=1)
        self.assertEqual(inbox.get(timeout=1)["method"], "notifications/progress")
        with self.b._cv:
            old_end=self.b._seats["room","codex"].idle_until
        io.dispatch({"method":"notifications/cancelled", "params":{"requestId":1}})
        self.listen(io, ident=2, progress=2, resume=True)
        for _ in range(100):
            if inbox.get(timeout=1)["params"]["progressToken"] == 2:
                break
        else:
            self.fail("The cancelled wait did not release the listener")
        with self.b._cv:
            new_end=self.b._seats["room","codex"].idle_until
        self.assertGreater(new_end,old_end)
        self.assertEqual(inbox.get(timeout=1)["method"], "notifications/progress")
        with self.b._cv:
            self.assertEqual(self.b._seats["room","codex"].idle_until,new_end)
        self.b.start_meeting("room")
        self.b.finish_meeting("room")
        self.assertEqual(self.result(inbox, 2),bridge._FINISHED)


if __name__ == "__main__":
    unittest.main()
