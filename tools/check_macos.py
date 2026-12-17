"""Check the optional local macOS build with an isolated HOME and no provider turns."""
from pathlib import Path
import os
import platform
import shutil
import signal
import subprocess
import sys
import tempfile

ROOT=Path(__file__).resolve().parents[1]
SRC=ROOT/"build"/"Brainstorm Community.app"/"Contents"
sys.path.insert(0,str(ROOT/"macos"))
from inspect_service import verify


def main():
    with tempfile.TemporaryDirectory(prefix="community-check-") as temp:
        base=Path(temp).resolve()
        home=base/"mockHome"
        home.mkdir()
        app=base/"Smoke.app"/"Contents"
        engine=app/"Resources"/"engine"
        binary=app/"MacOS"/"Smoke"
        binary.parent.mkdir(parents=True)
        shutil.copytree(SRC/"Resources",app/"Resources")
        plist=(SRC/"Info.plist").read_text().replace('>Brainstorm Community<','>Smoke<')
        (app/"Info.plist").write_text(plist.replace('local.axioma.BrainstormCommunity','local.axioma.CommunitySmoke'))
        for item in engine.iterdir():
            if not item.is_file() or item.read_bytes()!=(ROOT/item.name).read_bytes():
                raise ValueError("Unexpected or stale file. Rebuild before testing.")
        subprocess.run(["/usr/bin/swiftc","-swift-version","5","-target",platform.machine()+"-apple-macosx12.0",
                        "-parse-as-library","-module-cache-path",str(ROOT/"build"/"modules"),
                        "-framework","WebKit","-framework","AppKit","macos/Service.swift","macos/WebPanel.swift",
                        "tools/Smoke.swift","-o",str(binary)],cwd=ROOT,check=True)
        subprocess.run(["/usr/bin/codesign","--force","-s","-",str(app.parent)],check=True)
        data=home/"Library"/"Application Support"/"Axioma Brainstorm Community"
        try:
            subprocess.run([str(binary),str(home)],timeout=45,check=True,
                           env={"HOME":str(home),"TMPDIR":str(base),"PATH":os.defpath})
        finally:
            if (data/"live.link").exists():
                pid,_=verify(data,engine)
                os.kill(pid,signal.SIGINT)


if __name__=="__main__":
    main()
