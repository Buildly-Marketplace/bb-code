import AppKit
import WebKit

// Opt-in release-binary QA. It observes the real WKWebView and opens Settings;
// it never approves tools, submits a task, or exports the session token.
@MainActor
enum NativeSmoke {
    static var started = false
    // Live OAuth QA requires browser consent. Report counts only.
    private static func checkLabs(_ web: WKWebView, output: URL) async throws {
        func waitFor(_ condition: String, _ stage: String, seconds: Int = 25) async throws {
            for _ in 0..<(seconds * 2) {
                if try await web.evaluateJavaScript("Boolean(" + condition + ")") as? Bool == true { return }
                try await Task.sleep(nanoseconds: 500_000_000)
            }
            throw NSError(domain: "NativeSmoke", code: 3, userInfo: [NSLocalizedDescriptionKey: "Timed out waiting for " + stage])
        }
        _ = try await web.evaluateJavaScript("document.querySelector('[title=ProductLabs]').click()")
        try await waitFor("document.querySelector('#labsDialog').open && !document.querySelector('#labsAuth').hidden", "ProductLabs")
        _ = try await web.evaluateJavaScript("document.querySelector('#labsLogin').click()")
        try await waitFor("document.querySelector('#labsLogin').textContent === 'Sign out'", "browser consent", seconds: 305)
        _ = try await web.evaluateJavaScript("document.querySelector('[data-labs-kind=products]').click()")
        try await waitFor("document.querySelector('#labsItems [data-labs-link]')", "products")
        let products = try await web.evaluateJavaScript("document.querySelectorAll('#labsItems [data-labs-link]').length") as? Int ?? 0
        _ = try await web.evaluateJavaScript("document.querySelector('#labsItems [data-labs-item]').click(); document.querySelector('[data-labs-kind=issues]').click()")
        try await waitFor("document.querySelector('#labsItems [data-labs-item]') && !document.querySelector('#labsItems [data-labs-link]')", "issues")
        let issues = try await web.evaluateJavaScript("document.querySelectorAll('#labsItems [data-labs-item]').length") as? Int ?? 0
        let report: [String: Any] = ["nativeWebKit": true, "products": products, "issues": issues, "passed": products > 0 && issues > 0]
        try JSONSerialization.data(withJSONObject: report).write(to: output, options: .atomic)
    }

    static func inspect(_ web: WKWebView) {
        let args = CommandLine.arguments
        guard !started, let i = args.firstIndex(of: "--ui-smoke-output"), args.count > i + 1 else { return }
        started = true
        let output = URL(fileURLWithPath: args[i + 1])
        Task {
            do {
                var ready = false
                for _ in 0..<60 {
                    let value = try await web.evaluateJavaScript("Boolean(document.querySelector('#send') && !document.querySelector('#send').disabled && document.querySelector('#cwdDisplay').textContent)")
                    if value as? Bool == true { ready = true; break }
                    try await Task.sleep(nanoseconds: 500_000_000)
                }
                guard ready else { throw NSError(domain: "NativeSmoke", code: 1, userInfo: [NSLocalizedDescriptionKey: "Workspace UI did not become ready"]) }
                if args.contains("--productlabs-smoke") {
                    try await checkLabs(web, output: output)
                    return
                }
                _ = try await web.evaluateJavaScript("document.querySelector('[data-view=settings]').click()")
                var report: [String: Any] = [:]
                for _ in 0..<40 {
                    let value = try await web.evaluateJavaScript("JSON.stringify({workspace:document.querySelector('#cwdDisplay')?.textContent, composer:!!document.querySelector('#prompt'), model:document.querySelector('#settingsModel')?.value, endpoint:document.querySelector('#settingsOllamaUrl')?.value, discovery:(document.querySelector('#providerHub')||document.querySelector('#tree'))?.textContent.includes('Model discovery: pass'), title:document.title, nativeWebKit:true})")
                    if let text = value as? String, let data = text.data(using: .utf8), let parsed = try JSONSerialization.jsonObject(with: data) as? [String: Any], parsed["model"] != nil {
                        report = parsed
                        if parsed["discovery"] as? Bool == true { break }
                    }
                    try await Task.sleep(nanoseconds: 500_000_000)
                }
                guard !report.isEmpty else { throw NSError(domain: "NativeSmoke", code: 2, userInfo: [NSLocalizedDescriptionKey: "Model Settings did not render"]) }
                let image = try await web.takeSnapshot(configuration: nil)
                if let tiff = image.tiffRepresentation, let bitmap = NSBitmapImageRep(data: tiff), let png = bitmap.representation(using: .png, properties: [:]) {
                    try png.write(to: output.deletingPathExtension().appendingPathExtension("png"))
                }
                report["passed"] = report["discovery"] as? Bool == true
                try JSONSerialization.data(withJSONObject: report, options: [.prettyPrinted, .sortedKeys]).write(to: output)
            } catch {
                let data = try? JSONSerialization.data(withJSONObject: ["passed": false, "error": error.localizedDescription])
                try? data?.write(to: output)
            }
        }
    }
}
