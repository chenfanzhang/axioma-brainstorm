import Foundation

struct Endpoint: Decodable {
    let pid: Int32
    let url: URL
}

@MainActor
final class Service {
    private let home: URL
    private let code: URL
    private let inspector: URL
    private var python: URL?
    private var child: Process?
    private(set) var starting = false
    var owned: Bool { child?.isRunning == true }
    var onExit: (() -> Void)?
    private let allowed = ["/opt/homebrew/bin/python3",
                           "/Library/Frameworks/Python.framework/Versions/3.14/bin/python3",
                           "/usr/local/bin/python3",
                           "/Library/Frameworks/Python.framework/Versions/3.13/bin/python3",
                           "/Library/Frameworks/Python.framework/Versions/3.12/bin/python3",
                           "/Library/Frameworks/Python.framework/Versions/3.11/bin/python3"]
    init(home: URL = FileManager.default.homeDirectoryForCurrentUser) {
        self.home = home
        self.code = Bundle.main.resourceURL!.appendingPathComponent("engine", isDirectory:true)
        self.inspector = Bundle.main.url(forResource:"inspect_service", withExtension:"py")!
    }

    private func process(_ exec: URL, _ args: [String]) -> Process {
        let p = Process()
        p.executableURL = exec
        p.arguments = args
        p.currentDirectoryURL = code
        let user = NSUserName()
        let path = "/opt/homebrew/bin:" + home.path + "/.local/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin"
        p.environment = ["HOME":home.path, "USER":user, "LOGNAME":user, "PATH":path,
                         "TMPDIR":NSTemporaryDirectory(), "LANG":"en_US.UTF-8", "PYTHONUTF8":"1"]
        p.standardInput = FileHandle.nullDevice
        p.standardOutput = FileHandle.nullDevice
        p.standardError = FileHandle.nullDevice
        return p
    }
    // Only the short helper returns data. No key in command arguments, logs or user defaults.
    private func run(_ p: Process, capture: Bool = false) async -> (Int32, Data) {
        await withCheckedContinuation { continuation in
            DispatchQueue.global(qos: .userInitiated).async {
                do {
                    let pipe = Pipe()
                    if capture { p.standardOutput = pipe }
                    try p.run()
                    let out = capture ? pipe.fileHandleForReading.readDataToEndOfFile() : Data()
                    p.waitUntilExit()
                    continuation.resume(returning: (p.terminationStatus, out))
                } catch { continuation.resume(returning: (-1,Data())) }
            }
        }
    }
    private func findPython() async -> URL? {
        if let python { return python }
        for path in allowed where FileManager.default.isExecutableFile(atPath:path) {
            let url = URL(fileURLWithPath:path)
            let p = process(url, ["-B","-I","-c","import sys;sys.exit(sys.version_info<(3,11))"])
            if await run(p).0 == 0 { python = url; return url }
        }
        return nil
    }
    enum Failure: String, Error {
        case missing = "The bundled service is missing. Rebuild the app. / 未找到内置服务，请重新构建。"
        case runtime = "Python 3.11+ required. / 请先安装 Python 3.11 或更新版本。"
        case failed = "Close any other Community server, then retry. / 请先结束旧的社区版服务再重试。"
    }
    func connect() async throws -> URL {
        guard !starting else { throw Failure.failed }
        starting = true
        defer { starting = false }
        guard FileManager.default.isReadableFile(atPath:code.appendingPathComponent("brainstorm.py").path)
              else { throw Failure.missing }
        guard let python = await findPython() else { throw Failure.runtime }
        if !owned {
            // An existing server holds the file lock. A competing --no-open
            // exits before loading the database or opening any external window.
            let task = process(python,["-B","-E","-s","brainstorm.py","--no-open"])
            task.terminationHandler = { [weak self] p in
                Task { @MainActor in
                    guard let self, self.child === p else { return }
                    self.child = nil
                    if !self.starting { self.onExit?() }
                }
            }
            do { try task.run() } catch { throw Failure.failed }
            child = task
        }
        let (result, data) = await run(process(python, ["-B","-I",inspector.path,"connect"]),capture:true)
        guard result == 0, let target = try? JSONDecoder().decode(Endpoint.self,from:data)
            else { throw Failure.failed }
        if child?.processIdentifier != target.pid { child = nil }
        return target.url
    }

    enum Stop { case done, busy, failed }
    func stop() async -> Stop {
        if starting { return .busy }
        // Never signal a preexisting service. A read-only attachment to one is fine.
        guard let p = child, p.isRunning, let python else { return .done }
        let pid = String(p.processIdentifier)
        let checked = await run(process(python,["-B","-I",inspector.path,"idle",pid])).0
        guard p === child, p.isRunning else { return .done }
        if checked == 2 { return .busy }
        guard checked == 0 else { return .failed }
        p.interrupt()
        for _ in 0..<80 {
            if !p.isRunning { return .done }
            try? await Task.sleep(nanoseconds:100_000_000)
        }
        return .failed
    }
}
