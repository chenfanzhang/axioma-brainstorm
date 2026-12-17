import Foundation
import WebKit
import AppKit
@main
struct Smoke {
    @MainActor static func verify(_ flag:Bool, _ name:String) {
        print(flag ? "PASS "+name : "FAIL "+name)
        fflush(stdout)
        if !flag { exit(2) }
    }
    @MainActor static func runTest() async throws {
        let path=String(CommandLine.arguments[1])
        let root=URL(fileURLWithPath:path,isDirectory:true)
        verify(root.lastPathComponent == "mockHome" && root.deletingLastPathComponent().lastPathComponent.hasPrefix("community-check-"),"isolated home")
        let first=Service(home:root)
        let second=Service(home:root)
        let one=try await first.connect()
        verify(first.owned,"starts local service")
        let two=try await second.connect()
        verify(first.owned && !second.owned && one==two,"second launch reuses service")
        let foreign=await second.stop()
        verify(foreign == .done && first.owned,"secondary exit leaves owner running")
        let panel=WebPanel()
        let host=NSWindow(contentRect:NSRect(x:0,y:0,width:1110,height:760),styleMask:[.titled,.closable],backing:.buffered,defer:false)
        host.contentView=panel.view
        var failed=false
        var loaded=false
        panel.onFailure = {failed=true}
        panel.onReady = {loaded=true}
        panel.open(one)
        var ok=false
        for _ in 0..<75 {
            try await Task.sleep(nanoseconds:100_000_000)
            if failed { break }
            if loaded {
                let js="""
                location.hash === '' && !!data && data.rooms.length===1 && data.rooms[0].number===1 &&
                !data.demo && !data.mcpEnabled && data.msgs.length===0 && !document.getElementById('demoBadge').offsetWidth
                """
                let value=try? await panel.view.evaluateJavaScript(js)
                if (value as? Bool)==true {ok=true;break}
            }
        }
        verify(loaded && !failed,"WebKit loopback loaded")
        verify(ok,"authorized, numbered room without model traffic or MCP")
        for (check,name) in [
            ("window.isSecureContext && typeof crypto.randomUUID==='function'","secure context and request IDs"),
            ("document.querySelector('dialog') && typeof HTMLDialogElement.prototype.showModal==='function'","dialogs available")
        ] {
            let v=try await panel.view.evaluateJavaScript(check)
            verify((v as? Bool)==true,name)
        }
        var rejected=false
        panel.onFailure = {rejected=true}
        panel.open(URL(string:"https://example.invalid/")!)
        verify(rejected,"reject non-local launch")
        let db=root.appendingPathComponent("Library/Application Support/Axioma Brainstorm Community/meetings.db")
        func setBusy(_ busy:Bool) throws {
            let p=Process()
            p.executableURL=URL(fileURLWithPath:"/usr/bin/sqlite3")
            p.arguments=[db.path,busy ? "INSERT INTO rounds(room,payload) SELECT id,'{\"turn\":\"synthetic-test\"}' FROM rooms LIMIT 1;" : "DELETE FROM rounds WHERE json_extract(payload,'$.turn')='synthetic-test';"]
            try p.run(); p.waitUntilExit()
            verify(p.terminationStatus==0,"synthetic activity control")
        }
        try setBusy(true)
        let busy=await first.stop()
        verify(busy == .busy && first.owned,"refuse to interrupt active room")
        try setBusy(false)
        let result=await first.stop()
        verify(result == .done && !first.owned,"owner quits cleanly")
        let d=root.appendingPathComponent("Library/Application Support/Axioma Brainstorm Community")
        verify(!FileManager.default.fileExists(atPath:d.appendingPathComponent("live.link").path),"clean runtime files")
        exit(0)
    }
    @MainActor static func main() {
        let app=NSApplication.shared
        app.setActivationPolicy(.prohibited)
        Task { @MainActor in
            do { try await runTest() }
            catch { print("FAIL",String(describing:type(of:error))); exit(3) }
        }
        app.run()
    }
}
