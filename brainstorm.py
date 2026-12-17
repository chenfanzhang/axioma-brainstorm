"""Brainstorm · local, human-initiated conversations with native CLI branches."""
from __future__ import annotations

import argparse
import fcntl
import hmac
import importlib
import json
import os
from pathlib import Path
import secrets
import shutil
import signal
import sqlite3
import sys
import threading
import time
import uuid
import webbrowser
import tempfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HERE = Path(__file__).resolve().parent
from bridge import Bridge
from moderation import AGENTS, DEFAULT_ROOM, Round, directions, pass_reason, order_for
from model_menu import Menus, migrate, model_id
from discussion import Discussion, InvalidChairReply, CHECKPOINTS, MAX_CALLS, contextual_tail
from app_paths import DATA
from conversation import invitation, localized_error, prompt_header
import demo as walkthrough


def binary(a):
    bundled = Path('/Applications/ChatGPT.app/Contents/Resources/codex-cli/bin/codex')
    if a == 'codex' and bundled.is_file() and os.access(bundled, os.X_OK):
        return str(bundled)
    return shutil.which('agy' if a == 'gemini' else a)


def as_uuid(s):
    try:
        return str(uuid.UUID(s))
    except (TypeError, AttributeError, ValueError):
        raise ValueError('Use the session UUID from the original client.') from None


def real(a, folder, prompt, sid, src, stop, *, model=None, report=None, session_name=None):
    exe = binary(a)
    if not exe:
        raise RuntimeError(f'{AGENTS[a]} client not found. Install it and check PATH.')
    adapter = importlib.import_module(a+'_adapter')
    return adapter.reply(exe, str(folder), prompt, session_id=sid, source_id=src,
                         timeout=300, cancel=stop, model=model, report=report, session_name=session_name)


def text(value, limit):
    if (not isinstance(value,str) or not value.strip() or len(value)>limit
            or '\x00' in value or any(0xD800<=ord(c)<=0xDFFF for c in value)):
        raise ValueError(f'Enter 1 to {limit} valid characters.')
    return value.strip()


class Rooms:
    def __init__(self, root, ask=real, *, demo=False, enable_mcp=False):
        self.demo = demo
        self.mcp_enabled = bool(enable_mcp and not demo)
        if demo:
            ask = walkthrough.reply
        self.root, self.ask = Path(root), ask
        self.root.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.guard = threading.RLock()
        self.events = {}
        self.bridge = Bridge()
        self.menus = Menus(self.root,binary)
        self.db = sqlite3.connect(self.root/'meetings.db', check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        with self.db as d:
            d.executescript("""
            CREATE TABLE IF NOT EXISTS rooms (id TEXT PRIMARY KEY,title TEXT,created REAL);
            -- Keep the former visible rowid on upgrade. SQLite may reassign
            -- implicit rowids after VACUUM. A retired number must not be reused.
            CREATE TABLE IF NOT EXISTS room_numbers (
                number INTEGER PRIMARY KEY AUTOINCREMENT, room TEXT NOT NULL UNIQUE);
            INSERT INTO room_numbers(number,room)
                SELECT rowid,id FROM rooms WHERE NOT EXISTS (SELECT 1 FROM room_numbers);
            INSERT INTO room_numbers(room)
                SELECT id FROM rooms WHERE id NOT IN (SELECT room FROM room_numbers) ORDER BY rowid;
            CREATE TRIGGER IF NOT EXISTS number_new_room AFTER INSERT ON rooms BEGIN
                INSERT INTO room_numbers(room) SELECT NEW.id
                WHERE NOT EXISTS (SELECT 1 FROM room_numbers WHERE room=NEW.id);
            END;
            CREATE TABLE IF NOT EXISTS seats (room TEXT,agent TEXT,source TEXT,sid TEXT UNIQUE,
              through INTEGER DEFAULT 0,err TEXT DEFAULT '', PRIMARY KEY (room,agent));
            CREATE TABLE IF NOT EXISTS msgs (id INTEGER PRIMARY KEY AUTOINCREMENT,room TEXT,
              speaker TEXT,body TEXT,ts REAL,phase TEXT);
            CREATE INDEX IF NOT EXISTS discussion ON msgs(room,id);
            CREATE TABLE IF NOT EXISTS actions (id TEXT PRIMARY KEY,room TEXT);
            CREATE TABLE IF NOT EXISTS rounds (room TEXT PRIMARY KEY,payload TEXT);
            CREATE TABLE IF NOT EXISTS live (room TEXT,agent TEXT,PRIMARY KEY(room,agent));
            """)
            migrate(d)
            for saved in d.execute('SELECT * FROM rounds').fetchall():
                floor=json.loads(saved['payload'])
                if floor.get('turn'):
                    floor.update(active=None,turn=None,summary='Previous discussion interrupted. No messages were resubmitted.')
                    if floor.get('mode')=='free':
                        floor['outcome']='stopped'
                    for a,st in floor['results'].items():
                        if st in ('waiting','speaking'):
                            floor['results'][a]='stopped'
                    self._save_floor(saved['room'],floor)
            # Interrupted turns are never automatically resubmitted.
            if not d.execute('SELECT 1 FROM rooms WHERE title=?',(DEFAULT_ROOM,)).fetchone():
                self.create(DEFAULT_ROOM)
    def create(self,title):
        with self.guard, self.db as d:
            rid = str(uuid.uuid4())
            d.execute('INSERT INTO rooms VALUES(?,?,?)',(rid,text(title,64),time.time()))
            d.executemany('INSERT INTO seats(room,agent) VALUES(?,?)',[(rid,a) for a in AGENTS])
            return rid
    def _save_floor(self,rid,floor):
        self.db.execute("INSERT OR REPLACE INTO rounds VALUES(?,?)",(rid,json.dumps(floor,ensure_ascii=False)))
    def _live(self,rid,a):
        return bool(self.db.execute("SELECT 1 FROM live WHERE room=? AND agent=?",(rid,a)).fetchone())
    def _connection(self,rid,a):
        b=self.bridge.status(rid,a)
        return 'expired' if self._live(rid,a) and b=='offline' else b
    def state(self,rid=None):
        with self.guard:
            rooms = [dict(r) for r in self.db.execute(
                'SELECT n.number,r.* FROM rooms r JOIN room_numbers n ON n.room=r.id ORDER BY r.created DESC')]
            rid = rid or rooms[0]['id']
            if rid not in {r['id'] for r in rooms}:
                raise ValueError('找不到这个议题。')
            seats = {s['agent']:dict(s,available=self.demo or bool(binary(s['agent'])),bridge=self._connection(rid,s['agent']))
                     for s in self.db.execute('SELECT * FROM seats WHERE room=?',(rid,))}
            msgs = [dict(r) for r in self.db.execute('SELECT * FROM msgs WHERE room=? ORDER BY id',(rid,))]
            job=self.events.get(rid)
            saved=self.db.execute("SELECT payload FROM rounds WHERE room=?",(rid,)).fetchone()
            floor=job.snapshot() if job else json.loads(saved[0]) if saved else None
            return dict(demo=self.demo,mcpEnabled=self.mcp_enabled,rooms=rooms,room=rid,seats=seats,msgs=msgs,floor=floor,busy=job.busy if job else None)
    def sources(self,a):
        if a not in AGENTS:
            raise ValueError('未知成员。')
        import sessions
        choices = sessions.list_sources(a,binary(a))
        return choices[:100]
    def _add(self,rid,name,body,phase):
        return self.db.execute('INSERT INTO msgs(room,speaker,body,ts,phase) VALUES(?,?,?,?,?)',
                               (rid,name,body,time.time(),phase)).lastrowid
    def _configure(self,rid,a,action,req):
        if a not in AGENTS:
            raise ValueError('未知成员。')
        seat=self.db.execute('SELECT * FROM seats WHERE room=? AND agent=?',(rid,a)).fetchone()
        if seat['sid']:
            raise ValueError('已有讨论分支。如需换来源，请新建议题。')
        if action=='invite':
            with self.db as d:
                d.execute('INSERT OR IGNORE INTO live VALUES(?,?)',(rid,a))
                d.execute("UPDATE seats SET source=NULL,through=0,err='' WHERE room=? AND agent=?",(rid,a))
            code=self.bridge.issue(rid,a)
            server={'command':sys.executable,'args':['-B','-E','-s',str(HERE/'bridge.py')]}
            if a=='codex':
                config='[mcp_servers.brainstorm]\ncommand = '+json.dumps(server['command'])+'\nargs = '+json.dumps(server['args'],ensure_ascii=False)
            else:
                config=json.dumps({'mcpServers':{'brainstorm':server}},indent=2,ensure_ascii=False)
            instruction=invitation(AGENTS[a], code, req.get('language','en'))
            return dict(code=code,config=config,instruction=instruction)
        if action=='revoke':
            self.bridge.revoke(rid,a)
            with self.db as d:
                d.execute('DELETE FROM live WHERE room=? AND agent=?',(rid,a))
                d.execute("UPDATE seats SET through=0,err='' WHERE room=? AND agent=?",(rid,a))
        else:
            if self._live(rid,a):
                raise ValueError('请先解除原窗口配对，再选择本机会话。')
            src=as_uuid(req['source']) if req.get('source') else None
            with self.db as d:
                d.execute("UPDATE seats SET source=?,err='' WHERE room=? AND agent=?",(src,rid,a))
        return self.state(rid)

    def change(self,req):
        action=req.get('action')
        language=req.get('language','en')
        if language not in ('en','zh'):
            raise ValueError('Unsupported language.')
        if action=='invite' and not self.mcp_enabled:
            raise ValueError('Original-window access is disabled. See the MCP guide.')
        if self.demo:
            if action=='models':
                return dict(default='',options=[])
            if action not in ('new','send','skip','stop','interject'):
                raise ValueError('Client connections are disabled in the scripted demo.')
        if action=='models':
            return self.menus.get(req.get('agent'),req.get('refresh') is True)
        if action=='choose_model':
            # Discovery can take seconds. Never hold the room lock while it runs.
            self.menus.check(req.get('agent'),req.get('model'))
        if action=='sources':
            return dict(items=self.sources(req.get('agent')))
        if action=='new':
            return self.state(self.create(req.get('title')))
        with self.guard:
            rid=as_uuid(req.get('room'))
            if not self.db.execute('SELECT 1 FROM rooms WHERE id=?',(rid,)).fetchone():
                raise ValueError('找不到这个议题。')
            job=self.events.get(rid)
            if action in ('send','interject'):
                key=as_uuid(req.get('key'))
                if self.db.execute('SELECT 1 FROM actions WHERE id=?',(key,)).fetchone():
                    return self.state(rid)
            if action=='interject':
                # A speaker may change while the user types. The initial message id
                # identifies this discussion across all its speakers and phases.
                discussion=req.get('discussion')
                if job and discussion is None and req.get('turn')==job.floor['turn']:
                    discussion=job.start
                if type(discussion) is not int:
                    raise ValueError('请先刷新讨论进度，已保留草稿。')
                if job:
                    current=job.start
                else:
                    # A draft submitted just after the last reply is still a
                    # public message. Never launch a new round on its behalf.
                    saved=self.db.execute('SELECT payload FROM rounds WHERE room=?',(rid,)).fetchone()
                    current=json.loads(saved[0]).get('discussion') if saved else None
                if discussion!=current:
                    raise ValueError('讨论已切换，请核对后再发送。已保留草稿。')
                body=text(req.get('body'),8000)
                with self.db as d:
                    d.execute('INSERT INTO actions VALUES(?,?)',(key,rid))
                    comment=self._add(rid,'human',body,'interject')
                if job:
                    job.last_comment=comment
                return self.state(rid)
            if action in ('skip','stop'):
                if not job:
                    if action=='stop':
                        return self.state(rid)
                    raise ValueError('本轮已结束，请重新发送。')
                if action=='stop' and 'discussion' in req:
                    if type(req['discussion']) is not int or req['discussion']!=job.start:
                        raise ValueError('本轮已结束，新的讨论不受影响。')
                elif req.get('turn')!=job.floor['turn']:
                    raise ValueError('发言人已变化，请核对当前进度。')
                if action=='stop':
                    job.interrupt()
                    return self.state(rid)
                if job.halt:
                    raise ValueError('正在结束当前发言。')
                if action=='skip':
                    if not job.floor['active']:
                        raise ValueError('正在切换发言人。')
                    job.cancel.set()
                    job.busy='正在跳过当前成员' if job.language=='zh' else 'Skipping this speaker'
                    return self.state(rid)
            elif job:
                raise ValueError('本轮正在讨论。可选择插话或先停止。')
            if action=='choose_model':
                a=req['agent']
                if self._live(rid,a):
                    raise ValueError('请在已配对的原窗口中选择模型。')
                with self.db as d:
                    d.execute("UPDATE seats SET model=? WHERE room=? AND agent=?",(req['model'],rid,a))
                return self.state(rid)
            if action in ('invite','revoke','bind'):
                return self._configure(rid,req.get('agent'),action,req)
            if action!='send':
                raise ValueError('无效操作。')
            who=req.get('who','free')
            if who not in ('free','all','cross','note',*AGENTS):
                raise ValueError('请选择发言对象。')
            chair=req.get('chair','codex')
            if who=='free':
                if not isinstance(chair,str) or chair not in AGENTS:
                    raise ValueError('请选择一位主持人。')
            first=req.get('first','codex')
            targets=order_for(who,first)
            body=text(req.get('body'),8000)
            with self.db as d:
                d.execute('INSERT INTO actions VALUES(?,?)',(key,rid))
                start=self._add(rid,'human',body,who)
                next_job=Discussion(chair,start,language) if who=='free' else Round(who,first,start,language) if who!='note' else None
                if next_job:
                    required=[a for a in targets if self._live(rid,a)]
                    blocked=self.bridge.start_meeting(rid,required=required)
                    if blocked:
                        # Roll back both the public message and its request ID.
                        name=AGENTS[blocked]
                        raise ValueError(f'{name} 原窗口未在等候。请先恢复等候或重新配对，草稿已保留。' if language=='zh'
                                         else f'{name} is not listening. Resume or pair its window first. Your draft is saved.')
            if next_job:
                self._start(rid,next_job)
            return self.state(rid)

    def _start(self,rid,job):
        self.events[rid]=job
        with self.db:
            self._save_floor(rid,job.floor)
        threading.Thread(target=self._run,args=(rid,job),daemon=True).start()

    def _prepare(self,rid,a,job,phase,position):
        seat=self.db.execute('SELECT * FROM seats WHERE room=? AND agent=?',(rid,a)).fetchone()
        delta=[dict(r) for r in self.db.execute(
            'SELECT id,speaker,body,phase FROM msgs WHERE room=? AND id>? ORDER BY id',(rid,seat['through']))]
        free=isinstance(job,Discussion)
        if not delta and not free:
            return None
        notes=[r[0] for r in self.db.execute(
            "SELECT body FROM msgs WHERE room=? AND phase='note' AND id<=? ORDER BY id DESC LIMIT 8",
            (rid,seat['through']))][::-1]
        title=self.db.execute('SELECT title FROM rooms WHERE id=?',(rid,)).fetchone()[0]
        question=self.db.execute('SELECT body FROM msgs WHERE room=? AND id=?',(rid,job.start)).fetchone()[0]
        context={'language':job.language,'发言阶段':phase,'议题':title,'本轮问题':question,'用户记录的决定':notes,'新增公开发言':delta}
        cursor=delta[-1]['id'] if delta else seat['through']
        if free:
            context.update(job.public_payload(phase))
            if job.last_comment:
                comments=self.db.execute(
                    "SELECT id,body FROM msgs WHERE room=? AND id>? AND speaker='human' AND phase='interject' ORDER BY id DESC LIMIT 40",
                    (rid,job.start))
                context['用户本场补充']=contextual_tail(comments,12000)
            # The active speaker may already have seen all public messages.
            # Reattach relevant public context for each new role, especially
            # when a chair switches between participation and assessment.
            if len(json.dumps(delta,ensure_ascii=False))>57000:
                context['新增公开发言']=contextual_tail(reversed(delta),46000)
                context['历史范围']='以下为最近发言节选，不能据此推断较早内容。'
            start=context['新增公开发言'][0]['id'] if context['新增公开发言'] else cursor+1
            recent=self.db.execute('SELECT id,speaker,body,phase FROM msgs WHERE room=? AND id<? ORDER BY id DESC LIMIT 40',(rid,start))
            context['近期公开讨论（补充背景）']=contextual_tail(recent,18000)
            if len(json.dumps(context,ensure_ascii=False))>90000:
                context['用户记录的决定']=list(reversed([x[:1200] for x in reversed(notes)]))
                context['近期公开讨论（补充背景）']=contextual_tail(reversed(context['近期公开讨论（补充背景）']),8000)
                context['新增公开发言']=contextual_tail(reversed(delta),36000)
                context['历史范围']='较长内容已节选，缺失的信息不得当作事实。'
        payload=json.dumps(context,ensure_ascii=False)
        if len(payload)>90000:
            raise RuntimeError('未读消息过长。请建立新议题并写入必要的讨论背景。')
        manual=self._live(rid,a)
        task=job.prompt(phase,a,position) if free else directions(phase,position,job.who in AGENTS,job.language)
        prompt=prompt_header(AGENTS[a],task,job.language,manual)+'\n'+payload
        return seat,prompt,manual,cursor

    def _speak(self,rid,a,job,phase,position):
        with self.guard:
            if job.halt:
                return False
            work=self._prepare(rid,a,job,phase,position)
            if not work:
                job.record(a,'passed','没有未读发言')
                return False
            seat,prompt,manual,cursor=work
            src=None if seat['sid'] else seat['source']
            # A public room name may be sensitive. Use only a stable local
            # number for the native label. It never identifies the session.
            label=None
            if not manual and not self.demo and not seat['sid'] and not (a=='claude' and src):
                number=self.db.execute('SELECT number FROM room_numbers WHERE room=?',(rid,)).fetchone()[0]
                label=f'Brainstorm-{number:03d}'
            job.enter(a,phase)
            with self.db as d:
                d.execute('UPDATE seats SET err=? WHERE room=? AND agent=?',(('上轮未完成，请核对后再点名。' if job.language=='zh' else 'The previous turn was interrupted. Check before trying again.'),rid,a))
                self._save_floor(rid,job.floor)
        requested='' if manual else seat['model']
        actual=''
        proof='external' if manual else 'unverified'
        def report(ident,source):
            nonlocal actual,proof
            if source not in ('reported','configured'):
                raise RuntimeError('模型回执无法验证。')
            actual,proof=model_id(ident),source
        if manual:
            sid=None
            answer=self.bridge.reply(rid,a,prompt,job.cancel,timeout=300 if isinstance(job,Discussion) else 120)
        else:
            folder=self.root/'work'/rid/a
            folder.mkdir(parents=True,exist_ok=True,mode=0o700)
            sid,answer=self.ask(a,folder,prompt,seat['sid'],src,job.cancel,
                                model=requested or None,report=report,
                                **({"session_name":label} if label else {}))
            if requested and not actual:
                raise RuntimeError('客户端未确认指定模型，本条答复未发布。')
            sid=as_uuid(sid)
            if (seat['sid'] and seat['sid']!=sid) or sid==src:
                raise RuntimeError('会话身份不匹配，未接纳答复。')
        answer=text(answer,100000)
        with self.guard, self.db as d:
            if job.cancel.is_set():
                raise RuntimeError('已停止。')
            previous=[r[0] for r in d.execute(
                "SELECT body FROM msgs WHERE room=? AND id>? AND speaker<>'human' ORDER BY id",(rid,job.start))]
            public_phase=phase
            assessment=None
            unread=job.last_comment>cursor
            refresh=False
            if isinstance(job,Discussion) and phase=='chair':
                if a!=job.chair:
                    raise RuntimeError('主持人身份不匹配。')
                if unread:
                    # A private assessment prepared before the user spoke must
                    # never become the group's conclusion or next question.
                    refresh=True
                else:
                    assessment=job.decide(answer)
                    _,_,public_phase,answer=assessment
            reason='主持人收到新补充' if refresh else '' if assessment else pass_reason(answer,previous,job.language)
            last=cursor if reason else self._add(rid,a,answer,public_phase)
            if not reason:
                d.execute('UPDATE msgs SET requested_model=?,model_id=?,model_source=? WHERE id=?',
                          (requested,actual,proof,last))
            # The response is stored after any comments that arrived during
            # generation. Those comments were not in this member's prompt.
            through=cursor if unread else last
            d.execute("""UPDATE seats SET sid=?,through=?,err='',last_model=?,last_source=?,last_requested=?
                         WHERE room=? AND agent=?""",(sid,through,actual,proof,requested,rid,a))
            job.record(a,'passed' if reason else 'answered',reason)
            job.floor['history'][-1].update(model=actual,source=proof,requested=requested)
            if assessment:
                job.commit(assessment)
            elif isinstance(job,Discussion) and not reason:
                job.total.add(a)
            self._save_floor(rid,job.floor)
            if refresh:
                job.repair=False
                return 'refresh'
            return not reason

    def _attempt(self,rid,job,a,phase,position):
        """Return published, skipped or retry. Only malformed chair data is retried."""
        try:
            result=self._speak(rid,a,job,phase,position)
            if result=='refresh':
                return 'retry'
            return 'published' if result else 'skipped'
        except Exception as exc:
            with self.guard,self.db as d:
                problem=str(exc)[:170] if isinstance(exc,RuntimeError) else ('未能确认会话或答复，请检查本机程序及登录。' if job.language=='zh' else 'Could not confirm the session or reply. Check your local client and sign-in.')
                problem=localized_error(problem,job.language)
                st='failed'
                retry=False
                if job.halt or job.cancel.is_set():
                    st='stopped' if job.halt else 'skipped'
                    problem=''
                elif isinstance(exc,InvalidChairReply) and phase=='chair' and not job.repaired:
                    job.repair=job.repaired=retry=True
                    problem=''
                job.record(a,st)
                d.execute('UPDATE seats SET err=? WHERE room=? AND agent=?',(problem,rid,a))
                self._save_floor(rid,job.floor)
                return 'retry' if retry else 'skipped'

    def _discussion(self,rid,job):
        order=job.order
        for cycle in range(1,CHECKPOINTS+1):
            phase='open' if cycle==1 else 'debate'
            with self.guard:
                if job.halt:
                    return
                job.floor['cycle']=cycle
                job.schedule(phase,order)
            published=0
            for a in order:
                if job.halt:
                    return
                if self._attempt(rid,job,a,phase,published)=='published':
                    published+=1
            with self.guard:
                if job.halt:
                    return
                if not job.total:
                    job.stop_reason=('没有收到有效发言，未形成结论' if job.language=='zh' else 'No usable replies. No conclusion was reached')
                    return
                if cycle==CHECKPOINTS:
                    job.force='已到最后一次判断'
                elif published==0:
                    job.force='追问没有获得新的有效信息，请总结已有依据及尚缺的信息'
                job.schedule('chair',[job.chair])
                job.prepared=None
                job.repair=False
            while not job.halt:
                if job.floor['calls']>=MAX_CALLS:
                    job.floor['outcome']='limit'
                    job.stop_reason=('已达请求上限，最新发言已保留，尚无最终结论' if job.language=='zh' else 'Request limit reached. Last message saved without a conclusion')
                    return
                if job.floor['calls']>=MAX_CALLS-2:
                    job.force='已到最后一次判断'
                attempt=self._attempt(rid,job,job.chair,'chair',0)
                if attempt!='retry':
                    break
            if job.halt:
                return
            if not job.prepared:
                job.stop_reason=('主持人未能完成判断，已保留各方原话' if job.language=='zh' else 'Chair unavailable. Replies have been kept')
                return
            if job.floor['outcome']:
                return
            order=job.prepared['speakers']

    def _run(self,rid,job):
        failed=True
        try:
            if isinstance(job,Discussion):
                self._discussion(rid,job)
            else:
                speakers=[]
                for phase in (['reply','review'] if job.who=='cross' else ['reply']):
                    order=job.order if phase=='reply' else speakers
                    with self.guard:
                        if job.halt or (phase=='review' and len(order)<2):
                            break
                        if phase=='review':
                            job.floor['results'].update({a:'waiting' for a in order})
                    published=0
                    for a in order:
                        if job.halt:
                            break
                        if self._attempt(rid,job,a,phase,published)=='published':
                            published+=1
                            if phase=='reply':
                                speakers.append(a)
            failed=False
        finally:
            with self.guard:
                job.finish(failed)
                self.events.pop(rid,None)
                with self.db:
                    self._save_floor(rid,job.floor)
                self.bridge.finish_meeting(rid)


class Handler(BaseHTTPRequestHandler):
    def log_message(self,*args):
        pass
    def emit(self,code,value,mime='application/json'):
        if not isinstance(value,bytes):
            value=json.dumps(value,ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header('Content-Type',mime+'; charset=utf-8')
        self.send_header('Content-Length',str(len(value)))
        self.send_header('Cache-Control','no-store')
        self.send_header('X-Content-Type-Options','nosniff')
        self.send_header('Referrer-Policy','no-referrer')
        self.send_header('Content-Security-Policy',"default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'")
        self.end_headers()
        self.wfile.write(value)
    def do_GET(self):
        if self.headers.get('Host')!=self.server.addr:
            return self.emit(403,{})
        paths={'/i18n.js':('i18n.js','text/javascript'),'/':('index.html','text/html'),'/ui.js':('ui.js','text/javascript'),'/ui.css':('ui.css','text/css')}
        if self.path not in paths:
            return self.emit(404,{})
        name,mime=paths[self.path]
        self.emit(200,(HERE/name).read_bytes(),mime)
    def do_POST(self):
        srv=self.server
        if self.path=='/bridge':
            if not srv.rooms.mcp_enabled:
                return self.emit(403,{})
            if (self.headers.get('Host')!=srv.addr or self.headers.get('Origin') is not None
                or self.headers.get('Sec-Fetch-Site') is not None
                or self.headers.get('Content-Type')!='application/json'):
                return self.emit(403,{})
            try:
                size=int(self.headers.get('Content-Length','0'))
                if not 0<size<=350000:
                    raise ValueError
                req=json.loads(self.rfile.read(size))
                return self.emit(200,srv.rooms.bridge.handle(req))
            except (TypeError,ValueError):
                return self.emit(400,{})
        if (self.path!='/api' or self.headers.get('Host')!=srv.addr
            or self.headers.get('Origin')!='http://'+srv.addr
            or self.headers.get('Content-Type')!='application/json'
            or not hmac.compare_digest(self.headers.get('X-Room-Key','').encode(),srv.token.encode())):
            return self.emit(403,{'error':'Reopen the local link from the launcher.'})
        language='en'
        try:
            n = int(self.headers.get('Content-Length','0'))
            if not 0<n<=50000:
                raise ValueError('请求大小异常。')
            req=json.loads(self.rfile.read(n))
            if not isinstance(req,dict):
                raise TypeError
            language=req.get('language','en')
            if req.get('action')=='state':
                result=srv.rooms.state(req.get('room'))
            else:
                result=srv.rooms.change(req)
            self.emit(200,result)
        except ValueError as err:
            self.emit(400,{'error':localized_error(str(err)[:130],language)})
        except Exception:
            self.emit(500,{'error':'操作未完成，请检查本地配置。' if language=='zh' else 'Check your local setup and try again.'})


def publish_private(path, value):
    fd, name = tempfile.mkstemp(prefix='.launch-', dir=path.parent)
    try:
        with os.fdopen(fd,'w',encoding='ascii') as handle:
            handle.write(value)
        os.replace(name,path)
    finally:
        Path(name).unlink(missing_ok=True)


def serve(root,launch=True,*,demo=False,enable_mcp=False):
    os.umask(0o077)
    root.mkdir(mode=0o700,parents=True,exist_ok=True)
    with (root/'lock').open('a') as lock:
        try:
            fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError:
            state=root/'live.link'
            if state.is_file():
                address=state.read_text().strip()
                import re
                if re.fullmatch(r'http://127\.0\.0\.1:[0-9]{1,5}/#[A-Za-z0-9_-]{43}',address):
                    if launch:
                        webbrowser.open(address)
                    print('Brainstorm is already running.')
                    return
            print('Stop the previous Brainstorm process before starting a new one.')
            return
        server=ThreadingHTTPServer(('127.0.0.1',0),Handler)
        server.addr='127.0.0.1:'+str(server.server_port)
        server.token=secrets.token_urlsafe(32)
        server.rooms=Rooms(root,demo=demo,enable_mcp=enable_mcp)
        url='http://'+server.addr+'/#'+server.token
        if server.rooms.mcp_enabled:
            publish_private(root/'live.port',str(server.server_port))
        else:
            (root/'live.port').unlink(missing_ok=True)
        publish_private(root/'live.link',url)
        print('Brainstorm is running on this Mac. Press Ctrl+C to stop.', flush=True)
        if not launch or not webbrowser.open(url):
            print('Private, single-user URL. Do not share it.\n'+url,flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
        finally:
            with server.rooms.guard:
                for job in server.rooms.events.values():
                    job.interrupt()
            for name in ('live.port','live.link'):
                (root/name).unlink(missing_ok=True)
            end=time.monotonic()+4
            while server.rooms.events and time.monotonic()<end:
                time.sleep(0.1)
            server.server_close()
            if not server.rooms.events:
                server.rooms.db.close()

def main():
    parser=argparse.ArgumentParser(description="Axioma Brainstorm, a local discussion room for your AI clients.")
    parser.add_argument('--no-open',action='store_true',help='Print the private local URL instead of opening a browser.')
    mode=parser.add_mutually_exclusive_group()
    mode.add_argument('--demo',action='store_true',help='Use a temporary room with scripted replies, without model clients.')
    mode.add_argument('--enable-mcp',action='store_true',help='Enable experimental original-window connections. Review MCP.md before use.')
    args=parser.parse_args()
    # Background launchers may pass down SIG_IGN. The app and the demo
    # send this process SIGINT to request an orderly shutdown.
    if args.no_open and signal.getsignal(signal.SIGINT) == signal.SIG_IGN:
        signal.signal(signal.SIGINT, signal.default_int_handler)
    if args.demo:
        with tempfile.TemporaryDirectory(prefix="brainstorm-demo-") as folder:
            serve(Path(folder),not args.no_open,demo=True)
    else:
        serve(DATA,not args.no_open,enable_mcp=args.enable_mcp)


if __name__=='__main__':
    main()
