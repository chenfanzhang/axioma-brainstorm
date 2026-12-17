"""Exercise the real local HTTP and stdio transports with a synthetic paired speaker."""
from concurrent.futures import ThreadPoolExecutor
from http.server import ThreadingHTTPServer
import json
from pathlib import Path
import select
import subprocess
import sys
import tempfile
import threading
import time
from unittest.mock import patch
import uuid

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import brainstorm


def check(home):
    data=home/"Library"/"Application Support"/"Axioma Brainstorm Community"
    def forbidden(*args,**kwargs):
        raise AssertionError("No real models allowed")
    rooms=brainstorm.Rooms(data,ask=forbidden,enable_mcp=True)
    rooms.bridge._POLL=.04
    rooms.bridge._PRE_MEETING=.15
    room=rooms.state()["room"]
    server=ThreadingHTTPServer(("127.0.0.1",0),brainstorm.Handler)
    server.addr="127.0.0.1:"+str(server.server_port)
    server.rooms=rooms
    server.token=uuid.uuid4().hex
    brainstorm.publish_private(data/"live.port",str(server.server_port))
    worker=threading.Thread(target=server.serve_forever,daemon=True)
    worker.start()
    try:
        ticket=rooms.change(dict(action="invite",agent="codex",room=room))["code"]
        with subprocess.Popen([sys.executable,"-B","-E","-s",str(ROOT/"bridge.py")],cwd=home,
                              env={"HOME":str(home),"TMPDIR":str(home),"PATH":""},
                              stdin=subprocess.PIPE,stdout=subprocess.PIPE,
                              text=True,bufsize=1) as proc:
            def rpc(method,**params):
                request=dict(id=uuid.uuid4().hex,jsonrpc="2.0",method=method,params=params)
                proc.stdin.write(json.dumps(request)+"\n")
                proc.stdin.flush()
                if not select.select([proc.stdout],[],[],4)[0]:
                    raise AssertionError("No stdio reply")
                frame=json.loads(proc.stdout.readline())
                assert frame["id"]==request["id"] and "error" not in frame
                return frame["result"]

            def tool(name,**arguments):
                payload=rpc("tools/call",name="brainstorm_"+name,arguments=arguments)
                assert not payload.get("isError")
                return payload["content"][0]["text"]
            try:
                rpc("initialize",protocolVersion="2025-11-25",clientInfo=dict(name="claude-synthetic"))
                assert "Joined" in tool("join",code=ticket)
                assert tool("wait").startswith("IDLE")
                for i in range(2):
                    # A paired window resumes without a second invite.
                    with ThreadPoolExecutor(max_workers=1) as pool:
                        pending=pool.submit(tool,"wait",resume=True)
                        end=time.monotonic()+2
                        while rooms.bridge.status(room,"codex")!="waiting":
                            if time.monotonic()>=end:raise AssertionError("No wait registered")
                            time.sleep(.002)
                        rooms.change(dict(action="send",room=room,who="codex",
                                          key=uuid.uuid4().hex,body=f"Example {i}"))
                        turn=json.loads(pending.result(timeout=5))
                    assert set(turn)=={"turn_id","prompt"} and f"Example {i}" in turn["prompt"]
                    tool("say",turn_id=turn["turn_id"],text=f"Test reply {i}")
                    assert tool("wait").startswith("FINISHED")
                    assert rooms.bridge.status(room,"codex")=="joined"
                    assert not rooms.state(room)["busy"]
                    assert len(rooms.state(room)["msgs"])==2*(i+1)
                assert rpc("ping")=={}
            finally:
                proc.stdin.close()
                try:proc.wait(timeout=3)
                except subprocess.TimeoutExpired:proc.terminate()
    finally:
        server.shutdown()
        server.server_close()
        worker.join(3)
        with rooms.guard:
            for job in rooms.events.values():job.interrupt()
        end=time.monotonic()+3
        while rooms.events and time.monotonic()<end:time.sleep(.01)
        if not rooms.events:rooms.db.close()


if __name__=="__main__":
    with tempfile.TemporaryDirectory() as temp, patch.object(brainstorm,"binary",return_value="synthetic"):
        check(Path(temp))
    print("Pairing passed. Idle ended, two meetings completed, one seat reused.")
