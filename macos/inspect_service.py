"""Verify a local Brainstorm listener before connecting. Only the app reads the private pipe."""
import fcntl
import http.client
import json
import os
from pathlib import Path
import re
import sqlite3
import stat
import subprocess
import sys
import time
from contextlib import closing

def check(ok):
    if not ok:
        raise ValueError("verification failed")

def read_private(path):
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK),'rb') as f:
        attrs = os.fstat(f.fileno())
        check(stat.S_ISREG(attrs.st_mode) and attrs.st_uid == os.getuid())
        check(attrs.st_mode & 0o077 == 0 and 0 < attrs.st_size < 180)
        return f.read(180).decode("ascii").strip()

def local_url(root):
    url = read_private(root/'live.link')
    match = re.fullmatch(r'http://127\.0\.0\.1:([1-9][0-9]{0,4})/#[A-Za-z0-9_-]{43}',url)
    check(match and 1024 <= int(match[1]) <= 65535)
    return int(match[1]),url

def lsof(*args):
    return subprocess.check_output(['/usr/sbin/lsof','-nP',*args], timeout=2,
                                   stderr=subprocess.DEVNULL, text=True).splitlines()

def verify(root, code, expected=0):
    with os.fdopen(os.open(root/'lock',os.O_RDONLY|os.O_NOFOLLOW),'rb') as lock:
        try:
            fcntl.flock(lock,fcntl.LOCK_SH|fcntl.LOCK_NB)
        except BlockingIOError:
            pass
        else:
            raise ValueError("unlocked")
        port,url=local_url(root)
        ids=lsof('-t','-iTCP:'+str(port),'-sTCP:LISTEN')
        check(len(ids)==1 and ids[0].isdigit())
        pid=int(ids[0])
        check(not expected or pid==expected)
        meta=lsof('-a','-p',str(pid),'-d','cwd','-Fucn')
        check('u'+str(os.getuid()) in meta and 'n'+str(code.resolve()) in meta)
        check(any(x.lower().startswith('cpython') for x in meta))
        check(str(pid) in lsof('-a','-p',str(pid),'-t',str(root/'lock')))
        with closing(http.client.HTTPConnection('127.0.0.1',port,timeout=1.5)) as conn:
            conn.request('GET','/')
            response=conn.getresponse()
            check(response.status==200 and response.read(512*1024)==(code/'index.html').read_bytes())
        check(local_url(root)==(port,url))
        return pid,url

def idle(root):
    # Read only counts, including other rooms, without bringing any chats into the wrapper.
    with closing(sqlite3.connect((root/'meetings.db').as_uri()+'?mode=ro',uri=True,timeout=1)) as db:
        db.execute('PRAGMA query_only=1')
        db.execute('BEGIN')
        for (payload,) in db.execute("SELECT payload FROM rounds"):
            if json.loads(payload).get("turn"):
                return False
        return True

def main():
    # Never display a link on a terminal or save it to a file or system log.
    root=Path.home()/'Library/Application Support/Axioma Brainstorm Community'
    code=Path.cwd()
    action=sys.argv[1]
    if action=='connect':
        check(stat.S_ISFIFO(os.fstat(sys.stdout.fileno()).st_mode))
        end=time.monotonic()+8
        while True:
            try:
                pid,url=verify(root,code)
                print(json.dumps({'pid':pid,'url':url}),flush=True)
                return 0
            except Exception:
                if time.monotonic()>=end:
                    return 1
                time.sleep(.16)
    if action=='idle':
        verify(root,code,int(sys.argv[2]))
        return 0 if idle(root) else 2
    return 1

if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception:
        sys.exit(1)
