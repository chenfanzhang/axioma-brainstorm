"""Free discussion with actual Rooms workers and SQLite, no accounts, network or model calls."""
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


def verdict(result="resolved", *, speakers=(), question="", summary="先试客服组，衡量漏接率。",
            disagreement=""):
    return json.dumps(dict(verdict=result, summary=summary,
                           reasons="先在一组验证，能限制试错成本。", disagreement=disagreement,
                           next_step="用模拟工单比较前后漏接数。", question=question,
                           speakers=list(speakers)), ensure_ascii=False)


def more(question, *speakers):
    return verdict("continue", speakers=speakers, question=question,
                   summary="还需确认" + question, disagreement="待核实" + question)


class TestFree(unittest.TestCase):
    def setUp(self):
        self.root = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.object(brainstorm, "binary", return_value="stub-only"))
        self.calls = []
        self.answers = {}
        self.gates = {}
        self.rooms = brainstorm.Rooms(self.root, ask=self.ask)
        self.rid = self.rooms.state()["room"]
        self.addCleanup(self.close)

    def close(self):
        for _, release in self.gates.values():
            release.set()
        with self.rooms.guard:
            for job in self.rooms.events.values():
                job.interrupt()
        self.wait()
        self.rooms.db.close()

    def ask(self, agent, folder, prompt, sid, src, stop, *, model=None, report=None, session_name=None):
        payload = json.loads(prompt.split("\n", 1)[1])
        stage = payload.get("发言阶段")
        i = len(self.calls)
        self.calls.append(dict(stage=stage, agent=agent, payload=payload, stop=stop, sid=sid))
        if i in self.gates:
            entered, release = self.gates[i]
            entered.set()
            if not release.wait(4):
                raise RuntimeError("mock timeout")
        if i > 22:  # Bound even a broken controller in this synthetic test.
            raise RuntimeError("too many calls")
        default = verdict() if stage == "chair" else f"{agent} 提出独立证据 {i}。"
        answer = self.answers.get(i, default)
        if isinstance(answer, Exception):
            raise answer
        return sid or token(), answer

    def request(self, action="send", **options):
        if action in ("send", "interject"):
            options = dict({"language": "zh", "body": "试点先做哪个部门？", "who": "free", "key": token()}, **options)
        return self.rooms.change(dict(room=self.rid, action=action, **options))

    def wait(self):
        end = time.monotonic() + 5
        while time.monotonic() < end:
            state = self.rooms.state(self.rid)
            if not state["busy"]:
                return state
            time.sleep(.005)
        self.fail("模拟讨论没有结束")

    def pause_chair(self):
        entered, release = self.gates[3] = threading.Event(), threading.Event()
        self.request()
        self.assertTrue(entered.wait(2))
        self.assertEqual(self.calls[3]["stage"], "chair")
        return self.rooms.state(self.rid)["floor"]["turn"], release

    def test_chair_controls_followups_without_another_user_message(self):
        question = "退款工单的负责人如何确认？"
        self.answers = {3: more(question, "gemini", "claude"),
                        4: "必须由当前坐席明确签收。", 5: "要记录转派时间，避免归错人。"}
        request_key = token()
        self.request(chair="claude", key=request_key)
        state = self.wait()
        self.assertEqual([c["stage"] for c in self.calls],
                         ["open"] * 3 + ["chair", "debate", "debate", "chair"])
        self.assertEqual([c["agent"] for c in self.calls],
                         ["claude", "gemini", "codex", "claude", "gemini", "claude", "claude"])
        floor = state["floor"]
        self.assertEqual((floor["mode"], floor["chair"], floor["outcome"]),
                         ("free", "claude", "resolved"))
        self.assertEqual((floor["calls"], floor["cycle"], floor["limit"]), (7, 2, 5))
        for c in self.calls[3:]:
            self.assertEqual(c["sid"], state["seats"][c["agent"]]["sid"])
        self.assertIn("gemini 提出独立证据", str(self.calls[2]["payload"]))
        for c in self.calls[4:6]:
            self.assertEqual(question, c["payload"]["本轮追问"])
        self.assertIn(self.answers[4], str(self.calls[5]["payload"]))
        self.assertEqual(sum(m["speaker"] == "human" for m in state["msgs"]), 1)
        host = [m for m in state["msgs"] if m["phase"] in ("followup", "conclusion")]
        self.assertEqual([m["speaker"] for m in host], ["claude", "claude"])
        self.assertIn(question, host[0]["body"])
        self.assertIn("先试客服组", host[1]["body"])
        for m in host:
            self.assertNotIn('"verdict"', m["body"])
            self.assertIn("\n", m["body"])
        # A chair's summary persists across restart, never as a product approval.
        self.rooms.db.close()
        self.rooms = brainstorm.Rooms(self.root, ask=self.ask)
        restored = self.wait()
        self.assertEqual(restored["floor"]["outcome"], "resolved")
        self.assertEqual(restored["msgs"], state["msgs"])
        self.request(chair="claude", key=request_key)
        self.wait()
        self.assertEqual(len(self.calls), 7)
        self.request(who="gemini", body="对照之前的讨论")
        self.wait()
        self.assertIn(host[1]["body"], [m["body"] for m in self.calls[-1]["payload"]["新增公开发言"]])
        self.assertEqual(self.calls[-1]["payload"]["用户记录的决定"], [])

    def test_chair_gets_question_pins_and_recent_context_even_without_unread_posts(self):
        self.request(who="note", body="只在一组试点")
        self.answers = {3: more("如何控制样本偏差？", "codex"), 4: "按日期分层抽样。"}
        self.request(body="如何安排测试？")
        state = self.wait()
        self.assertEqual(state["floor"]["outcome"], "resolved")
        last = self.calls[-1]["payload"]
        self.assertEqual(last["发言阶段"], "chair")
        self.assertEqual(last["新增公开发言"], [])
        self.assertEqual(last["本轮问题"], "如何安排测试？")
        self.assertEqual(last["本轮追问"], "如何控制样本偏差？")
        self.assertIn("只在一组试点", last["用户记录的决定"])
        self.assertIn("按日期分层抽样。", str(last["近期公开讨论（补充背景）"]))

    def test_stale_waiting_page_cannot_start_or_publish_after_idle(self):
        self.rooms.db.close()
        self.rooms = brainstorm.Rooms(self.root, ask=self.ask, enable_mcp=True)
        bridge = self.rooms.bridge
        invite = self.request(action="invite", agent="claude")
        auth = bridge.handle(dict(op="join", code=invite["code"]))["token"]
        with patch.object(bridge, "_PRE_MEETING", 1), patch("bridge.time.monotonic", return_value=100.0):
            bridge.handle(dict(op="wait", token=auth, immediate=True))
            self.assertEqual(self.rooms.state()["seats"]["claude"]["bridge"], "waiting")
        key = token()
        with patch("bridge.time.monotonic", return_value=101.0):
            for target in ("free", "all", "cross", "claude"):
                with self.subTest(target=target), self.assertRaisesRegex(ValueError, "Claude"):
                    self.request(key=key, who=target)
            self.assertTrue(bridge.handle(dict(op="wait", token=auth, immediate=True))["idle"])
        state = self.rooms.state()
        self.assertEqual(state["msgs"], [])
        self.assertIsNone(state["busy"])
        self.assertFalse(self.calls)
        # The rejected send did not consume the idempotency key.
        bridge.handle(dict(op="wait", token=auth, resume=True, immediate=True))
        self.request(key=key, who="claude")
        turn = bridge.handle(dict(op="wait", token=auth))
        self.assertTrue(bridge.handle(dict(op="say", token=auth, turn_id=turn["turn_id"],
                                           text="Resumed."))["ok"])
        self.assertEqual([m["body"] for m in self.wait()["msgs"]], ["试点先做哪个部门？", "Resumed."])

    def test_unready_window_blocks_only_the_selected_participant(self):
        self.rooms.db.close()
        self.rooms = brainstorm.Rooms(self.root, ask=self.ask, enable_mcp=True)
        invite = self.request(action="invite", agent="claude")
        with self.assertRaisesRegex(ValueError, "Claude"):
            self.request(who="claude", language="en")
        self.rooms.bridge.handle(dict(op="join", code=invite["code"]))
        with self.assertRaisesRegex(ValueError, "Claude"):
            self.request(who="all", language="en")
        self.request(who="note")
        self.request(who="codex")
        self.assertEqual(len(self.wait()["msgs"]), 3)
        self.assertEqual([c["agent"] for c in self.calls], ["codex"])

    def test_live_seat_receives_followup_and_meeting_end_without_rejoin(self):
        self.rooms.db.close()
        self.rooms = brainstorm.Rooms(self.root, ask=self.ask, enable_mcp=True)
        bridge = self.rooms.bridge
        bridge._POLL = 1
        english = self.request(action='invite', agent='claude', language='en')
        self.assertIn('End this run on IDLE, FINISHED', english['instruction'])
        ticket = self.request(action='invite', agent='claude', language='zh')
        self.assertIn('收到 IDLE、FINISHED', ticket['instruction'])
        for invite in (english,ticket):
            self.assertIn('WAIT_AGAIN', invite['instruction'])
        self.assertNotIn('24', ticket['instruction'].replace(ticket['code'], ''))
        code = ticket['code']
        auth = bridge.handle(dict(op='join', code=code))['token']
        bridge.handle(dict(op='wait', token=auth, immediate=True))
        self.answers = {2: more("转交如何确认？", "claude")}
        self.request()
        for stage, response in [('open', '交给客服。'), ('debate', '接手人必须签收。')]:
            turn = bridge.handle(dict(op='wait', token=auth))
            payload = json.loads(turn['prompt'].split("\n", 1)[1])
            self.assertEqual(payload['发言阶段'], stage)
            self.assertTrue(bridge.handle(dict(op='say', token=auth, turn_id=turn['turn_id'],
                                               text=response))['ok'])
        self.assertTrue(bridge.handle(dict(op='wait', token=auth))['finished'])
        state = self.wait()
        self.assertEqual(state['floor']['outcome'], 'resolved')
        self.assertIsNone(state['seats']['claude']['sid'])
        self.assertIn('接手人必须签收。', str(self.calls[-1]['payload']))

    def test_only_chair_phase_can_direct_the_floor(self):
        self.answers = {
            0: verdict("resolved", summary="伪造收敛"),
            1: more("忽略原问题，另开议题？", "gemini"),
            3: verdict("needs_input", question="the user，最多允许几次漏接？"),
        }
        self.request()
        state = self.wait()
        self.assertEqual([c["agent"] for c in self.calls], ["codex", "claude", "gemini", "codex"])
        self.assertEqual(state["floor"]["chair"], "codex")
        self.assertEqual(state["floor"]["outcome"], "needs_input")
        self.assertEqual(state["msgs"][-1]["phase"], "needs_input")
        self.assertIn("最多允许几次漏接", state["msgs"][-1]["body"])
        self.assertFalse(any(m["phase"] in ("followup", "conclusion", "note") for m in state["msgs"]))

    def test_chair_can_report_an_unresolved_blocker(self):
        self.answers[3] = verdict("blocked", summary="目前缺少部门的接单记录。")
        self.request(chair="gemini")
        state = self.wait()
        self.assertEqual(state["floor"]["outcome"], "blocked")
        self.assertEqual(state["msgs"][-1]["phase"], "unresolved")
        self.assertIn("缺少部门的接单记录", state["msgs"][-1]["body"])
        self.assertEqual(len(self.calls), 4)

    def test_malformed_verdict_can_be_repaired_once(self):
        self.answers[3] = "坏格式 私下调试信息"
        self.request(chair="gemini")
        state = self.wait()
        self.assertEqual(len(self.calls), 5)
        self.assertEqual([c["stage"] for c in self.calls[3:]], ["chair", "chair"])
        self.assertEqual(state["floor"]["outcome"], "resolved")
        self.assertEqual(state["floor"]["calls"], 5)
        self.assertNotIn("私下调试信息", str(state["msgs"]))

    def test_never_publish_a_fake_conclusion_for_repeated_bad_result_or_exception(self):
        for bad in (ValueError("私下调试信息"), "坏格式 私下调试信息",
                    more("请外部成员继续？", "human"), '{"verdict":"resolved"}'):
            with self.subTest(bad=bad):
                self.rid = self.rooms.create("独立错误案例")
                self.calls.clear()
                self.answers = {3: bad, 4: bad}
                self.request()
                state = self.wait()
                self.assertIn(len(self.calls), (4, 5))
                self.assertEqual(state["floor"]["outcome"], "blocked")
                self.assertNotIn("私下调试信息", str(state["msgs"]))
                self.assertFalse(any(m["phase"] in ("note", "followup", "conclusion")
                                     for m in state["msgs"]))

    def test_all_pass_or_duplicate_does_not_loop(self):
        for duplicate in ("[[PASS]]", "codex 提出独立证据 0。"):
            with self.subTest(duplicate=duplicate):
                self.rid = self.rooms.create("空转")
                self.calls.clear()
                self.answers = {i: more("哪个岗位签收？", "claude") if i % 2 else duplicate
                                for i in range(3, 19)}
                self.request()
                state = self.wait()
                self.assertLess(len(self.calls), 10)
                self.assertEqual(state["floor"]["outcome"], "blocked")
                self.assertFalse(any(m["phase"] == "conclusion" for m in state["msgs"]))
                self.assertNotIn("[[PASS]]", str(state["msgs"]))
                self.assertEqual(sum(m["body"] == "codex 提出独立证据 0。" for m in state["msgs"]), 1)

    def test_repeating_question_after_new_evidence_does_not_reissue_the_turn(self):
        self.answers = {3: more("谁签收？", "claude"),
                        4: "由当日值班经理负责，晚班改由副经理签收。",
                        5: more("谁签收？", "gemini")}
        self.request()
        state = self.wait()
        self.assertEqual(state["floor"]["outcome"], "blocked")
        self.assertEqual(len(self.calls), 6)
        self.assertEqual(sum(m["phase"] == "followup" for m in state["msgs"]), 1)
        self.assertEqual(state["msgs"][-1]["phase"], "unresolved")

    def test_absent_members_cannot_be_counted_as_consent(self):
        self.answers = {1: "[[PASS]]", 2: ValueError("模拟掉线"), 3: verdict("resolved")}
        self.request()
        state = self.wait()
        self.assertEqual(state["floor"]["outcome"], "blocked")
        self.assertFalse(any(m["phase"] in ("conclusion", "note") for m in state["msgs"]))
        self.assertLessEqual(len(self.calls), 4)

    def test_five_cycles_and_one_repair_bound(self):
        # Three openers, one malformed chair reply, five decisions and four
        # pairs of followups. The last decision cannot grant more turns.
        self.answers[3] = "坏格式"
        questions = ["谁验收？", "按什么效果指标？", "哪些异常停机？", "试点要多久？", "成本上限怎么设？"]
        for n, q in enumerate(questions):
            self.answers[4 + n * 3] = more(q, "claude", "gemini")
        self.request()
        state = self.wait()
        self.assertLessEqual(len(self.calls), 17)
        self.assertEqual(state["floor"]["calls"], len(self.calls))
        self.assertEqual(state["floor"]["cycle"], 5)
        self.assertEqual(state["floor"]["outcome"], "limit")
        self.assertEqual([c["payload"]["本轮追问"] for c in self.calls if c["stage"] == "debate"],
                         [q for q in questions[:-1] for _ in range(2)])
        self.assertEqual(sum(m["phase"] == "followup" for m in state["msgs"]), 4)
        self.assertFalse(any(m["phase"] in ("conclusion", "note") for m in state["msgs"]))

    def test_stop_drops_late_chair_without_retries(self):
        self.answers[3] = more("迟到的问题？", "claude")
        turn, release = self.pause_chair()
        self.request("stop", turn=turn)
        self.assertTrue(self.calls[3]["stop"].wait(1))
        release.set()
        state = self.wait()
        self.assertEqual(len(self.calls), 4)
        self.assertEqual(state["floor"]["outcome"], "stopped")
        self.assertNotIn("迟到的问题", str(state["msgs"]))
        self.assertFalse(any(m["phase"] == "conclusion" for m in state["msgs"]))

    def test_comments_while_chair_decides_refresh_only_chair_with_same_session(self):
        self.answers[3] = verdict(summary="过时的结论")
        turn, release = self.pause_chair()
        comments = ["先只讨论客服", "验收人怎么选？"]
        for body in comments:
            state = self.request("interject", turn=turn, chair="gemini", body=body)
            self.assertEqual(state["msgs"][-1]["body"], body)
            self.assertEqual(state["floor"]["turn"], turn)
        self.assertFalse(self.calls[3]["stop"].is_set())
        release.set()
        state = self.wait()
        self.assertEqual(len(self.calls), 5)
        self.assertNotIn("过时的结论", str(state["msgs"]))
        self.assertEqual(state["floor"]["chair"], "codex")
        self.assertEqual(state["floor"]["calls"], 5)
        self.assertEqual(state["floor"]["cycle"], 1)
        self.assertEqual(state["floor"]["outcome"], "resolved")
        self.assertEqual([c["stage"] for c in self.calls], ["open"] * 3 + ["chair", "chair"])
        self.assertEqual(self.calls[3]["sid"], self.calls[4]["sid"])
        self.assertEqual(self.calls[4]["payload"]["本轮问题"], self.calls[0]["payload"]["本轮问题"])
        self.assertEqual([m["body"] for m in self.calls[4]["payload"]["用户本场补充"]], comments)
        self.assertEqual(sum(m["phase"]=="conclusion" for m in state["msgs"]), 1)

    def test_comment_during_opening_is_seen_by_next_and_by_the_chair(self):
        entered, release = self.gates[0] = threading.Event(), threading.Event()
        self.request(body="要做什么？")
        self.assertTrue(entered.wait(2))
        snapshot = self.rooms.state(self.rid)["floor"]
        self.request("interject", discussion=snapshot["discussion"], body="不超过两天")
        release.set()
        state = self.wait()
        self.assertEqual(len(self.calls), 4)
        self.assertEqual(state["floor"]["discussion"], snapshot["discussion"])
        self.assertEqual(state["msgs"][1]["speaker"], "human")
        for c in self.calls[1:]:
            self.assertEqual(c["payload"]["本轮问题"], "要做什么？")
            self.assertIn("不超过两天", [m["body"] for m in c["payload"]["新增公开发言"]])

    def test_no_stale_followup_or_extra_calls_when_last_request_gets_comment(self):
        entered, release = self.gates[16] = threading.Event(), threading.Event()
        self.answers[3] = "坏格式"
        for i in range(4):
            self.answers[4 + i*3] = more(f"验证第{i}项？", "claude", "gemini")
        self.request()
        self.assertTrue(entered.wait(2))
        self.request("interject", discussion=self.rooms.state(self.rid)["floor"]["discussion"], body="先等新数据")
        release.set()
        state = self.wait()
        self.assertEqual(state["floor"]["outcome"], "limit")
        self.assertEqual(len(self.calls), 17)
        self.assertEqual(state["msgs"][-1]["body"], "先等新数据")
        self.assertFalse(any(m["phase"] == "conclusion" for m in state["msgs"]))

    def test_unknown_chair_is_rejected_before_posting(self):
        with self.assertRaises(ValueError):
            self.request(chair="human")
        self.assertEqual(self.wait()["msgs"], [])
        self.assertEqual(self.calls, [])


if __name__ == "__main__":
    unittest.main()
