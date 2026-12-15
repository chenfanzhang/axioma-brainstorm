"""Start a real, temporary loopback demo. Exercise only the program's own HTTP interface."""
import json
import os
from pathlib import Path
from http.client import HTTPConnection
import subprocess
import signal
import sys
import tempfile
import time
from urllib.parse import urlsplit
import uuid

ROOT = Path(__file__).resolve().parents[1]


def run():
    with tempfile.TemporaryDirectory() as home:
        env = dict(HOME=home, TMPDIR=home, PATH=os.defpath)
        with subprocess.Popen([sys.executable, "-B", "-E", "-s", "brainstorm.py", "--demo", "--no-open"],
                              cwd=ROOT, env=env, stdout=subprocess.PIPE, text=True) as proc:
            try:
                proc.stdout.readline()
                proc.stdout.readline()
                u = urlsplit(proc.stdout.readline().strip())
                assert u.scheme == "http" and u.hostname == "127.0.0.1" and u.port and u.fragment

                def post(action, expected=200, *, authenticated=True, **values):
                    h = HTTPConnection(u.hostname, u.port, timeout=5)
                    headers = {"Origin": "http://" + u.netloc, "Content-Type": "application/json"}
                    if authenticated:
                        headers["X-Room-Key"] = u.fragment
                    try:
                        h.request("POST", "/api", json.dumps(dict(action=action, **values)), headers)
                        result = h.getresponse()
                        assert result.status == expected, (action, result.status)
                        return json.loads(result.read())
                    finally:
                        h.close()

                post("state", 403, authenticated=False)
                before = post("state")
                assert before["demo"] and not before["mcpEnabled"]
                room = before["room"]
                assert all(not s["source"] and not s["sid"] for s in before["seats"].values())
                post("invite", 400, room=room, agent="claude")
                current = post("send", room=room, body="Friday release?", key=str(uuid.uuid4()))
                request_id = str(uuid.uuid4())
                for _ in range(2):
                    post("interject", room=room, discussion=current["floor"]["discussion"],
                         body="Include newcomers.", key=request_id)
                end = time.monotonic() + 35
                while current["busy"] and time.monotonic() < end:
                    time.sleep(.15)
                    current = post("state", room=room)
                assert not current["busy"] and current["floor"]["outcome"] == "resolved"
                assert [m["phase"] for m in current["msgs"]] == [
                    "free", "interject", "open", "open", "open", "followup", "debate", "conclusion"]
            finally:
                if proc.poll() is None:
                    proc.send_signal(signal.SIGINT)
                    try:
                        proc.wait(8)
                    except subprocess.TimeoutExpired:
                        proc.terminate()
                        raise
        assert not list(Path(home).rglob("meetings.db"))
        print("Demo passed. No account, session or persistent database required.")


if __name__ == "__main__":
    run()
