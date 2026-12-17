"""Brainstorm floor controls on real temporary SQLite, with in-process fake speakers only."""
import json
import tempfile
import threading
import time
import unittest
import uuid
from unittest.mock import patch

import brainstorm


def token():
    return str(uuid.uuid4())


class TestFloor(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = tmp.name
        mock = patch.object(brainstorm, "binary", return_value="stub-only")
        mock.start()
        self.addCleanup(mock.stop)
        self.lock = threading.Lock()
        self.calls = []
        self.active = self.peak = 0
        self.answers = {}
        self.gates = {}
        self.failures = []
        self.rooms = brainstorm.Rooms(self.path, ask=self.ask)
        self.room = self.rooms.state()["room"]
        self.addCleanup(self.cleanup)

    def cleanup(self):
        for entered, cancelled, release in self.gates.values():
            release.set()
        self.wait_idle()
        self.rooms.db.close()

    def ask(self, agent, folder, prompt, sid, source, cancel, *, model=None, report=None, session_name=None):
        delta = json.loads(prompt.split("\n", 1)[1])["新增公开发言"]
        with self.lock:
            n = len(self.calls)
            chosen = sid or token()
            self.calls.append(dict(agent=agent, sid=sid, new=chosen, source=source,
                                   delta=[m["body"] for m in delta]))
            self.active += 1
            self.peak = max(self.peak, self.active)
        try:
            if n in self.gates:
                entered, cancelled, release = self.gates[n]
                entered.set()
                deadline = time.monotonic() + 5
                while not release.wait(0.005):
                    if cancel.is_set():
                        cancelled.set()
                    if time.monotonic() > deadline:
                        self.failures.append(n)
                        raise RuntimeError("stub timed out")
            # A real backend can reply even when the caller has already cancelled.
            return chosen, self.answers.get(n, f"{agent} 的第 {n} 份意见")
        finally:
            with self.lock:
                self.active -= 1

    def gate(self, n):
        self.gates[n] = (threading.Event(), threading.Event(), threading.Event())

    def pause(self, n):
        self.assertTrue(self.gates[n][0].wait(2), f"speaker {n} never started")
        state = self.rooms.state(self.room)
        self.assertTrue(state["busy"])
        turn = state["floor"]["turn"]
        self.assertTrue(turn)
        return turn

    def wait_idle(self):
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            state = self.rooms.state(self.room)
            with self.lock:
                if not state["busy"] and self.active == 0:
                    return state
            time.sleep(0.005)
        self.fail("room never became idle")

    def request(self, action="send", **values):
        if action in ("send", "interject"):
            defaults = dict(body="请说说你的观点", who="all", first="gemini", key=token())
            values = {**defaults, **values}
        return self.rooms.change(dict(action=action, room=self.room, **values))

    def cancel_call(self, n, action, turn, **options):
        self.request(action, turn=turn, **options)
        self.assertTrue(self.gates[n][1].wait(2), "cancel never reached speaker")
        self.assertEqual(len(self.calls), n + 1, "next speaker started before old call unwound")
        self.gates[n][2].set()

    def assert_sequence(self, *expected):
        self.assertEqual([c["agent"] for c in self.calls], list(expected))
        self.assertEqual(self.peak, 1)
        self.assertEqual(self.failures, [])

    def test_rotation_pass_duplicate_and_resume(self):
        answer = "先试一个经理，验收是否能独立完成交接，再决定扩大范围。"
        self.answers = {0: answer, 1: answer, 2: "[[PASS]]"}
        self.request(body="范围怎么定？")
        state = self.wait_idle()
        self.assert_sequence("gemini", "codex", "claude")
        self.assertEqual([m["body"] for m in state["msgs"]], ["范围怎么定？", answer])
        results = state["floor"]["results"]
        self.assertEqual(results["gemini"], "answered")
        self.assertEqual(results["codex"], "passed")
        self.assertEqual(results["claude"], "passed")
        # Both forms of passing are completed native turns; preserve all three IDs.
        for call in self.calls:
            seat = state["seats"][call["agent"]]
            self.assertEqual(seat["sid"], call["new"])
            self.assertFalse(seat["err"])
        self.rooms.db.close()
        self.rooms = brainstorm.Rooms(self.path, ask=self.ask)
        self.request(body="验收用时多久？", first="claude")
        followup = self.wait_idle()
        self.assert_sequence("gemini", "codex", "claude", "claude", "gemini", "codex")
        for call in self.calls[3:]:
            self.assertEqual(call["sid"], state["seats"][call["agent"]]["sid"])
            self.assertNotIn("[[PASS]]", call["delta"])
            self.assertNotIn(answer, call["delta"])
            self.assertIn("验收用时多久？", call["delta"])
        self.assertEqual([m["speaker"] for m in followup["msgs"][-4:]],
                         ["human", "claude", "gemini", "codex"])

    def test_skip_advances_only_one_and_drops_late_answer(self):
        self.gate(1)
        self.gate(2)
        self.answers[1] = "被跳过的旧回答"
        self.request(body="先判断风险")
        turn = self.pause(1)
        self.cancel_call(1, "skip", turn)
        self.assertNotEqual(self.pause(2), turn)
        for stale in ("skip", "stop", "interject"):
            with self.subTest(action=stale), self.assertRaises(ValueError):
                self.request(stale, turn=turn)
        self.gates[2][2].set()
        state = self.wait_idle()
        self.assert_sequence("gemini", "codex", "claude")
        self.assertEqual(state["floor"]["results"]["codex"], "skipped")
        self.assertEqual([m["speaker"] for m in state["msgs"]], ["human", "gemini", "claude"])
        self.assertIsNone(state["seats"]["codex"]["sid"])
        self.assertNotIn(self.answers[1], self.calls[2]["delta"])
        self.request(body="请补充", who="codex", first="codex")
        final = self.wait_idle()
        self.assert_sequence("gemini", "codex", "claude", "codex")
        self.assertEqual(self.calls[3]["delta"], [m["body"] for m in state["msgs"]] + ["请补充"])
        self.assertNotIn(self.answers[1], [m["body"] for m in final["msgs"]])

    def test_passed_speaker_is_not_asked_to_review(self):
        self.answers[1] = "[[PASS]]"
        self.request(who="cross", body="是否可以全员试用？")
        final = self.wait_idle()
        self.assert_sequence("gemini", "codex", "claude", "gemini", "claude")
        self.assertEqual(final["floor"]["results"]["codex"], "passed")
        self.assertEqual([m["phase"] for m in final["msgs"]],
                         ["cross", "reply", "reply", "review", "review"])
        self.assertEqual(self.calls[3]["sid"], self.calls[0]["new"])
        self.assertEqual(self.calls[4]["sid"], self.calls[2]["new"])
        self.assertNotIn("[[PASS]]", [m["body"] for m in final["msgs"]])

    def test_interject_during_speech_keeps_answer_order_and_unread_cursor(self):
        self.gate(1)
        self.gate(2)
        self.answers[1] = "按原问题完成的答复"
        self.request(body="整个公司一起试？")
        old = self.pause(1)
        original = self.rooms.state(self.room)["floor"]
        discussion = original["discussion"]
        key = token()
        sentence = "@Claude 先只试客服"
        for _ in range(2):
            result = self.request("interject", discussion=discussion, first="claude", body=sentence, key=key)
            self.assertEqual(result["floor"], original)
            self.assertEqual(result["msgs"][-1]["body"], sentence)
            self.assertEqual(result["msgs"][-1]["phase"], "interject")
            self.assertEqual(len(result["msgs"]), 3)
        self.assertFalse(self.gates[1][1].is_set())
        self.gates[1][2].set()
        current = self.pause(2)
        self.assertNotEqual(current, old)
        self.assertEqual(self.calls[2]["delta"][-2:], [sentence, self.answers[1]])
        for action in ("stop", "skip", "interject"):
            for args in ({"turn": old}, {}):
                with self.subTest(action=action, args=args), self.assertRaises(ValueError):
                    self.request(action, **args)
        self.request("interject", discussion=discussion, body="再补充一句")
        self.assertEqual(self.rooms.state(self.room)["floor"]["turn"], current)
        self.gates[2][2].set()
        state = self.wait_idle()
        self.assert_sequence("gemini", "codex", "claude")
        self.assertEqual([m["speaker"] for m in state["msgs"]],
                         ["human", "gemini", "human", "codex", "human", "claude"])
        self.assertEqual(state["floor"]["discussion"], discussion)
        self.request(body="后续跟进", who="codex")
        self.wait_idle()
        self.assertEqual(self.calls[3]["sid"], self.calls[1]["new"])
        self.assertIn(sentence, self.calls[3]["delta"])
        self.assertIn("再补充一句", self.calls[3]["delta"])

    def test_send_just_after_last_reply_never_starts_another_discussion(self):
        self.request(body="单独问一位", who="codex")
        state = self.wait_idle()
        discussion = state["floor"]["discussion"]
        comment = self.request("interject", discussion=discussion, body="刚打好字")
        self.assertFalse(comment["busy"])
        self.assertEqual(comment["msgs"][-1]["body"], "刚打好字")
        self.assert_sequence("codex")
        self.gate(1)
        self.request(body="接着说", who="codex")
        self.pause(1)
        self.assertIn("刚打好字", self.calls[1]["delta"])
        with self.assertRaises(ValueError):
            self.request("interject", discussion=discussion, body="过期草稿")
        self.gates[1][2].set()
        self.assertNotIn("过期草稿", str(self.wait_idle()["msgs"]))

    def test_cross_review_sees_new_comments_and_does_not_suppress_same_text(self):
        self.gate(0)
        self.answers[0] = "一样的补充"
        self.request(body="安排", who="cross")
        turn = self.pause(0)
        self.request("interject", turn=turn, body=self.answers[0])
        self.gates[0][2].set()
        state = self.wait_idle()
        self.assert_sequence("gemini", "codex", "claude", "gemini", "codex", "claude")
        self.assertEqual(self.calls[3]["delta"].count(self.answers[0]), 2)
        self.assertEqual([m["speaker"] for m in state["msgs"][:3]], ["human", "human", "gemini"])

    def test_stop_tracks_the_discussion_across_speaker_changes_but_skip_does_not(self):
        self.gate(1)
        start = self.request(body="本轮问题")["floor"]
        self.pause(1)
        with self.assertRaises(ValueError):
            self.request("skip", turn=start["turn"], discussion=start["discussion"])
        with self.assertRaises(ValueError):
            self.request("stop", turn=start["turn"], discussion=start["discussion"]+1)
        self.cancel_call(1, "stop", start["turn"], discussion=start["discussion"])
        state = self.wait_idle()
        self.assert_sequence("gemini", "codex")
        self.assertEqual(state["floor"]["results"]["codex"], "stopped")

    def test_stop_preserves_last_committed_cursor_and_next_round(self):
        self.request(body="确定背景", who="gemini")
        before = self.wait_idle()["seats"]["gemini"]
        self.gate(1)
        self.answers[1] = "已经停止的回答"
        self.request(body="这个先停")
        old = self.pause(1)
        with self.assertRaises(ValueError):
            self.request(body="意外并发")
        self.cancel_call(1, "stop", old)
        state = self.wait_idle()
        self.assert_sequence("gemini", "gemini")
        for field in ("sid", "through"):
            self.assertEqual(state["seats"]["gemini"][field], before[field])
        self.request(body="继续讨论")
        final = self.wait_idle()
        self.assert_sequence("gemini", "gemini", "gemini", "codex", "claude")
        self.assertEqual(self.calls[2]["sid"], before["sid"])
        self.assertEqual(self.calls[2]["delta"], ["这个先停", "继续讨论"])
        self.assertNotIn(self.answers[1], [m["body"] for m in final["msgs"]])
        self.assertNotIn("意外并发", [m["body"] for m in final["msgs"]])


if __name__ == "__main__":
    unittest.main()
