import AppKit
import WebKit

@MainActor
final class CommunityApp: NSObject, NSApplicationDelegate, NSWindowDelegate {
    let panel = WebPanel()
    let service = Service()
    let window = NSWindow(contentRect:NSRect(x:0,y:0,width:1210,height:810),
                            styleMask:[.titled,.closable,.miniaturizable,.resizable],
                            backing:.buffered,defer:false)
    private var reconnecting=false
    private var quitting=false
    private var failed=false
    private var titleObservation: NSKeyValueObservation?
    func applicationDidFinishLaunching(_ notification:Notification) {
        menu()
        window.title = "Brainstorm"
        window.isReleasedWhenClosed = false
        window.isRestorable = false
        window.delegate = self
        window.minSize = NSSize(width:490,height:510)
        window.backgroundColor = NSColor(calibratedRed:0.966,green:0.976,blue:0.970,alpha:1)
        window.contentView = panel.view
        if let screen = NSScreen.main {
            window.setContentSize(NSSize(width:min(1280,screen.visibleFrame.width-46),
                                         height:min(860,screen.visibleFrame.height-78)))
        }
        window.center()
        window.setFrameAutosaveName("CommunityWindow")
        titleObservation = panel.view.observe(\.title, options:[.new]) { [weak self] _,value in
            let t=value.newValue ?? nil
            Task { @MainActor in
                guard let self = self else { return }
                if let t, t.hasPrefix("Brainstorm-") { self.window.title = t }
                else if t?.hasPrefix("已断开") == true || t?.hasPrefix("Disconnected") == true { self.window.title = "Brainstorm · Disconnected" }
            }
        }
        service.onExit = { [weak self] in
            guard let self, !self.quitting else { return }
            self.window.title = "Brainstorm · Stopped"
            self.failed = true
        }
        panel.onReady = { [weak self] in self?.failed = false }
        panel.onFailure = { [weak self] in self?.reportError("Could not load the local UI.") }
        show()
        reconnect()
    }
    @objc func show() {
        if window.isMiniaturized { window.deminiaturize(nil) }
        window.makeKeyAndOrderFront(nil)
        NSApp.activate(ignoringOtherApps:true)
        if failed && !reconnecting && window.attachedSheet == nil { reconnect() }
    }
    func applicationShouldHandleReopen(_ sender:NSApplication,hasVisibleWindows flag:Bool)->Bool {
        show()
        return false
    }
    func windowShouldClose(_ sender:NSWindow)->Bool {
        if sender.attachedSheet == nil { sender.orderOut(nil) }
        return false
    }
    @objc func reconnect() {
        guard !quitting && !reconnecting else { return }
        reconnecting = true
        failed = false
        window.title = "Brainstorm · Connecting"
        Task {
            defer { reconnecting = false }
            do { let url=try await service.connect(); panel.open(url) }
            catch { reportError((error as? Service.Failure)?.rawValue ?? "Service unavailable.") }
        }
    }
    func reportError(_ message:String) {
        guard !quitting, !failed else { return }
        failed = true
        window.title = "Brainstorm · Disconnected"
        guard window.isVisible, window.attachedSheet == nil else { return }
        let a=NSAlert()
        a.messageText="Cannot open Brainstorm"
        a.informativeText=message
        a.addButton(withTitle:"Retry")
        a.addButton(withTitle:"Cancel")
        a.beginSheetModal(for:window) { [weak self] choice in
            if choice == .alertFirstButtonReturn { self?.reconnect() }
        }
    }
    @objc func reloadPage() {
        guard !quitting && !reconnecting && window.attachedSheet == nil else { return }
        let a=NSAlert()
        a.messageText="Reconnect to Brainstorm?"
        a.informativeText="Unsent drafts will be cleared. Current discussion messages will not be resent."
        a.addButton(withTitle:"Cancel")
        a.addButton(withTitle:"Reconnect")
        a.beginSheetModal(for:window) { [weak self] choice in
            if choice == .alertSecondButtonReturn { self?.reconnect() }
        }
    }
    func applicationShouldTerminate(_ sender:NSApplication)->NSApplication.TerminateReply {
        guard !quitting, !reconnecting, window.attachedSheet == nil else { return .terminateCancel }
        guard service.owned else { return .terminateNow }
        quitting = true
        Task {
            let result=await service.stop()
            if result == .done {
                quitting = false
                sender.terminate(nil)
                return
            }
            quitting = false
            show()
            let a=NSAlert()
            a.messageText = "Brainstorm is still running"
            a.informativeText = result == .busy ?
                "A discussion is active. Stop it first, or close the window to hide it." :
                "Could not safely stop the local service. Please try again."
            a.beginSheetModal(for:window) { _ in }
        }
        // Let the ordinary run loop handle our asynchronous service checks.
        // AppKit's terminateLater modal loop can starve MainActor continuations.
        return .terminateCancel
    }
    func menu() {
        let bar=NSMenu()
        func submenu(_ title:String)->NSMenu {
            let item=NSMenuItem()
            bar.addItem(item)
            let m=NSMenu(title:title)
            item.submenu=m
            return m
        }
        let app=submenu("Brainstorm")
        app.addItem(withTitle:"About Brainstorm",action:#selector(NSApplication.orderFrontStandardAboutPanel(_:)),keyEquivalent:"")
        app.addItem(.separator())
        app.addItem(withTitle:"Hide Brainstorm",action:#selector(NSApplication.hide(_:)),keyEquivalent:"h")
        app.addItem(withTitle:"Quit Brainstorm",action:#selector(NSApplication.terminate(_:)),keyEquivalent:"q")
        let edit=submenu("Edit")
        for (title,act,key) in [("Undo","undo:","z"),("Redo","redo:","Z"),("Cut","cut:","x"),
                                ("Copy","copy:","c"),("Paste","paste:","v"),("Select All","selectAll:","a")] {
            edit.addItem(withTitle:title,action:Selector(act),keyEquivalent:key)
        }
        let win=submenu("Window")
        win.addItem(withTitle:"Show Brainstorm",action:#selector(show),keyEquivalent:"1").target=self
        win.addItem(withTitle:"Hide Window",action:#selector(NSWindow.performClose(_:)),keyEquivalent:"w")
        win.addItem(withTitle:"Minimize",action:#selector(NSWindow.performMiniaturize(_:)),keyEquivalent:"m")
        win.addItem(withTitle:"Zoom",action:#selector(NSWindow.performZoom(_:)),keyEquivalent:"")
        win.addItem(.separator())
        win.addItem(withTitle:"Reconnect",action:#selector(reloadPage),keyEquivalent:"r").target=self
        NSApp.windowsMenu=win
        NSApp.mainMenu=bar
    }
}
@main
struct Boot {
    @MainActor static func main() {
        let app=NSApplication.shared
        let controller=CommunityApp()
        app.setActivationPolicy(.regular)
        app.delegate=controller
        withExtendedLifetime(controller) { app.run() }
    }
}
