"""Offline integration tests: real SQLite + Rooms workers, synthetic model calls only."""
import json
import tempfile
import threading
import time
import unittest
import uuid
from unittest.mock import patch

import brainstorm


def key():
    return str(uuid.uuid4())


class TestRooms(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = tmp.name
        binary = patch.object(brainstorm, "binary", return_value="mock-only")
        binary.start()
        self.addCleanup(binary.stop)
        self.calls = []
        self.effect = None
        self.rooms = brainstorm.Rooms(self.root, ask=self.ask)
        self.addCleanup(self.close)
        self.rid = self.rooms.state()["room"]

    def close(self):
        with self.rooms.guard:
            active = list(self.rooms.events)
            for rid in active:
                self.rooms.events[rid].interrupt()
        for rid in active:
            self.wait(rid)
        self.rooms.db.close()

    def restart(self):
        self.close()
        self.rooms = brainstorm.Rooms(self.root, ask=self.ask)

    def ask(self, agent, folder, prompt, sid, src, stop, *, model=None, report=None, session_name=None):
        header, raw = prompt.split("\n", 1)
        payload = json.loads(raw)
        call = dict(agent=agent, folder=folder, header=header, sid=sid, src=src, session_name=session_name,
                    delta=payload["新增公开发言"], notes=payload["用户记录的决定"])
        self.calls.append(call)
        if self.effect:
            return self.effect(call, stop)
        return sid or key(), f"{agent}-{len(self.calls)}"

    def wait(self, rid=None):
        end = time.monotonic() + 4
        while time.monotonic() < end:
            state = self.rooms.state(rid or self.rid)
            if not state["busy"]:
                return state
            time.sleep(0.005)
        self.fail("模拟群聊没有按时结束")

    def bind(self, agent, src):
        self.rooms.change(dict(action="bind", room=self.rid, agent=agent, source=src))

    def send(self, who, body, rid=None, token=None, wait=True):
        rid = rid or self.rid
        result = self.rooms.change(dict(action="send", language="zh", room=rid, who=who, body=body,
                                        key=token or key()))
        return self.wait(rid) if wait else result

    def bodies(self, i):
        return [m["body"] for m in self.calls[i]["delta"]]

    def test_legacy_display_numbers_preserve_gaps_and_are_not_recycled(self):
        # Simulate an old installation where a higher number has been shown.
        rid = self.rooms.create("第二个议题")
        with self.rooms.db as db:
            db.execute("DROP TRIGGER number_new_room")
            db.execute("DROP TABLE room_numbers")
            db.execute("UPDATE rooms SET rowid=18 WHERE id=?", (rid,))
        def numbers():
            return {r["id"]:r["number"] for r in self.rooms.state()["rooms"]}
        self.restart()
        self.assertEqual(numbers(),{self.rid:1,rid:18})
        self.rooms.db.execute("VACUUM")
        self.restart()
        self.assertEqual(numbers(),{self.rid:1,rid:18})
        with self.rooms.db as db:
            db.execute("DELETE FROM rooms WHERE id=?",(rid,))
        next_id = self.rooms.create("另一个议题")
        self.assertEqual(numbers(),{self.rid:1,next_id:19})
        self.assertFalse(self.calls)

    def test_same_title_separate_sessions_unchanged_on_resume(self):
        first, second = (self.rooms.create("unpublished title") for _ in range(2))
        a=self.send("all","A",rid=first)
        b=self.send("all","B",rid=second)
        self.assertEqual([c["session_name"] for c in self.calls],
                         ["Brainstorm-002"]*3 + ["Brainstorm-003"]*3)
        self.restart()
        self.assertEqual(len(self.calls),6)
        self.send("all","A again",rid=first)
        self.assertEqual(len(self.calls),9)
        self.assertEqual(len({s["sid"] for state in (a,b) for s in state["seats"].values()}),6)
        for call in self.calls[6:]:
            self.assertEqual(call["sid"],a["seats"][call["agent"]]["sid"])
            self.assertIsNone(call["session_name"])
            self.assertNotIn("Brainstorm-00",call["header"])

    def test_private_forks_sequential_visibility_and_restart(self):
        agents = ["codex", "claude", "gemini"]
        sources = [key() for _ in agents]
        for agent, source in zip(agents, sources):
            self.bind(agent, source)
        state = self.send("all", "第一轮")
        self.assertEqual([m["speaker"] for m in state["msgs"]], ["human", *agents])
        self.assertEqual([c["src"] for c in self.calls], sources)
        self.assertEqual([c["sid"] for c in self.calls], [None] * 3)
        self.assertEqual(self.bodies(0), ["第一轮"])
        self.assertEqual(self.bodies(1), ["第一轮", "codex-1"])
        self.assertEqual(self.bodies(2), ["第一轮", "codex-1", "claude-2"])
        ids = [state["seats"][a]["sid"] for a in agents]
        self.assertEqual(len(set(ids + sources)), 6)
        self.assertTrue(all(ids))
        self.restart()
        self.assertEqual(len(self.calls), 3)
        self.send("all", "继续")
        self.assertEqual([c["sid"] for c in self.calls[3:]], ids)
        self.assertEqual([c["src"] for c in self.calls[3:]], [None] * 3)
        self.assertEqual(self.bodies(3), ["claude-2", "gemini-3", "继续"])
        self.assertEqual(self.bodies(4), ["gemini-3", "继续", "codex-4"])
        self.assertEqual(self.bodies(5), ["继续", "codex-4", "claude-5"])
        with self.assertRaises(ValueError):
            self.bind("codex", key())

    def test_rooms_notes_dedup_and_targeted_turn(self):
        token = key()
        self.send("note", "只读演示", token=token)
        self.assertFalse(self.calls)
        first = key()
        self.send("codex", "原议题", token=first)
        self.assertEqual(self.bodies(0), ["只读演示", "原议题"])
        other = self.rooms.change(dict(action="new", title="另一个议题"))["room"]
        self.send("codex", "隔离测试", rid=other)
        self.assertIsNone(self.calls[1]["sid"])
        self.assertNotEqual(self.calls[0]["folder"], self.calls[1]["folder"])
        self.assertEqual(self.bodies(1), ["隔离测试"])
        self.assertEqual(self.calls[1]["notes"], [])
        self.restart()
        self.send("note", "只读演示", token=token)
        state = self.send("codex", "原议题", token=first)
        self.assertEqual(len(self.calls), 2)
        self.assertEqual(len(state["msgs"]), 3)
        self.send("codex", "追问")
        self.assertEqual(self.calls[2]["notes"], ["只读演示"])
        self.assertEqual(self.bodies(2), ["追问"])
        self.assertEqual(self.calls[2]["sid"], state["seats"]["codex"]["sid"])
        self.assertEqual(len(self.rooms.state(other)["msgs"]), 2)

    def test_duplicate_branch_id_in_another_room_rolls_back(self):
        original = self.send("codex", "原议题")
        sid = original["seats"]["codex"]["sid"]
        new = self.rooms.create("新议题")
        self.effect = lambda call, stop: (sid, "混入原来会话的信息")
        state = self.send("codex", "第二个议题的问题", rid=new)
        self.assertTrue(state["seats"]["codex"]["err"])
        self.assertIsNone(state["seats"]["codex"]["sid"])
        self.assertEqual([m["speaker"] for m in state["msgs"]], ["human"])
        self.assertEqual(self.rooms.state(self.rid)["msgs"], original["msgs"])

    def test_cross_review_is_limited_to_two_rounds(self):
        state = self.send("cross", "比较方案")
        self.assertEqual([m["phase"] for m in state["msgs"]],
                         ["cross"] + ["reply"] * 3 + ["review"] * 3)
        self.assertEqual([c["agent"] for c in self.calls], ["codex", "claude", "gemini"] * 2)
        for i in range(3, 6):
            self.assertEqual(self.calls[i]["sid"], state["seats"][self.calls[i]["agent"]]["sid"])
            self.assertIn("反例", self.calls[i]["header"])
        self.assertEqual(self.bodies(3), ["claude-2", "gemini-3"])
        self.assertIn("codex-4", self.bodies(4))
        self.assertIn("claude-5", self.bodies(5))

    def test_failure_is_not_a_reply_or_a_vote(self):
        def only_codex(call, stop):
            if call["agent"] == "codex":
                return key(), "我的意见"
            raise ValueError("private diagnostic")

        self.effect = only_codex
        state = self.send("cross", "失败时保留分歧")
        self.assertEqual([m["speaker"] for m in state["msgs"]], ["human", "codex"])
        self.assertEqual(len(self.calls), 3)
        for agent in ("claude", "gemini"):
            seat = state["seats"][agent]
            self.assertIsNone(seat["sid"])
            self.assertEqual(seat["through"], 0)
            self.assertTrue(seat["err"])
        self.assertNotIn("private diagnostic", str(state))
        self.restart()
        self.effect = None
        state = self.send("claude", "现在请回答")
        self.assertEqual(len(self.calls), 4)
        self.assertEqual(self.bodies(-1), ["失败时保留分歧", "我的意见", "现在请回答"])
        self.assertFalse(state["seats"]["claude"]["err"])

    def test_false_fork_changed_session_and_empty_answer(self):
        self.bind("codex", key())
        self.effect = lambda call, stop: (call["src"], "复用了原会话")
        state = self.send("codex", "问题一")
        self.assertIsNone(state["seats"]["codex"]["sid"])
        self.effect = None
        state = self.send("codex", "问题二")
        seat = state["seats"]["codex"]
        self.assertTrue(seat["sid"])
        for result in ((key(), "错误身份"), (seat["sid"], " ")):
            self.effect = lambda call, stop: result
            state = self.send("codex", "追问")
            current = state["seats"]["codex"]
            self.assertTrue(current["err"])
            self.assertEqual(current["through"], seat["through"])
            self.assertEqual(current["sid"], seat["sid"])
            self.assertEqual([m["body"] for m in state["msgs"] if m["speaker"] != "human"],
                             ["codex-2"])

    def test_stop_and_late_answer(self):
        started = threading.Event()

        def late_answer(call, stop):
            started.set()
            if not stop.wait(3):
                raise RuntimeError("未收到取消事件")
            return key(), "不应发布的迟到回复"

        self.effect = late_answer
        token = key()
        self.send("cross", "中途停止", token=token, wait=False)
        self.assertTrue(started.wait(2))
        with self.assertRaises(ValueError):
            self.send("all", "不并发", wait=False)
        self.rooms.change(dict(action="stop", room=self.rid,turn=self.rooms.state(self.rid)["floor"]["turn"]))
        state = self.wait()
        self.assertEqual(len(self.calls), 1)
        self.assertEqual([m["speaker"] for m in state["msgs"]], ["human"])
        self.assertEqual(state["floor"]["results"]["codex"],"stopped")
        self.restart()
        self.send("cross", "中途停止", token=token)
        self.assertEqual(len(self.calls), 1)


if __name__ == "__main__":
    unittest.main()
