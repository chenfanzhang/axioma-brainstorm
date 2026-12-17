"""Offline tests only. Every child process is a fake ACP server."""
import tempfile
import threading
import time
import unittest
from pathlib import Path

from gemini_adapter import catalog, reply

_FAKE = r"""
import json, sys, time
from pathlib import Path

assert sys.argv[1:] == ['acp','--sandbox','--agent','brainstorm-guest','--disable-telemetry']
agent = Path('.agents/agents/brainstorm-guest.md').read_text()
assert 'tools: []' in agent and 'excludeDefaultComponents: true' in agent and 'inheritMcp: false' in agent
model, mode, effort = 'claude', 'auto', 'medium'
if case=='current':
    model='gemini-4-carbon-low'
def options():
    models = ['claude', 'gemini-pro-orchestrator', 'gemini-4-carbon-medium', 'gemini-4-carbon-low']
    if case != 'first':
        models.append('gemini-4-neon-high')
    if case == 'nogoog':
        models = ['claude', 'gemini-pro-orchestrator']
    if case.startswith('split'):
        models = ['claude','gemini-4-neon']
    items = [
        {'id':'mode','currentValue':mode},
        {'id':'model','currentValue':model,'options':[{'group':'Models','options':[{'value':m} for m in models]}]}
    ]
    if case.startswith('split') and case!='split-no-level':
        items.append({'id':'thought_level','currentValue':effort,
                      'options':[{'value':v} for v in ['medium','high','Extra']]})
    return {'configOptions':items}
def send(**values):
    print(json.dumps(dict(jsonrpc='2.0',**values)),flush=True)
def chunk(kind,text,sid='child'):
    send(method='session/update',params={'sessionId':sid,'update':{'sessionUpdate':kind,
         'content':{'type':'text','text':text}}})
for line in sys.stdin:
    packet = json.loads(line)
    op, data, i = packet['method'], packet['params'], packet['id']
    with open('operations','a') as f:
        f.write(op+'\n')
    if case == 'stall':
        time.sleep(8)
    if op == 'initialize':
        assert data['clientCapabilities']=={}
        result={'protocolVersion':1}
        if case.startswith("title") or case in ("unsafe", "partial"):
            title={"title-null":None,"title-invalid":True}.get(case,{})
            result["agentCapabilities"]={"sessionCapabilities":{"title":title}}
    elif op in ('session/new','session/fork','session/resume'):
        assert data['mcpServers'] == []
        if case == 'fail':
            send(id=i,error={'code':-32002,'message':'secret'})
            continue
        if op == 'session/fork':
            assert data['sessionId']=='old'
        if op=='session/resume':
            assert data['sessionId']=='child'
        result=options()
        if op!='session/resume' or case=='switched':
            result['sessionId']={'unsafe':'old','switched':'other'}.get(case,'child')
        chunk('agent_message_chunk','private')
    elif op == 'session/set_config_option':
        if data['configId']=='mode':
            mode=data['value']
        elif data['configId']=='thought_level':
            if case != 'split-ignore':
                effort=data['value']
        elif case!='ignore':
            model=data['value']
        result=options()
    elif op == 'session/set_title':
        assert data['sessionId']=='child'
        assert data['title'] in ('Brainstorm-005 · 示例议题','Brainstorm-006')
        Path('stored').write_text(data['title'])
        if case=='title-denied':
            send(id=i,error={'code':-32602,'message':'private'})
            continue
        if case=='title-stall':
            time.sleep(8)
        chunk('agent_message_chunk','private')
        result={'title':data['title']}
    elif op == 'session/prompt':
        expected = {'explicit':'gemini-4-carbon-low','first':'gemini-4-carbon-medium',
                    'current':'gemini-4-carbon-low','split':'gemini-4-neon',
                    'split-auto':'gemini-4-neon','split-change':'gemini-4-neon'}.get(case,'gemini-4-carbon-medium')
        assert model==expected and mode=='plan' and data['sessionId']=='child'
        if case.startswith('split'):
            assert effort==('medium' if case=='split-auto' else 'Extra')
        chunk('agent_thought_chunk','private')
        chunk('agent_message_chunk','not this one','another')
        chunk('agent_message_chunk','公')
        if case=='permission':
            send(method='session/request_permission',id=88,params={})
            time.sleep(4)
        if case=='tool':
            chunk('tool_call','oops')
        if case in ('changed','split-change'):
            if case=='changed':
                model='claude'
            else:
                effort='medium'
            send(method='session/update',params={'sessionId':'child','update':dict(
                sessionUpdate='config_option_update',**options())})
        chunk('agent_message_chunk','开')
        result={'stopReason':'cancelled' if case=='partial' else 'end_turn'}
    else:
        raise AssertionError(op)
    send(id=i,result=result)
"""


class TestGeminiAdapter(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name)
        self.executable = self.path / "fake-agy"

    def chat(self, case="", **kwargs):
        self.executable.write_text("#!/usr/bin/env python3\ncase=" + repr(case) + "\n" + _FAKE)
        self.executable.chmod(0o700)
        return reply(str(self.executable), str(self.path), "测试", **kwargs)

    def test_fork_then_resume(self):
        self.assertEqual(self.chat(source_id="old"), ("child", "公开"))
        self.assertEqual(self.chat(session_id="child"), ("child", "公开"))
        calls = (self.path / "operations").read_text()
        self.assertEqual(calls.count("session/fork"), 1)
        self.assertEqual(calls.count("session/resume"), 1)
        self.assertNotIn("session/new", calls)

    def test_new(self):
        self.assertEqual(self.chat(), ("child", "公开"))

    def test_name_new_and_fork_with_metadata_only(self):
        for opts, title in [({}, "Brainstorm-005 · 示例议题"), ({"source_id":"old"}, "Brainstorm-006")]:
            with self.subTest(opts=opts):
                self.assertEqual(self.chat("title", session_name=title, **opts), ("child", "公开"))
                self.assertEqual((self.path / "stored").read_text(), title)
                calls = (self.path / "operations").read_text().splitlines()
                self.assertEqual(calls[-2:], ["session/prompt", "session/set_title"])
                self.assertEqual(calls.count("session/prompt"), 1)
                (self.path / "operations").unlink()

    def test_no_rename_for_resume_missing_name_or_unadvertised_capability(self):
        for case, opts in [("", {}), ("title-null", {}), ("title-invalid", {}),
                           ("title", {"session_id":"child"}), ("title", {"session_name":None}),
                           ("title", {"session_name":"Brainstorm-005 · X\nY"}),
                           ("title", {"session_name":"--flag"})]:
            with self.subTest(case=case, opts=opts):
                self.assertEqual(self.chat(case, **{"session_name":"Brainstorm-006", **opts}),
                                 ("child", "公开"))
        calls = (self.path / "operations").read_text().splitlines()
        self.assertNotIn("session/set_title", calls)
        self.assertEqual(calls.count("session/prompt"), 7)

    def test_no_rename_for_reused_source_id_or_incomplete_response(self):
        for case in ("unsafe", "partial"):
            with self.subTest(case=case), self.assertRaises(RuntimeError):
                self.chat(case, source_id="old", session_name="Brainstorm-006")
        self.assertNotIn("session/set_title", (self.path / "operations").read_text())

    def test_title_failure_preserves_answer_without_retry(self):
        for case in ("title-denied", "title-stall"):
            with self.subTest(case=case):
                start = time.monotonic()
                self.assertEqual(self.chat(case, session_name="Brainstorm-006"), ("child", "公开"))
                self.assertLess(time.monotonic() - start, 4)
        calls = (self.path / "operations").read_text().splitlines()
        self.assertEqual(calls.count("session/prompt"), 2)
        self.assertEqual(calls.count("session/set_title"), 2)

    def test_catalog_reads_only_model_listing(self):
        self.executable.write_text("""#!/usr/bin/env python3
import sys
assert sys.argv[1:]==['models']
assert sys.stdin.read()==''
print('claude-foo\\tClaude')
print('gemini-4-carbon-low\\tGemini 4 Carbon (Low)')
print('gemini-4-neon-high\\tGemini 4 Neon (High)')
print('gemini-pro-orchestrator-neon\\tOrchestrator (Neon)')
print('gemini-4-neon-high\\tGemini 4 Neon (High)')
""")
        self.executable.chmod(0o700)
        self.assertEqual(catalog(self.executable, self.path), {
            "options":[{"id":"gemini-4-carbon-low","label":"Gemini 4 Carbon (Low)"},
                       {"id":"gemini-4-neon-high","label":"Gemini 4 Neon (High)"}],
            "default":""})
        self.assertFalse((self.path / ".agents").exists())
        self.executable.write_text("#!/bin/sh\necho 'claude-other'\n")
        self.assertEqual(catalog(self.executable, self.path), {"options":[], "default":""})
        self.executable.write_text("#!/bin/sh\necho 'private' >&2\nexit 9\n")
        with self.assertRaises(RuntimeError) as err:
            catalog(self.executable, self.path)
        self.assertNotIn("private", str(err.exception))

    def test_explicit_model_and_effort(self):
        for case, wanted in (("explicit", "gemini-4-carbon-low"), ("split", "gemini-4-neon-xhigh")):
            with self.subTest(case=case):
                reported = []
                answer = self.chat(case, session_id="child", model=wanted,
                                   report=lambda *args: reported.append(args))
                self.assertEqual(answer, ("child", "公开"))
                self.assertEqual(reported, [(wanted, "configured")])

    def test_default_order_and_reporting(self):
        for case, ident in (("", "gemini-4-carbon-medium"), ("current", "gemini-4-carbon-low"),
                            ("first", "gemini-4-carbon-medium")):
            with self.subTest(case=case):
                reported = []
                self.chat(case, report=lambda *args: reported.append(args))
                self.assertEqual(reported, [(ident, "configured")])

    def test_split_automatic_reports_current_level(self):
        reports=[]
        self.chat('split-auto', report=lambda *args: reports.append(args))
        self.assertEqual(reports,[('gemini-4-neon-medium','configured')])

    def test_never_guess_missing_selection_or_effort(self):
        reports = []
        for case, selected in (("", "claude"), ("", ""), ("", "gemini-pro-orchestrator-neon"),
                               ("", "gemini-unlisted"), ("split-ignore", "gemini-4-neon-xhigh"),
                               ("split-no-level", "gemini-4-neon-high"), ("split", "gemini-4-neon-low")):
            with self.subTest(case=case, selected=selected), self.assertRaises(RuntimeError):
                self.chat(case, model=selected, report=lambda *args: reports.append(args))
        self.assertNotIn("session/prompt", (self.path / "operations").read_text())
        with self.assertRaisesRegex(RuntimeError, "thinking level"):
            self.chat("split-change", model="gemini-4-neon-xhigh", report=lambda *args: reports.append(args))
        self.assertEqual(reports, [])

    def test_no_fallback(self):
        for case, ids in (("fail", {"source_id":"old"}), ("unsafe", {"source_id":"old"}),
                          ("switched", {"session_id":"child"}), ("nogoog", {}), ("ignore", {})):
            with self.subTest(case=case), self.assertRaises(RuntimeError) as error:
                self.chat(case, **ids)
            self.assertNotIn("secret", str(error.exception))
        self.assertNotIn("session/prompt", (self.path / "operations").read_text())

    def test_abort_instead_of_publishing(self):
        for case in ("tool", "permission", "partial", "changed"):
            with self.subTest(case=case), self.assertRaises(RuntimeError):
                self.chat(case)

    def test_interruption(self):
        with self.assertRaisesRegex(RuntimeError, "timed out"):
            self.chat("stall", timeout=0.15)
        event = threading.Event()
        timer = threading.Timer(0.2, event.set)
        timer.start()
        self.addCleanup(timer.cancel)
        with self.assertRaisesRegex(RuntimeError, "cancelled"):
            self.chat("stall", cancel=event)

    def test_invalid(self):
        with self.assertRaises(RuntimeError):
            self.chat(source_id="old", session_id="child")
        with self.assertRaises(RuntimeError):
            self.chat(session_id="")


if __name__ == "__main__":
    unittest.main()
