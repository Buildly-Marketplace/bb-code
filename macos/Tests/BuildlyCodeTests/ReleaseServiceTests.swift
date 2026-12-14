import XCTest
import CryptoKit
@testable import BuildlyCode

final class ReleaseFixtureProtocol: URLProtocol {
    static var handler: ((URLRequest) throws -> (Int, Data))!
    override class func canInit(with request: URLRequest) -> Bool { true }
    override class func canonicalRequest(for request: URLRequest) -> URLRequest { request }
    override func startLoading() {
        do {
            let (status, data) = try Self.handler(request)
            let response = HTTPURLResponse(url: request.url!, statusCode: status, httpVersion: "HTTP/1.1", headerFields: ["Content-Length": String(data.count)])!
            client?.urlProtocol(self, didReceive: response, cacheStoragePolicy: .notAllowed)
            client?.urlProtocol(self, didLoad: data)
            client?.urlProtocolDidFinishLoading(self)
        } catch { client?.urlProtocol(self, didFailWithError: error) }
    }
    override func stopLoading() {}
}
final class ReleaseServiceTests: XCTestCase {
    func session() -> URLSession {
        let config = URLSessionConfiguration.ephemeral
        config.protocolClasses = [ReleaseFixtureProtocol.self]
        return URLSession(configuration: config)
    }
    func testLiveCheckFixtureAndRateLimits() async throws {
        let asset = "buildly-code-0.6.0-arm64.pkg"
        let raw: [String: Any] = ["tag_name":"v0.6.0","draft":false,"prerelease":false,"assets":[[
            "name":asset,"browser_download_url":"https://github.com/\(ReleaseUpdate.repository)/releases/download/v0.6.0/\(asset)",
            "size":100,"digest":"sha256:" + String(repeating:"a",count:64),"state":"uploaded"]]]
        let data = try JSONSerialization.data(withJSONObject: raw)
        ReleaseFixtureProtocol.handler = { request in
            XCTAssertEqual(request.url, ReleaseUpdate.apiURL)
            XCTAssertNil(request.value(forHTTPHeaderField: "Authorization"))
            return (200, data)
        }
        let service = ReleaseService(session: session())
        let release = try await service.latest(current: "0.5.0", arch: "arm64")
        XCTAssertEqual(release?.version.string, "0.6.0")
        for code in [404, 403, 429, 500] {
            ReleaseFixtureProtocol.handler = { _ in (code, Data()) }
            do { _ = try await service.latest(current: "0.5.0", arch: "arm64"); XCTFail("Accepted HTTP \(code)") }
            catch { XCTAssertFalse(error.localizedDescription.isEmpty) }
        }
        ReleaseFixtureProtocol.handler = { _ in throw URLError(.notConnectedToInternet) }
        do { _ = try await service.latest(current: "0.5.0", arch: "arm64"); XCTFail("Accepted offline request") }
        catch { XCTAssertTrue(error is URLError) }
    }
    func testDownloadedInstallerIsVerifiedAndTamperingRejected() async throws {
        let content = Data("fixture installer bytes".utf8)
        let hash = SHA256.hash(data: content).map { String(format: "%02x", $0) }.joined()
        let name = "buildly-code-0.6.0-arm64.pkg"
        let asset = GitHubAsset(name:name, browser_download_url:"https://github.com/\(ReleaseUpdate.repository)/releases/download/v0.6.0/\(name)", size:Int64(content.count), digest:"sha256:" + hash, state:"uploaded")
        let release = GitHubRelease(tag_name:"v0.6.0", body:nil, draft:false, prerelease:false, assets:[asset])
        let update = try XCTUnwrap(ReleaseUpdate.select(release,current:"0.5.0",arch:"arm64"))
        ReleaseFixtureProtocol.handler = { _ in (200,content) }
        let cache = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        let service = ReleaseService(session:session(), cacheDirectory:cache)
        let (file, actual) = try await service.download(update)
        defer { try? FileManager.default.removeItem(at:file.deletingLastPathComponent()) }
        XCTAssertEqual(actual,hash); XCTAssertEqual(try Data(contentsOf:file), content)
        ReleaseFixtureProtocol.handler = { _ in XCTFail("A verified cached installer was downloaded again"); return (500,Data()) }
        let (reused, _) = try await service.download(update); XCTAssertEqual(reused,file)
        try Data(repeating:1,count:content.count).write(to:file)
        ReleaseFixtureProtocol.handler = { _ in (200,Data(repeating:0,count:content.count)) }
        do { _ = try await service.download(update); XCTFail("Accepted a tampered download") }
        catch { XCTAssertTrue(error.localizedDescription.contains("checksum mismatch")) }
    }
    @MainActor
    func testInstallationChecksFreshAgentStateAndFailsClosed() async throws {
        let desktop = DesktopModel()
        desktop.connection = Connection(url:URL(string:"http://127.0.0.1:12345")!,token:"fixture",pid:1)
        for status in ["running","pending","cancelling",""] {
            let data = try JSONSerialization.data(withJSONObject:["runs":[["provider":"opencode","status":status]]])
            ReleaseFixtureProtocol.handler = { request in
                XCTAssertEqual(request.value(forHTTPHeaderField:"Cookie"),"bb_desktop=fixture")
                return (200,data)
            }
            let reason = await desktop.updateBlockReason(session:session())
            XCTAssertTrue(reason?.contains("active agent") == true)
        }
        ReleaseFixtureProtocol.handler = { _ in (200,Data("{\"runs\":[]}".utf8)) }
        let reason = await desktop.updateBlockReason(session:session()); XCTAssertNil(reason)
        ReleaseFixtureProtocol.handler = { _ in (500,Data()) }
        let failure = await desktop.updateBlockReason(session:session()); XCTAssertNotNil(failure)
        desktop.launching = true
        let launching = await desktop.updateBlockReason(session:session()); XCTAssertTrue(launching?.contains("finish opening") == true)
    }
}
