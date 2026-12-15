import XCTest
import CryptoKit
@testable import BuildlyCode

final class ReleaseUpdateTests: XCTestCase {
    func release(tag: String = "v0.6.0", arch: String = "arm64", digest: String? = "sha256:" + String(repeating: "a", count: 64), checksum: Bool = false) -> GitHubRelease {
        let version = tag.hasPrefix("v") ? String(tag.dropFirst()) : tag
        let name = "buildly-code-\(version)-\(arch).pkg"
        var assets = [GitHubAsset(name: name, browser_download_url: "https://github.com/\(ReleaseUpdate.repository)/releases/download/\(tag)/\(name)", size: 100, digest: digest, state: "uploaded")]
        if checksum { assets.append(GitHubAsset(name: name + ".sha256", browser_download_url: assets[0].browser_download_url + ".sha256", size: 100, digest: nil, state: "uploaded")) }
        return GitHubRelease(tag_name: tag, body: "Changes", draft: false, prerelease: false, assets: assets)
    }
    func testCanonicalFeed() throws {
        let expectedURL = "https://api.github.com/repos/Buildly-Marketplace/bcode/releases/latest"
        let release = release(tag: "v0.8.1", arch: "arm64")
        let currentVersion = "0.8.0"
        let arch = "arm64"

        let selectedVersion = try ReleaseUpdate.select(release, current: currentVersion, arch: arch)?.version.string

        XCTAssertEqual(ReleaseUpdate.apiURL.absoluteString, expectedURL)
        XCTAssertEqual(selectedVersion, "0.8.1")
        let name = "buildly-code-0.8.1-arm64.pkg"
        XCTAssertFalse(ReleaseUpdate.validAssetURL(
            "https://github.com/Buildly-Marketplace/bb-code/releases/download/v0.8.1/\(name)",
            tag: "v0.8.1", name: name))
    }

    func testNumericVersionsNoDowngradeOrPrerelease() throws {
        XCTAssertTrue(ReleaseVersion("0.10.0")! > ReleaseVersion("0.9.0")!)
        for invalid in ["0.5", "0.5.0-beta", "0.5.0+build", "01.5.0", "0.5.-1", "0.5.0/evil", "999999999999999999999.0.0"] { XCTAssertNil(ReleaseVersion(invalid)) }
        XCTAssertNil(try ReleaseUpdate.select(release(), current: "0.6.0", arch: "arm64"))
        XCTAssertNil(try ReleaseUpdate.select(release(), current: "0.7.0", arch: "arm64"))
        let pre = GitHubRelease(tag_name: "v0.7.0", body: nil, draft: false, prerelease: true, assets: [])
        XCTAssertNil(try ReleaseUpdate.select(pre, current: "0.5.0", arch: "arm64"))
    }
    func testAssetArchitectureAndChecksumRequirements() throws {
        XCTAssertEqual(try ReleaseUpdate.select(release(), current: "0.5.0", arch: "arm64")?.version.string, "0.6.0")
        XCTAssertThrowsError(try ReleaseUpdate.select(release(), current: "0.5.0", arch: "x86_64"))
        XCTAssertThrowsError(try ReleaseUpdate.select(release(digest: nil), current: "0.5.0", arch: "arm64"))
        XCTAssertNotNil(try ReleaseUpdate.select(release(digest: nil, checksum: true), current: "0.5.0", arch: "arm64")?.checksum)
        XCTAssertThrowsError(try ReleaseUpdate.select(release(digest: "sha256:bad"), current: "0.5.0", arch: "arm64"))
    }
    func testRejectUntrustedAssetURLsAndRedirects() {
        let suffix = "/\(ReleaseUpdate.repository)/releases/download/v0.6.0/test.pkg"
        XCTAssertTrue(ReleaseUpdate.validAssetURL("https://github.com" + suffix, tag: "v0.6.0", name: "test.pkg"))
        for url in ["http://github.com" + suffix, "https://github.com.evil.test" + suffix, "https://user@github.com" + suffix,
                    "https://github.com" + suffix + "?x=1", "https://github.com/other/repo/releases/download/v0.6.0/test.pkg"] {
            XCTAssertFalse(ReleaseUpdate.validAssetURL(url, tag: "v0.6.0", name: "test.pkg"))
        }
        XCTAssertFalse(UpdateNetworkPolicy.allowed(URL(string: "http://github.com/a")))
        XCTAssertFalse(UpdateNetworkPolicy.allowed(URL(string: "https://evil.test/a")))
        XCTAssertTrue(UpdateNetworkPolicy.allowed(URL(string: "https://release-assets.githubusercontent.com/a?signature=fixture")))
    }
    func testChecksumParsingAndTamperedInstaller() throws {
        let content = Data("package fixture".utf8)
        let digest = SHA256.hash(data: content).map { String(format: "%02x", $0) }.joined()
        XCTAssertEqual(try ReleaseUpdate.parseChecksum(Data("\(digest)  /old/build/test.pkg\n".utf8), name: "test.pkg"), digest)
        XCTAssertThrowsError(try ReleaseUpdate.parseChecksum(Data("\(digest)  other.pkg".utf8), name: "test.pkg"))
        XCTAssertThrowsError(try ReleaseUpdate.parseChecksum(Data("\(digest)\n\(digest)".utf8), name: "test.pkg"))
        let file = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        defer { try? FileManager.default.removeItem(at: file) }
        try content.write(to: file)
        XCTAssertNoThrow(try ReleaseUpdate.verify(file: file, expected: digest, size: Int64(content.count)))
        XCTAssertThrowsError(try ReleaseUpdate.verify(file: file, expected: digest, size: 1))
        try Data("tampered fixture".utf8).write(to: file)
        XCTAssertThrowsError(try ReleaseUpdate.verify(file: file, expected: digest, size: 16))
    }
    func testGitHubDecoding() throws {
        let raw = Data("""
        {"tag_name":"v0.6.0","draft":false,"prerelease":false,"body":"Notes","assets":[]}
        """.utf8)
        XCTAssertEqual(try JSONDecoder().decode(GitHubRelease.self, from: raw).tag_name, "v0.6.0")
    }
}
