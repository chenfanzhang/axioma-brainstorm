"""Offline protocol checks. All subprocesses are temporary Python test doubles."""
import json
import pathlib
import tempfile
import threading
import time
import unittest

from codex_adapter import catalog, reply

SID = "11111111-1111-4111-8111-111111111111"
OLD = "22222222-2222-4222-8222-222222222222"
FAKE = r'''#!/usr/bin/env python3
import json, sys, time, os
sid, old = "11111111-1111-4111-8111-111111111111", "22222222-2222-4222-8222-222222222222"
case = os.path.basename(sys.argv[0])
def send(**msg):
    print(json.dumps(msg), flush=True)
def read():
    line=sys.stdin.readline()
    if not line: sys.exit(0)
    msg=json.loads(line)
    with open("methods","a") as log:
        print(json.dumps(msg if msg.get("method")=="thread/name/set" else msg.get("method")),file=log)
    return msg
def event(text, phase="final_answer", thread=sid, turn="t"):
    send(method="item/completed", params=dict(threadId=thread,turnId=turn,
        item=dict(type="agentMessage",phase=phase,text=text,id="m")))
assert "features.shell_tool=false" in sys.argv and "features.hooks=false" in sys.argv
assert read()["method"]=="initialize"
send(id=1,result={})
assert read()["method"]=="initialized"
msg=read()
params=msg["params"]
if case.startswith("catalog"):
    assert msg["method"]=="model/list" and params["includeHidden"] is False
    assert "cursor" not in params
    send(id=msg["id"],result={"data":[
        dict(id="picker-a",model="demo-a",displayName="Demo A",hidden=False,isDefault=True),
        dict(id="hidden",model="hidden",hidden=True),
        dict(id="invalid",model="invalid\nname")],"nextCursor":"second"})
    msg=read()
    assert msg["method"]=="model/list" and msg["params"]["cursor"]=="second"
    send(id=msg["id"],result={"data":[
        dict(id="picker-a",model="demo-a",displayName="duplicate"),
        dict(id="picker-b",model="demo-b")],"nextCursor":"second" if case=="catalog-cycle" else None})
    sys.exit()
requested=case.startswith("selected-")
if requested:
    assert params["model"]=="demo-a"
    case=case[len("selected-"):]
else:
    assert "model" not in params
assert params["sandbox"]=="read-only" and params["approvalPolicy"]=="never"
if case in ("fork","wrong","reject"):
    assert msg["method"]=="thread/fork" and params["threadId"]==old
elif case in ("resume", "wrong-resume"):
    assert msg["method"]=="thread/resume" and params["threadId"]==sid
else:
    assert msg["method"]=="thread/start" and "threadId" not in params
if case=="reject":
    send(id=2,error={"message":"redacted-internal-detail"})
    sys.exit()
result=dict(thread={"id":old if case in ("wrong","wrong-resume") else sid},cwd=os.getcwd(),
    sandbox={"type":"readOnly","networkAccess":case=="unsafe"},approvalPolicy="never")
if case=="policy":
    result["approvalPolicy"]="on-request"
if case=="unsafe-sandbox":
    result["sandbox"]["type"]="workspaceWrite"
if case=="cwd":
    result["cwd"]=os.path.dirname(os.getcwd())
if case!="absent":
    result["model"]="demo-b" if case=="mismatch" else "demo-a"
send(id=2,result=result)
if case in ("wrong","wrong-resume","unsafe","policy","unsafe-sandbox","cwd","mismatch") or (case=="absent" and requested):
    read()  # The client must close the stream without a prompt or metadata update.
    sys.exit(1)
if case=="stall":
    time.sleep(10)
turn=read()
assert turn["params"]["threadId"]==sid
assert turn["params"]["input"]==[{"type":"text","text":"问题"}]
assert turn["params"]["sandboxPolicy"]=={"type":"readOnly","networkAccess":False}
if requested:
    assert turn["params"]["model"]=="demo-a"
else:
    assert "model" not in turn["params"]
def reroute(thread, identifier):
    send(method="model/rerouted",params=dict(threadId=thread,turnId=identifier,
        fromModel="demo-a",toModel="demo-b"))
if case=="early-route":
    reroute(sid,"t")
if case=="early":
    event("回复")
send(id=3,result=dict(turn={"id":"t"}))
if case=="route":
    reroute(sid,"t")
reroute(sid,"other")
reroute(old,"t")
if case=="request":
    send(id=8,method="item/commandExecution/requestApproval",params={})
    assert read()["error"]["code"]==-32601
    sys.exit()
if case=="tool":
    send(method="item/started",params={"item":{"type":"mcpToolCall"}})
    sys.exit()
if case not in ("empty","early"):
    event("回复")
event("noise","commentary")
event("noise",thread=old)
event("noise",turn="other")
send(method="turn/completed",params=dict(threadId=sid,turn={
    "id":"t","status":"failed" if case=="failed" else "completed"}))
# Log extra requests even if the adapter ignores metadata errors.
while True:
    msg=read()
    if case=="name-error":
        send(id=msg["id"],error={"code":-32601,"message":"unsupported"})
    elif case=="name-timeout":
        time.sleep(10)
    elif case=="name-drop":
        sys.exit()
    else:
        send(id=msg["id"],result={})
'''


class TestCodex(unittest.TestCase):
    def call(self, case, **kw):
        with tempfile.TemporaryDirectory() as d:
            stub = pathlib.Path(d, case)
            stub.write_text(FAKE, encoding="utf-8")
            stub.chmod(0o700)
            cwd = pathlib.Path(d, "workspace")
            cwd.mkdir()
            try:
                if case.startswith("catalog"):
                    return catalog(str(stub), str(cwd), **kw)
                return reply(str(stub), str(cwd), "问题", **kw)
            finally:
                log = cwd / "methods"
                self.methods = [json.loads(line) for line in log.read_text().splitlines()] if log.exists() else []

    def test_new_and_fork_get_one_metadata_label_after_one_turn(self):
        for case, opts in [("start", {}), ("fork", {"source_id": OLD}), ("name-error", {}),
                           ("name-timeout", {}), ("name-drop", {})]:
            with self.subTest(case=case):
                name = "Brainstorm-005 · 示例议题" if opts else "Brainstorm-005"
                start = time.monotonic()
                self.assertEqual(self.call(case, session_name=name, **opts), (SID, "回复"))
                self.assertLess(time.monotonic() - start, 5)
                self.assertEqual(self.methods, ["initialize", "initialized",
                    "thread/fork" if opts else "thread/start", "turn/start",
                    {"id":4, "method":"thread/name/set", "params":{"threadId":SID, "name":name}}])

    def test_resume_invalid_names_and_failed_turns_are_not_renamed(self):
        self.assertEqual(self.call("resume",session_id=SID,session_name="Brainstorm-005"),(SID,"回复"))
        self.assertEqual(self.methods,["initialize","initialized","thread/resume","turn/start"])
        for name in (None, "--flag", "Brainstorm-005 · X\nY", "Brainstorm-005 · "+"x"*150, 5):
            self.assertEqual(self.call("start",session_name=name),(SID,"回复"))
            self.assertEqual(self.methods,["initialize","initialized","thread/start","turn/start"])
        with self.assertRaises(RuntimeError):
            self.call("failed",session_name="Brainstorm-005")
        self.assertEqual(self.methods,["initialize","initialized","thread/start","turn/start"])

    def test_unsafe_or_wrong_session_sends_neither_prompt_nor_title(self):
        for case, opts, method in [
                ("wrong", {"source_id": OLD}, "thread/fork"),
                ("wrong-resume", {"session_id": SID}, "thread/resume"),
                ("unsafe", {}, "thread/start"), ("policy", {}, "thread/start"),
                ("unsafe-sandbox", {}, "thread/start"), ("cwd", {}, "thread/start")]:
            with self.subTest(case=case):
                expected = "session mismatch" if case.startswith("wrong") else "read-only"
                with self.assertRaisesRegex(RuntimeError, expected):
                    self.call(case, session_name="Brainstorm-005", **opts)
                self.assertEqual(self.methods, ["initialize", "initialized", method])

    def test_visible_paginated_catalog_without_turn(self):
        self.assertEqual(self.call("catalog"), {
            "options": [{"id": "demo-a", "label": "Demo A"}, {"id": "demo-b", "label": "demo-b"}],
            "default": "demo-a"})
        self.assertEqual(self.methods, ["initialize","initialized","model/list","model/list"])
        with self.assertRaisesRegex(RuntimeError, "pagination"):
            self.call("catalog-cycle")

    def test_model_forwarding_and_confirmation(self):
        for case, opts in [("start", {}), ("resume", {"session_id": SID}),
                           ("fork", {"source_id": OLD})]:
            with self.subTest(case=case):
                reports = []
                self.assertEqual(self.call("selected-" + case, model="demo-a",
                                           report=lambda *a: reports.append(a), **opts), (SID, "回复"))
                self.assertEqual(reports, [("demo-a", "configured")])

    def test_refuse_model_substitution_and_failed_turns(self):
        for case, error in [("absent", "did not confirm the selected model"), ("mismatch", "did not confirm the selected model"),
                            ("early-route", "different model"), ("route", "different model"), ("failed", "did not complete")]:
            with self.subTest(case=case):
                reports = []
                with self.assertRaisesRegex(RuntimeError, error):
                    self.call("selected-" + case, model="demo-a", report=lambda *a: reports.append(a))
                self.assertEqual(reports, [])

    def test_default_model_options_do_not_invent_evidence(self):
        reports = []
        for case in ("start", "absent", "route"):
            self.call(case, model=None, report=lambda *a: reports.append(a))
        self.assertEqual(reports, [("demo-a", "configured"), ("demo-b", "configured")])
        with self.assertRaisesRegex(RuntimeError, "Invalid Codex model ID"):
            self.call("start", model="no whitespace")

    def test_start_resume_fork(self):
        for case, opts in [("start", {}), ("resume", {"session_id": SID}),
                           ("fork", {"source_id": OLD}), ("early", {})]:
            with self.subTest(case=case):
                self.assertEqual(self.call(case, **opts), (SID, "回复"))

    def test_fail_closed(self):
        for case, expected in [("wrong", "session mismatch"), ("unsafe", "read-only"), ("reject", "request failed"),
                               ("empty", "final answer"), ("tool", "tool call"),
                               ("request", "denied"), ("failed", "did not complete")]:
            with self.subTest(case=case):
                opts = {"source_id": OLD} if case in ("wrong", "reject") else {}
                with self.assertRaisesRegex(RuntimeError, expected) as raised:
                    self.call(case, **opts)
                self.assertNotIn("redacted-internal-detail", str(raised.exception))

    def test_invalid(self):
        for opts in [{"session_id":"--last"}, {"source_id":OLD, "session_id":SID}]:
            with self.assertRaises(RuntimeError):
                self.call("start", **opts)

    def test_timeout_and_cancel(self):
        before = time.monotonic()
        with self.assertRaisesRegex(RuntimeError, "timed out"):
            self.call("stall", timeout=0.15)
        cancel = threading.Event()
        timer = threading.Timer(0.15, cancel.set)
        timer.start()
        try:
            with self.assertRaisesRegex(RuntimeError, "cancelled"):
                self.call("stall", cancel=cancel)
        finally:
            timer.cancel()
        self.assertLess(time.monotonic() - before, 5)


if __name__ == "__main__":
    unittest.main()
