import SwiftUI
import AppKit

@MainActor
final class UpdateModel: ObservableObject {
    static let shared = UpdateModel()
    @Published var showSheet = false
    @Published var message = "Updates come from published GitHub releases."
    @Published var available: ReleaseUpdate?
    @Published var checking = false
    @Published var downloading = false
    @Published var installing = false
    @Published var downloaded: URL?
    @Published var lastChecked: Date?
    @Published var autoCheck: Bool { didSet { UserDefaults.standard.set(autoCheck, forKey: "checkReleaseUpdates"); schedule() } }
    @Published var autoDownload: Bool { didSet { UserDefaults.standard.set(autoDownload, forKey: "downloadReleaseUpdates") } }
    let currentVersion: String
    private let service = ReleaseService()
    private var scheduleTask: Task<Void, Never>?
    private var downloadTask: Task<Void, Never>?
    private var checksum: String?
    private var started = false

    init(currentVersion: String? = nil) {
        self.currentVersion = currentVersion ?? Bundle.main.object(forInfoDictionaryKey: "CFBundleShortVersionString") as? String ?? "0.5.3"
        autoCheck = UserDefaults.standard.object(forKey: "checkReleaseUpdates") as? Bool ?? true
        autoDownload = UserDefaults.standard.object(forKey: "downloadReleaseUpdates") as? Bool ?? true
    }
    func start() {
        guard !started else { return }; started = true
        // QA launches must not contact GitHub or download an unrelated release.
        guard !CommandLine.arguments.contains("--connection-file"), !CommandLine.arguments.contains("--ui-smoke-output") else { return }
        schedule()
    }
    private func schedule() {
        scheduleTask?.cancel()
        guard started, autoCheck, !CommandLine.arguments.contains("--connection-file"), !CommandLine.arguments.contains("--ui-smoke-output") else { return }
        scheduleTask = Task { [weak self] in
            while !Task.isCancelled {
                guard let self else { return }
                await self.check()
                do { try await Task.sleep(nanoseconds: 6 * 60 * 60 * 1_000_000_000) }
                catch { return }
            }
        }
    }
    func check() async {
        guard !checking, !downloading, !installing else { return }
        checking = true; message = "Checking GitHub releases…"
        defer { checking = false }
        do {
            let next = try await service.latest(current: currentVersion, arch: ReleaseUpdate.architecture)
            try Task.checkCancellation()
            lastChecked = Date()
            if next?.version != available?.version || next?.asset.digest != available?.asset.digest || next?.asset.size != available?.asset.size { discardDownload() }
            available = next
            if let next {
                message = downloaded == nil ? "Buildly Code \(next.version.string) is available." : "Update downloaded and checksum verified."
                if autoDownload && downloaded == nil { download() }
            } else { message = "Buildly Code \(currentVersion) is up to date." }
        } catch is CancellationError { message = "Update check cancelled." }
        catch { message = error.localizedDescription }
    }
    func download() {
        guard let update = available, !downloading, !installing else { return }
        downloading = true; message = "Downloading \(update.version.string)… You can keep working."
        downloadTask = Task {
            defer { downloading = false }
            do {
                let (file, hash) = try await service.download(update)
                if Task.isCancelled { throw CancellationError() }
                discardDownload(); downloaded = file; checksum = hash
                message = "Update downloaded and checksum verified. Install when your workspace is idle."
            } catch is CancellationError { message = "Download cancelled. You can retry later." }
            catch let error as URLError where error.code == .cancelled { message = "Download cancelled. You can retry later." }
            catch { message = error.localizedDescription }
        }
    }
    func cancelDownload() { downloadTask?.cancel() }
    private func discardDownload() {
        downloaded = nil; checksum = nil
    }
    func install(using desktop: DesktopModel) async {
        guard !installing, let file = downloaded, let hash = checksum, let update = available else { return }
        installing = true; defer { installing = false }
        do {
            // Hash again immediately before launching Installer, not just at download time.
            try await Task.detached { try ReleaseUpdate.verify(file: file, expected: hash, size: update.asset.size) }.value
            if let reason = await desktop.updateBlockReason() { message = reason; return }
            let alert = NSAlert()
            alert.messageText = "Install Buildly Code \(update.version.string)?"
            alert.informativeText = "Buildly Code will quit and open macOS Installer. Complete installation, then reopen the app. Your projects, settings, and retained agent worktrees remain in place."
            alert.addButton(withTitle: "Quit and Open Installer"); alert.addButton(withTitle: "Later")
            guard alert.runModal() == .alertFirstButtonReturn else { return }
            if let reason = await desktop.updateBlockReason() { message = reason; return }
            await desktop.stop()
            guard NSWorkspace.shared.open(file) else { throw UpdateError("Could not open macOS Installer. Reopen your repository to continue working, or retry installation.") }
            NSApplication.shared.terminate(nil)
        } catch { message = error.localizedDescription }
    }
}

struct ReleaseUpdateView: View {
    @ObservedObject var updater: UpdateModel
    @ObservedObject var desktop: DesktopModel
    var body: some View {
        VStack(alignment: .leading, spacing: 14) {
            HStack {
                Text("Buildly Code Updates").font(.title2.bold())
                Spacer()
                Button("Close") { updater.showSheet = false }.disabled(updater.installing)
            }
            Text("Installed \(updater.currentVersion) · \(ReleaseUpdate.architecture)").foregroundStyle(.secondary)
            Toggle("Check automatically at launch and every six hours", isOn: $updater.autoCheck)
            Toggle("Download new releases automatically", isOn: $updater.autoDownload)
            Text("Checks run only while Buildly Code is open. Installation always waits for your confirmation.").font(.caption).foregroundStyle(.secondary)
            Divider()
            if updater.checking || updater.downloading || updater.installing { ProgressView().controlSize(.small) }
            Text(updater.message).textSelection(.enabled).accessibilityIdentifier("updateStatus")
            if let date = updater.lastChecked { Text("Last checked: \(date.formatted())").font(.caption).foregroundStyle(.secondary) }
            if let release = updater.available {
                HStack {
                    Text("Version \(release.version.string)").font(.headline)
                    Spacer()
                    Link("View GitHub release", destination: release.page)
                }
                ScrollView { Text(release.notes).frame(maxWidth: .infinity, alignment: .leading).textSelection(.enabled) }.frame(maxHeight: 180)
            }
            HStack {
                Button("Check Now") { Task { await updater.check() } }.disabled(updater.checking || updater.downloading || updater.installing)
                if updater.downloading { Button("Cancel Download") { updater.cancelDownload() } }
                else if updater.available != nil && updater.downloaded == nil {
                    Button("Download Update") { updater.download() }.disabled(updater.checking || updater.installing)
                }
                if updater.downloaded != nil {
                    Button("Install Update…") { Task { await updater.install(using: desktop) } }
                        .buttonStyle(.borderedProminent).disabled(desktop.activeRun || desktop.launching || updater.installing)
                }
            }
            if desktop.activeRun { Text("Finish or cancel the active agent task before installing.").font(.caption).foregroundStyle(.orange) }
            Text("Source: github.com/\(ReleaseUpdate.repository)").font(.caption).foregroundStyle(.secondary)
        }.padding(24).frame(width: 570).background(Color(nsColor: .windowBackgroundColor))
    }
}
