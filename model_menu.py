"""Discover model IDs independently of the chat logs or any active room."""
import importlib
import re
import threading
import time
from moderation import AGENTS

_ID=re.compile(r'[A-Za-z0-9][A-Za-z0-9._/+:@()\[\]-]{0,126}')

def model_id(value):
    if not isinstance(value,str) or not _ID.fullmatch(value):
        raise ValueError('Invalid model ID. Refresh the list.')
    return value


class Menus:
    """Only choices advertised by the corresponding local client are accepted."""
    def __init__(self, root, binary, read=None):
        self.root=root
        self.binary=binary
        self.read=read or self._read
        self.locks={a:threading.Lock() for a in AGENTS}
        self.cache={}

    def _read(self,a):
        exe=self.binary(a)
        if not exe:
            raise ValueError('Could not find the '+AGENTS[a]+' CLI.')
        folder=self.root/'catalog'/a
        folder.mkdir(parents=True,exist_ok=True,mode=0o700)
        return importlib.import_module(a+'_adapter').catalog(exe,str(folder),timeout=18)

    def get(self,a,refresh=False):
        if not isinstance(a,str) or a not in AGENTS:
            raise ValueError('Unknown participant.')
        with self.locks[a]:
            last,data=self.cache.get(a,(-1000,None))
            if data is not None and time.monotonic()-last < (2 if refresh else 600):
                return data
            try:
                raw=self.read(a)
                unique={}
                for row in raw['options']:
                    try:
                        ident=model_id(row['id'])
                    except ValueError:
                        continue
                    label=' '.join(str(row.get('label') or ident).split())[:100]
                    unique[ident]=dict(id=ident,label=label)
                if not unique:
                    raise ValueError
                default=raw.get('default')
                data=dict(options=list(unique.values()),
                          default=default if isinstance(default,str) and _ID.fullmatch(default) else '')
                if raw.get('note'):
                    data['note']=str(raw['note'])[:160]
            except Exception:
                self.cache.pop(a,None)
                raise ValueError('Could not load '+AGENTS[a]+' models. Check your CLI sign-in and refresh.') from None
            self.cache[a]=(time.monotonic(),data)
            return data

    def check(self,a,wanted):
        if not isinstance(a,str) or a not in AGENTS:
            raise ValueError('Unknown participant.')
        if wanted=='':
            return
        model_id(wanted)
        if wanted not in {x['id'] for x in self.get(a)['options']}:
            raise ValueError('The selected model is unavailable. Choose a listed model.')


def migrate(d):
    # Existing messages have no model evidence. Do not infer it from current settings.
    for table,fields in (('seats',('model','last_model','last_source','last_requested')),
                         ('msgs',('requested_model','model_id','model_source'))):
        columns={r[1] for r in d.execute('PRAGMA table_info('+table+')')}
        for field in fields:
            if field not in columns:
                d.execute(f"ALTER TABLE {table} ADD COLUMN {field} TEXT NOT NULL DEFAULT ''")
