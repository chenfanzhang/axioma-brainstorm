import json
import tempfile
import unittest
import uuid
import threading
from pathlib import Path
from claude_adapter import catalog, reply

class ClaudeTests(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.d = Path(t.name)
        self.bin = self.d/'fake'
        self.sid = str(uuid.uuid4())
        self.src = str(uuid.uuid4())
        self.bin.write_text('''#!/usr/bin/env python3
import pathlib,sys,os,json,time
if '--help' in sys.argv:
    assert sys.argv[1:]==['-p','--help'] and not sys.stdin.read()
    if pathlib.Path('unsupported').exists(): print('Usage: claude')
    elif pathlib.Path('error').exists(): sys.exit(2)
    else: print('  -n, --name <name>   Display name')
    sys.exit()
with open('turns','a') as out: print('called',file=out)
pathlib.Path("called").write_text(json.dumps(sys.argv[1:]))
question=sys.stdin.read()
if '--input-format' in sys.argv:
    control=json.loads(question)
    assert control['type']=='control_request' and control['request']['subtype']=='initialize'
    assert 'user' not in question and '--resume' not in sys.argv
    assert '--no-session-persistence' in sys.argv
    models=[dict(value="default",resolvedModel="claude-opus-5-5"),
            dict(value="opus",resolvedModel="claude-opus-5-5"),
            dict(value="claude-fable-5-2[1m]",resolvedModel="claude-fable-5-2"),
            dict(value="sonnet"),dict(value="opusplan"),dict(value="--flag")]
    if pathlib.Path("empty").exists(): models=[]
    for uid in ("wrong",control["request_id"]):
        body=dict(models=models if uid!="wrong" else [dict(value="haiku")],account="PRIVATE")
        print(json.dumps(dict(type="control_response",response=dict(
                subtype="success",request_id=uid,response=body))))
    sys.exit(0)
if question=="wait": time.sleep(10)
if question=="fail": sys.exit(23)
result=dict(session_id=question,subtype="success",result="ok",is_error=False)
if pathlib.Path("frames").is_file():
    init,assistant,models=json.loads(pathlib.Path("frames").read_text())
    if init: print(json.dumps(dict(type="system",subtype="init",model=init)))
    if assistant:
        print(json.dumps(dict(type="assistant",message={"model":assistant})))
        print(json.dumps(dict(type="assistant",parent_tool_use_id="helper",
                             message={"model":"claude-haiku-4-5"})))
    result.update(type="result",modelUsage={m:{} for m in models})
print(json.dumps(result))
''')
        self.bin.chmod(0o700)
    def ask(self,*args,**kwargs):
        return reply(str(self.bin),str(self.d),*args,**kwargs)
    def flags(self):
        return json.loads((self.d/'called').read_text())
    def test_start_fork_and_resume(self):
        self.assertEqual(self.ask(self.sid),(self.sid,'ok'))
        self.assertNotIn('--resume',self.flags())
        self.assertEqual(self.ask(self.sid,source_id=self.src),(self.sid,'ok'))
        f=self.flags()
        self.assertIn('--fork-session',f)
        self.assertEqual(f[f.index('--tools')+1],'')
        self.assertEqual(f[f.index('--resume')+1],self.src)
        self.assertEqual(self.ask(self.sid,session_id=self.sid),(self.sid,'ok'))
        self.assertNotIn('--fork-session',self.flags())
    def test_print_name_only_on_first_new_turn(self):
        name='Brainstorm-005'
        self.assertEqual(self.ask(self.sid,session_name=name),(self.sid,'ok'))
        flags=self.flags()
        self.assertEqual(flags[flags.index('--name')+1],name)
        self.assertEqual((self.d/'turns').read_text().splitlines(),['called'])
        for opts in ({'source_id':self.src},{'session_id':self.sid}):
            self.assertEqual(self.ask(self.sid,session_name=name,**opts),(self.sid,'ok'))
            self.assertNotIn('--name',self.flags())
        for value in ('--flag',5,'Brainstorm-005 · 议题','Brainstorm-005\n'):
            self.assertEqual(self.ask(self.sid,session_name=value),(self.sid,'ok'))
            self.assertNotIn('--name',self.flags())
            self.assertNotIn('议题',str(self.flags()))
    def test_missing_name_capability_falls_back_before_sending_without_retry(self):
        for index,flag in enumerate(('unsupported','error'),1):
            marker=self.d/flag
            marker.touch()
            self.assertEqual(self.ask(self.sid,session_name='Brainstorm-005'),(self.sid,'ok'))
            self.assertNotIn('--name',self.flags())
            self.assertEqual((self.d/'turns').read_text().splitlines(),['called']*index)
            marker.unlink()
        with self.assertRaises(RuntimeError):
            self.ask('fail',session_name='Brainstorm-005')
        self.assertEqual((self.d/'turns').read_text().splitlines(),['called']*3)
    def test_bad_session(self):
        for prompt,kwargs in [(self.src,{'source_id':self.src}),(self.src,{'session_id':self.sid}),
                              ('invalid',{}),('fail',{})]:
            with self.assertRaises(RuntimeError):
                self.ask(prompt,**kwargs)

    def test_session_identity_is_checked_with_canonical_ids(self):
        self.assertEqual(self.ask(self.sid, session_id=self.sid.upper()), (self.sid, "ok"))
        with self.assertRaisesRegex(RuntimeError, "session mismatch"):
            self.ask(self.src, source_id=self.src.upper())
        with self.assertRaisesRegex(RuntimeError, "Invalid Claude session ID"):
            self.ask(self.sid, source_id="")
    def test_cancel(self):
        stop=threading.Event()
        stop.set()
        with self.assertRaises(RuntimeError):
            self.ask(self.sid,cancel=stop)
        self.assertFalse((self.d/'called').exists())
        with self.assertRaises(RuntimeError):
            self.ask('wait',timeout=0.1)

    def frames(self, models, assistant=None, init=None):
        (self.d/'frames').write_text(json.dumps([init,assistant,models]))

    def test_catalog_initialize_only_and_resolved_ids(self):
        result = catalog(str(self.bin),str(self.d))
        self.assertEqual(result["default"],"claude-opus-5-5")
        self.assertEqual([r["id"] for r in result["options"]],
                         ["claude-opus-5-5","claude-fable-5-2","sonnet"])
        self.assertNotIn("PRIVATE",str(result))
        self.assertNotIn("--model",self.flags())
        (self.d/"empty").touch()
        with self.assertRaises(RuntimeError):
            catalog(str(self.bin),str(self.d))

    def test_model_per_turn_default_and_alias(self):
        calls=[]
        report=lambda *a: calls.append(a)
        self.frames(["claude-sonnet-5-5"])
        self.ask(self.sid,report=report)
        self.assertNotIn("--model",self.flags())
        self.ask(self.sid,model="sonnet",session_id=self.sid,report=report)
        flags=self.flags()
        self.assertEqual(flags[flags.index("--model")+1],"sonnet")
        self.assertNotIn("--fallback-model",flags)
        self.assertEqual(calls,[("claude-sonnet-5-5","reported")]*2)
        self.frames(["claude-haiku-4-5-20251001"])
        self.ask(self.sid,model="claude-haiku-4-5",report=report)
        self.assertEqual(calls[-1],("claude-haiku-4-5-20251001","reported"))

    def test_model_usage_helpers_and_ambiguity(self):
        opus,haiku="claude-opus-5-5","claude-haiku-4-5"
        calls=[]
        report=lambda *a: calls.append(a)
        self.frames([haiku,opus],assistant=opus,init=opus)
        self.ask(self.sid,model=opus,report=report)
        self.assertEqual(calls.pop(),(opus,"reported"))
        self.frames([haiku,opus],init=opus)
        self.ask(self.sid,model=opus,report=report)
        self.assertEqual(calls.pop(),(opus,"configured"))
        self.frames([haiku,opus])
        self.ask(self.sid,report=report)
        self.assertFalse(calls)
        self.frames([],init=opus)
        self.ask(self.sid,model=opus,report=report)
        self.assertEqual(calls.pop(),(opus,"configured"))

    def test_no_unverified_pinned_model_or_silent_substitution(self):
        opus,haiku="claude-opus-5-5","claude-haiku-4-5"
        calls=[]
        for choice,models,assistant,init in [
                ("opus",[haiku],None,opus), (opus,["claude-opus-5"],None,opus),
                (opus,[opus,haiku],haiku,opus), (opus,[],None,None),
                (opus,[opus],"other-model",opus),
                (opus,[opus,haiku],None,None), ("--model",[opus],opus,opus)]:
            self.frames(models,assistant=assistant,init=init)
            with self.subTest(choice=choice,models=models),self.assertRaises(RuntimeError):
                self.ask(self.sid,model=choice,report=lambda *a: calls.append(a))
        self.assertFalse(calls)
