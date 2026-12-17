import SwiftUI
import AppKit
import WebKit
import UserNotifications

struct Connection: Decodable {
    let url: URL
    let token: String
    let pid: Int32
}

@MainActor
final class DesktopModel: ObservableObject {
    static let shared = DesktopModel()
    @Published var connection: Connection?
    @Published var workspace: URL?
    @Published var message = "Choose a repository to get started."
    @Published var launching = false
    @Published var recent = UserDefaults.standard.stringArray(forKey: "recentRepositories") ?? []
    @Published var activeRun = false
    weak var webView: WKWebView?
    private var process: Process?
    private var ownerPipe: Pipe?
    private var pollTask: Task<Void, Never>?
    private var observed = Set<String>()
    private var generation = UUID()

    func createProject(existing: Bool = false) {
        guard !launching, !activeRun else { return }
        let panel = NSOpenPanel()
        panel.title = existing ? "Choose a folder to initialize" : "Choose a parent folder for your project"
        panel.prompt = existing ? "Choose Folder" : "Choose Location"
        panel.canChooseDirectories = true
        panel.canChooseFiles = false
        panel.allowsMultipleSelection = false
        guard panel.runModal() == .OK, let folder = panel.url else { return }
        let alert = NSAlert()
        alert.messageText = existing ? "Initialize Git here?" : "Name your new project"
        alert.informativeText = folder.path + "\n\nCreates a local Git repository on main. No files will be staged, committed or published."
        let name = NSTextField(frame: NSRect(x: 0, y: 0, width: 340, height: 26))
        if !existing {
            name.placeholderString = "my-project"
            alert.accessoryView = name
            alert.window.initialFirstResponder = name
        }
        alert.addButton(withTitle: existing ? "Initialize Git" : "Create Project")
        alert.addButton(withTitle: "Cancel")
        guard alert.runModal() == .alertFirstButtonReturn else { return }
        let component = name.stringValue.trimmingCharacters(in: .whitespacesAndNewlines)
        if !existing && (component.isEmpty || component.hasPrefix(".") || component.contains("/") || component.contains(":")) {
            message = "Enter a single project folder name."
            return
        }
        let target = existing ? folder : folder.appendingPathComponent(component)
        guard let executable = Bundle.main.resourceURL?.appendingPathComponent("backend/buildly-code-backend") else { return }
        let child = Process()
        let errors = Pipe()
        child.executableURL = executable
        child.arguments = ["--bcode", existing ? "--init" : "--new", "--init-only", target.path]
        child.standardError = errors
        child.standardOutput = FileHandle.nullDevice
        launching = true
        message = "Initializing local Git repository…"
        child.terminationHandler = { [weak self] task in
            let detail = String(decoding: errors.fileHandleForReading.readDataToEndOfFile(), as: UTF8.self)
            Task { @MainActor in
                guard let self else { return }
                self.launching = false
                if task.terminationStatus == 0 {
                    self.open(target)
                } else {
                    self.message = detail.split(separator: "\n").last.map(String.init) ?? "Could not initialize Git."
                    let error = NSAlert()
                    error.messageText = "Could not initialize Git"
                    error.informativeText = self.message
                    error.runModal()
                }
            }
        }
        do { try child.run() }
        catch { launching = false; message = error.localizedDescription }
    }

    func chooseRepository() {
        let panel = NSOpenPanel()
        panel.title = "Open a repository in Buildly Code"
        panel.canChooseDirectories = true
        panel.canChooseFiles = false
        panel.allowsMultipleSelection = false
        if panel.runModal() == .OK, let url = panel.url { open(url) }
    }

    func open(_ url: URL) {
        guard !launching else { return }
        if activeRun {
            let alert = NSAlert()
            alert.messageText = "Stop the current agent run?"
            alert.informativeText = "Opening another repository stops this run. Its changes remain in the worktree for review."
            alert.addButton(withTitle: "Stop and Open")
            alert.addButton(withTitle: "Cancel")
            guard alert.runModal() == .alertFirstButtonReturn else { return }
        }
        Task {
            guard await confirmDiscardDrafts() else { return }
            await launch(url)
        }
    }

    func confirmDiscardDrafts() async -> Bool {
        guard let web = webView,
              let result = try? await web.evaluateJavaScript("Boolean(window.bbIDE?.hasUnsaved())"),
              result as? Bool == true else { return true }
        let alert = NSAlert()
        alert.messageText = "Discard unsaved file edits?"
        alert.informativeText = "Save your drafts before closing or switching repositories. Agent changes remain in their separate worktrees."
        alert.addButton(withTitle: "Discard Edits")
        alert.addButton(withTitle: "Keep Editing")
        return alert.runModal() == .alertFirstButtonReturn
    }

    private func launch(_ url: URL) async {
        launching = true
        await stop()
        launching = true
        workspace = url.standardizedFileURL
        message = "Starting the bundled backend…"
        let current = UUID()
        generation = current
        observed = []
        guard let resources = Bundle.main.resourceURL else { fail("App resources are missing."); return }
        let executable = resources.appendingPathComponent("backend/buildly-code-backend")
        guard FileManager.default.isExecutableFile(atPath: executable.path) else {
            fail("The bundled backend is missing. Reinstall Buildly Code."); return
        }
        let child = Process()
        let output = Pipe()
        let input = Pipe()
        child.executableURL = executable
        child.arguments = ["--desktop", "--workspace", url.path]
        child.currentDirectoryURL = url
        var env = ProcessInfo.processInfo.environment
        // Finder does not load shell profiles. The app's tools always take precedence.
        env["PATH"] = resources.appendingPathComponent("tools").path + ":/usr/bin:/bin:/usr/sbin:/sbin:" + (env["PATH"] ?? "")
        env.removeValue(forKey: "PYTHONPATH")
        env.removeValue(forKey: "PYTHONHOME")
        child.environment = env
        child.standardOutput = output
        child.standardInput = input
        let logs = FileManager.default.homeDirectoryForCurrentUser.appendingPathComponent("Library/Logs/Buildly Code")
        do {
            try FileManager.default.createDirectory(at: logs, withIntermediateDirectories: true)
            let log = logs.appendingPathComponent("desktop-backend.log")
            FileManager.default.createFile(atPath: log.path, contents: nil, attributes: [.posixPermissions: 0o600])
            child.standardError = try FileHandle(forWritingTo: log)
            child.terminationHandler = { [weak self] child in
                Task { @MainActor in
                    guard let self, self.generation == current else { return }
                    self.connection = nil
                    self.launching = false
                    self.activeRun = false
                    self.pollTask?.cancel()
                    self.message = "Backend stopped (exit \(child.terminationStatus)). Reopen the repository to retry. Logs: \(log.path)"
                }
            }
            try child.run()
            process = child
            ownerPipe = input
            // Read readiness independently of the main UI thread.
            DispatchQueue.global(qos: .userInitiated).async { [weak self] in
                var buffer = Data()
                while true {
                    let chunk = output.fileHandleForReading.availableData
                    if chunk.isEmpty { break }
                    buffer.append(chunk)
                    if let newline = buffer.firstIndex(of: 10) {
                        let line = buffer.prefix(upTo: newline)
                        Task { @MainActor in
                            guard let self, self.generation == current else { return }
                            do {
                                let ready = try JSONDecoder().decode(Connection.self, from: line)
                                guard ready.url.host == "127.0.0.1", ready.url.scheme == "http" else { throw URLError(.badURL) }
                                self.connection = ready
                                self.launching = false
                                self.message = "Connected · Local backend · \(url.lastPathComponent)"
                                if !CommandLine.arguments.contains("--connection-file") {
                                    self.recent = [url.path] + self.recent.filter { $0 != url.path }
                                    self.recent = Array(self.recent.prefix(10))
                                    UserDefaults.standard.set(self.recent, forKey: "recentRepositories")
                                }
                                self.writeTestConnection(line)
                                self.beginPolling()
                            } catch { self.fail("Backend readiness failed: \(error.localizedDescription)") }
                        }
                        break
                    }
                    if buffer.count > 16384 { break }
                }
            }
            Task { [weak self] in
                try? await Task.sleep(nanoseconds: 30_000_000_000)
                guard let self, self.generation == current, self.launching else { return }
                await self.stop()
                self.fail("Backend startup timed out. Check Library/Logs/Buildly Code/desktop-backend.log.")
            }
        } catch { fail("Could not start backend: \(error.localizedDescription)") }
    }

    private func fail(_ text: String) { message = text; launching = false }

    func stop() async {
        generation = UUID()
        pollTask?.cancel()
        pollTask = nil
        connection = nil
        activeRun = false
        guard let child = process else { return }
        process = nil
        try? ownerPipe?.fileHandleForWriting.close()
        ownerPipe = nil
        // EOF asks the backend to cancel managed runs and finish cleanup.
        for _ in 0..<100 {
            if !child.isRunning { break }
            try? await Task.sleep(nanoseconds: 100_000_000)
        }
        if child.isRunning { child.terminate() }
        for _ in 0..<30 {
            if !child.isRunning { break }
            try? await Task.sleep(nanoseconds: 100_000_000)
        }
        if child.isRunning { kill(child.processIdentifier, SIGKILL) }
        launching = false
    }

    func updateBlockReason(session: URLSession = .shared) async -> String? {
        if launching { return "Wait for the workspace to finish opening before installing." }
        if let connection {
            var request = URLRequest(url: connection.url.appendingPathComponent("run-panel/runs"))
            request.setValue("bb_desktop=\(connection.token)", forHTTPHeaderField: "Cookie")
            request.timeoutInterval = 5
            do {
                let (data, response) = try await session.data(for: request)
                guard (response as? HTTPURLResponse)?.statusCode == 200,
                      let json = try JSONSerialization.jsonObject(with: data) as? [String: Any],
                      let runs = json["runs"] as? [[String: Any]] else { return "Cannot verify agent activity. Retry after the backend reconnects." }
                if runs.contains(where: { $0["provider"] as? String == "opencode" && !["completed", "needs_review", "failed", "cancelled"].contains($0["status"] as? String ?? "") }) {
                    return "Finish or cancel the active agent task before installing."
                }
            } catch { return "Cannot verify agent activity. Retry after the backend reconnects." }
        } else if process?.isRunning == true { return "Wait for the backend to reconnect before installing." }
        if let web = webView {
            do {
                guard let dirty = try await web.evaluateJavaScript("Boolean(window.bbIDE?.hasUnsaved())") as? Bool else { return "Cannot verify unsaved edits. Save your files and retry." }
                if dirty { return "Save your unsaved file edits before installing." }
            } catch { return "Cannot verify unsaved edits. Save your files and retry." }
        }
        return nil
    }

    func enableNotifications() {
        UNUserNotificationCenter.current().requestAuthorization(options: [.alert, .sound]) { _, _ in }
    }

    private func notify(_ title: String, body: String) {
        let content = UNMutableNotificationContent()
        content.title = title
        content.body = body
        UNUserNotificationCenter.current().add(UNNotificationRequest(identifier: UUID().uuidString, content: content, trigger: nil))
    }

    private func beginPolling() {
        pollTask?.cancel()
        pollTask = Task { [weak self] in
            var first = true
            while !Task.isCancelled {
                guard let self, let connection = self.connection else { return }
                var request = URLRequest(url: connection.url.appendingPathComponent("run-panel/runs"))
                request.setValue("bb_desktop=\(connection.token)", forHTTPHeaderField: "Cookie")
                request.timeoutInterval = 5
                if let (data, response) = try? await URLSession.shared.data(for: request),
                   (response as? HTTPURLResponse)?.statusCode == 200,
                   let json = try? JSONSerialization.jsonObject(with: data) as? [String: Any],
                   let runs = json["runs"] as? [[String: Any]] {
                    var running = false
                    for run in runs where run["provider"] as? String == "opencode" {
                        guard let id = run["id"] as? String, let status = run["status"] as? String else { continue }
                        let terminal = ["completed", "needs_review", "failed", "cancelled"].contains(status)
                        running = running || !terminal
                        let details = run["details"] as? [String: Any] ?? [:]
                        let approvals = details["permissions"] as? [[String: Any]] ?? []
                        for approval in approvals {
                            let key = id + ":" + (approval["id"] as? String ?? "approval")
                            if self.observed.insert(key).inserted && !first {
                                self.notify("Agent needs approval", body: run["label"] as? String ?? "Open Buildly Code to review the requested action.")
                            }
                        }
                        if terminal && self.observed.insert(id + ":" + status).inserted && !first {
                            self.notify("Agent run: \(status.replacingOccurrences(of: "_", with: " "))", body: run["label"] as? String ?? "Review the result in Buildly Code.")
                        }
                    }
                    self.activeRun = running
                    first = false
                }
                try? await Task.sleep(nanoseconds: 2_000_000_000)
            }
        }
    }

    private func writeTestConnection(_ data: Data) {
        // Explicit QA launch option; normal app launches never persist the token.
        let args = CommandLine.arguments
        if let index = args.firstIndex(of: "--connection-file"), args.count > index + 1 {
            let path = args[index + 1]
            FileManager.default.createFile(atPath: path, contents: data, attributes: [.posixPermissions: 0o600])
        }
    }
}

struct WorkspaceWebView: NSViewRepresentable {
    let connection: Connection
    @ObservedObject var model: DesktopModel
    func makeCoordinator() -> Coordinator { Coordinator(origin: connection.url) }
    func makeNSView(context: Context) -> WKWebView {
        let config = WKWebViewConfiguration()
        config.websiteDataStore = .nonPersistent()
        config.userContentController.add(context.coordinator, name: "preferences")
        let preferences = UserDefaults.standard.dictionary(forKey: "workspaceUIPreferences") as? [String:String] ?? [:]
        let serialized = String(data: try! JSONSerialization.data(withJSONObject: preferences), encoding: .utf8)!
        let script = """
        (() => {
            const values = \(serialized);
            window.bbPreferences = {
                getItem: key => values[key] ?? null,
                setItem: (key, value) => {
                    values[key] = String(value);
                    window.webkit.messageHandlers.preferences.postMessage({key, value:String(value)});
                }
            };
        })();
        """
        config.userContentController.addUserScript(WKUserScript(source: script, injectionTime: .atDocumentStart, forMainFrameOnly: true))
        let web = WKWebView(frame: .zero, configuration: config)
        web.navigationDelegate = context.coordinator
        web.uiDelegate = context.coordinator
        web.allowsBackForwardNavigationGestures = false
        model.webView = web
        let cookie = HTTPCookie(properties: [.name: "bb_desktop", .value: connection.token,
            .domain: "127.0.0.1", .path: "/", .version: "0", .discard: "TRUE", HTTPCookiePropertyKey("HttpOnly"): "TRUE"] )!
        config.websiteDataStore.httpCookieStore.setCookie(cookie) {
            web.load(URLRequest(url: connection.url))
        }
        return web
    }
    func updateNSView(_ view: WKWebView, context: Context) {}

    class Coordinator: NSObject, WKNavigationDelegate, WKUIDelegate, WKScriptMessageHandler {
        let origin: URL
        init(origin: URL) { self.origin = origin }
        func userContentController(_ userContentController: WKUserContentController, didReceive message: WKScriptMessage) {
            guard !CommandLine.arguments.contains("--connection-file"), message.frameInfo.isMainFrame, let url = message.frameInfo.request.url, local(url),
                  let body = message.body as? [String:String], let key = body["key"], let value = body["value"],
                  (key.hasPrefix("bb-code:ide:") || key == "bb-code:recent-workspaces"), value.utf8.count < 100_000 else { return }
            var values = UserDefaults.standard.dictionary(forKey: "workspaceUIPreferences") as? [String:String] ?? [:]
            values[key] = value
            UserDefaults.standard.set(values, forKey: "workspaceUIPreferences")
            if key == "bb-code:recent-workspaces", !CommandLine.arguments.contains("--connection-file"),
               let data = value.data(using: .utf8), let paths = try? JSONDecoder().decode([String].self, from: data) {
                DesktopModel.shared.recent = Array(paths.prefix(10))
                UserDefaults.standard.set(DesktopModel.shared.recent, forKey: "recentRepositories")
            }
        }
        func webView(_ webView: WKWebView, runJavaScriptAlertPanelWithMessage message: String,
                     initiatedByFrame frame: WKFrameInfo, completionHandler: @escaping () -> Void) {
            let alert = NSAlert(); alert.messageText = message
            alert.runModal(); completionHandler()
        }
        func webView(_ webView: WKWebView, runJavaScriptBeforeUnloadConfirmPanelWithMessage message: String,
                     initiatedByFrame frame: WKFrameInfo, completionHandler: @escaping (Bool) -> Void) {
            let alert = NSAlert(); alert.messageText = "Leave this workspace and discard unsaved edits?"
            alert.addButton(withTitle: "Discard Edits"); alert.addButton(withTitle: "Keep Editing")
            completionHandler(alert.runModal() == .alertFirstButtonReturn)
        }
        func local(_ url: URL) -> Bool { url.scheme == origin.scheme && url.host == origin.host && url.port == origin.port }
        func webView(_ webView: WKWebView, didFinish navigation: WKNavigation!) {
            NativeSmoke.inspect(webView)
        }
        func webView(_ webView: WKWebView, decidePolicyFor navigationAction: WKNavigationAction,
                     decisionHandler: @escaping (WKNavigationActionPolicy) -> Void) {
            guard let url = navigationAction.request.url else { decisionHandler(.cancel); return }
            if local(url) { decisionHandler(.allow) }
            else {
                if navigationAction.navigationType == .linkActivated && ["https", "http", "vscode"].contains(url.scheme ?? "") { NSWorkspace.shared.open(url) }
                decisionHandler(.cancel)
            }
        }
        func webView(_ webView: WKWebView, createWebViewWith configuration: WKWebViewConfiguration,
                     for navigationAction: WKNavigationAction, windowFeatures: WKWindowFeatures) -> WKWebView? {
            if let url = navigationAction.request.url {
                if local(url) { webView.load(URLRequest(url: url)) }
                else if ["https", "http", "vscode"].contains(url.scheme ?? "") { NSWorkspace.shared.open(url) }
            }
            return nil
        }
        func webView(_ webView: WKWebView, runJavaScriptConfirmPanelWithMessage message: String,
                     initiatedByFrame frame: WKFrameInfo, completionHandler: @escaping (Bool) -> Void) {
            let alert = NSAlert(); alert.messageText = message
            alert.addButton(withTitle: "OK"); alert.addButton(withTitle: "Cancel")
            completionHandler(alert.runModal() == .alertFirstButtonReturn)
        }
    }
}

final class AppDelegate: NSObject, NSApplicationDelegate {
    func application(_ sender: NSApplication, open urls: [URL]) {
        Task { @MainActor in
            guard let url = urls.first, url.isFileURL,
                  (try? url.resourceValues(forKeys: [.isDirectoryKey]).isDirectory) == true else { return }
            DesktopModel.shared.open(url)
        }
    }
    func applicationShouldTerminate(_ sender: NSApplication) -> NSApplication.TerminateReply {
        Task { @MainActor in
            guard await DesktopModel.shared.confirmDiscardDrafts() else {
                sender.reply(toApplicationShouldTerminate: false); return
            }
            await DesktopModel.shared.stop()
            sender.reply(toApplicationShouldTerminate: true)
        }
        return .terminateLater
    }
    func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool { true }
}

@main
struct BuildlyCodeApp: App {
    @NSApplicationDelegateAdaptor(AppDelegate.self) var delegate
    @StateObject private var model = DesktopModel.shared
    @StateObject private var updater = UpdateModel.shared
    init() {
        if UserDefaults.standard.object(forKey: "brandingMigrationComplete") == nil {
            if let previous = UserDefaults.standard.persistentDomain(forName: "com.buildly.bb-code") {
                for key in ["recentRepositories", "workspaceUIPreferences"] where UserDefaults.standard.object(forKey: key) == nil {
                    if let value = previous[key] { UserDefaults.standard.set(value, forKey: key) }
                }
            }
            UserDefaults.standard.set(true, forKey: "brandingMigrationComplete")
            DesktopModel.shared.recent = UserDefaults.standard.stringArray(forKey: "recentRepositories") ?? []
        }
    }
    var body: some Scene {
        WindowGroup("Buildly Code") {
            VStack(spacing: 0) {
                if let connection = model.connection {
                    WorkspaceWebView(connection: connection, model: model).id(connection.url)
                } else {
                    VStack(spacing: 18) {
                        if let url = Bundle.main.url(forResource: "BusterLogo", withExtension: "png"), let image = NSImage(contentsOf: url) {
                            Image(nsImage: image).resizable().scaledToFit().frame(width: 110, height: 110)
                        }
                        Text("Buildly Code").font(.system(.largeTitle, design: .rounded, weight: .bold))
                        Text("Your repository. Your agents. Your infrastructure.").foregroundStyle(.secondary)
                        if model.launching { ProgressView() }
                        Button("New Project…") { model.createProject() }
                            .buttonStyle(.borderedProminent).disabled(model.launching)
                        Button("Initialize Git in Existing Folder…") { model.createProject(existing: true) }.disabled(model.launching)
                        Button("Open Repository…") { model.chooseRepository() }
                            .buttonStyle(.borderedProminent).disabled(model.launching)
                        ForEach(model.recent.prefix(5), id: \.self) { path in
                            Button(URL(fileURLWithPath: path).lastPathComponent) { model.open(URL(fileURLWithPath: path)) }.help(path)
                        }
                    }.frame(maxWidth: .infinity, maxHeight: .infinity)
                }
                HStack {
                    Circle().fill(model.connection == nil ? .gray : .green).frame(width: 7, height: 7)
                    Text(model.message).font(.caption).lineLimit(2).textSelection(.enabled)
                    Spacer()
                    if updater.available != nil {
                        Button(updater.downloaded == nil ? "Update available…" : "Update ready…") { updater.showSheet = true }.font(.caption)
                    }
                    if model.activeRun { Text("Agent running").font(.caption).foregroundStyle(.orange) }
                }.padding(8).background(.bar)
            }
            .frame(minWidth: 1100, minHeight: 720)
            .toolbar {
                Button { model.createProject() } label: { Label("New Project", systemImage: "plus.folder") }.disabled(model.launching || model.activeRun)
                Button { model.chooseRepository() } label: { Label("Open Repository", systemImage: "folder") }.disabled(model.launching)
                Menu("Recent") { ForEach(model.recent, id: \.self) { path in Button(path) { model.open(URL(fileURLWithPath: path)) } } }
                Button { model.webView?.evaluateJavaScript("document.querySelector('[data-view=settings]').click()") } label: { Label("Model Settings", systemImage: "slider.horizontal.3") }.disabled(model.connection == nil)
                Button { model.enableNotifications() } label: { Label("Enable Notifications", systemImage: "bell") }
            }
            .sheet(isPresented: $updater.showSheet) { ReleaseUpdateView(updater: updater, desktop: model) }
            .onAppear {
                updater.start()
                let args = CommandLine.arguments
                if model.workspace == nil, let i = args.firstIndex(of: "--workspace"), args.count > i + 1 { model.open(URL(fileURLWithPath: args[i + 1])) }
            }
        }
        .commands {
            CommandGroup(replacing: .newItem) {
                Button("New Project…") { model.createProject() }.keyboardShortcut("n").disabled(model.launching || model.activeRun)
                Button("Initialize Git in Existing Folder…") { model.createProject(existing: true) }.disabled(model.launching || model.activeRun)
                Button("Open Repository…") { model.chooseRepository() }.keyboardShortcut("o")
            }
            CommandGroup(after: .appInfo) {
                Button("Check for Updates…") { updater.showSheet = true; Task { await updater.check() } }
            }
            CommandGroup(after: .help) {
                Button("Local Network Access…") {
                    NSWorkspace.shared.open(URL(string: "x-apple.systempreferences:com.apple.preference.security?Privacy_LocalNetwork")!)
                }
            }
        }
    }
}
