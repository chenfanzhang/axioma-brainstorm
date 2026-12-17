import sqlite3
from contextlib import closing
import tempfile
import threading
import time
import unittest
import uuid
from pathlib import Path

import brainstorm
from model_menu import Menus, migrate


class TestChoices(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root=Path(temp.name)
        self.calls=[]
        self.catalog_calls=[]
        self.slow=None
        self.force_error=False
        self.unreported=False
        self.open()
        self.rid=self.r.state()['room']

    def open(self):
        self.r=brainstorm.Rooms(self.root,self.ask,enable_mcp=True)
        self.addCleanup(self.r.db.close)
        self.r.menus=Menus(self.root,lambda _:None,self.listing)

    def listing(self,a):
        self.catalog_calls.append(a)
        return dict(options=[{'id':a+'-1','label':'A'},{'id':a+'-2','label':'B'},
                             {'id':'--fake'},{'id':'a b'},{'id':'a\nz'}],default=a+'-1')

    def ask(self,a,folder,prompt,sid,src,cancel,*,model=None,report=None,session_name=None):
        self.calls.append((a,model,sid))
        if self.slow:
            self.slow.wait(2)
        if self.force_error:
            raise RuntimeError('未确认该模型')
        if not self.unreported:
            report(model or a+'-default','reported' if a=='claude' else 'configured')
        return sid or str(uuid.uuid4()),'答复 '+str(len(self.calls))

    def select(self,a,model,room=None):
        return self.r.change(dict(action='choose_model',room=room or self.rid,agent=a,model=model))

    def send(self,who='all',wait=True):
        self.r.change(dict(action='send',room=self.rid,who=who,body='讨论一下',key=str(uuid.uuid4())))
        if wait:
            return self.wait()

    def wait(self):
        end=time.monotonic()+4
        while time.monotonic()<end:
            s=self.r.state(self.rid)
            if not s['busy']:
                return s
            time.sleep(.01)
        self.fail('timeout')

    def test_saved_switch_same_chat_history_and_reopen(self):
        self.select('codex','codex-2')
        self.select('claude','claude-1')
        s=self.send()
        self.assertEqual([c[1] for c in self.calls],['codex-2','claude-1',None])
        self.assertEqual([(m['model_id'],m['model_source']) for m in s['msgs'][1:]],
                         [('codex-2','configured'),('claude-1','reported'),('gemini-default','configured')])
        sid=s['seats']['codex']['sid']
        self.select('codex','codex-1')
        other=self.r.create('第二个议题')
        self.assertEqual(self.r.state(other)['seats']['codex']['model'],'')
        self.select('codex','codex-2',other)
        self.r.db.close()
        self.open()
        after=self.send('codex')
        self.assertEqual(self.calls[-1],('codex','codex-1',sid))
        self.assertEqual(after['msgs'][1]['model_id'],'codex-2')
        self.assertEqual(after['msgs'][-1]['requested_model'],'codex-1')
        self.assertEqual(self.r.state(other)['seats']['codex']['model'],'codex-2')
        self.select('codex','')
        self.assertEqual(self.send('codex')['msgs'][-1]['model_id'],'codex-default')
        self.assertEqual(self.calls[-1],('codex',None,sid))

    def test_provider_guard_and_no_raw_command_input(self):
        for a,m in [('codex','claude-1'),('x',''),('claude',None),('gemini','--fake'),('gemini','a b')]:
            with self.assertRaises(ValueError):
                self.select(a,m)
        data=self.r.change(dict(action='models',agent='codex'))
        self.assertEqual(len(data['options']),2)
        self.assertEqual(self.catalog_calls.count('codex'),1)
        self.assertEqual(self.calls,[])

    def test_cannot_change_a_live_window_seat(self):
        self.r.change(dict(action='invite',agent='claude',room=self.rid))
        with self.assertRaises(ValueError):
            self.select('claude','claude-2')

    def test_lock_selection_for_both_rounds(self):
        self.select('gemini','gemini-2')
        self.slow=threading.Event()
        self.send('cross',False)
        try:
            with self.assertRaises(ValueError):
                self.select('gemini','gemini-1')
        finally:
            self.slow.set()
        self.wait()
        self.assertEqual([m for a,m,_ in self.calls if a=='gemini'],['gemini-2']*2)

    def test_reject_missing_confirmation_and_never_retry_with_default(self):
        self.select('gemini','gemini-1')
        self.unreported=True
        self.assertEqual(len(self.send('gemini')['msgs']),1)
        self.force_error=True
        state=self.send('gemini')
        self.assertEqual([c[1] for c in self.calls],['gemini-1','gemini-1'])
        self.assertEqual(state['floor']['results']['gemini'],'failed')
        self.assertEqual(state['seats']['gemini']['model'],'gemini-1')
        self.assertFalse(state['seats']['gemini']['last_model'])

    def test_migration_does_not_guess_old_models(self):
        with closing(sqlite3.connect(':memory:')) as d:
            for table in ('msgs','seats'):
                d.execute(f'CREATE TABLE {table}(body TEXT)')
                d.execute(f"INSERT INTO {table} VALUES ('old')")
            migrate(d)
            migrate(d)
            self.assertEqual(d.execute('SELECT body, model_id,model_source FROM msgs').fetchone(),('old','',''))
            self.assertEqual(d.execute('SELECT body, model,last_model FROM seats').fetchone(),('old','',''))
