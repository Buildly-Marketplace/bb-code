import Foundation
import CryptoKit

struct ReleaseVersion: Comparable, Equatable {
    let parts: [Int]
    let string: String
    init?(_ value: String) {
        let version = value.hasPrefix("v") ? String(value.dropFirst()) : value
        let pieces = version.split(separator: ".", omittingEmptySubsequences: false)
        guard pieces.count == 3, pieces.allSatisfy({ !$0.isEmpty && $0.allSatisfy({ $0.isASCII && $0.isNumber }) && ($0.count == 1 || $0.first != "0") }),
              pieces.allSatisfy({ Int($0) != nil }) else { return nil }
        parts = pieces.map { Int($0)! }; string = version
    }
    static func < (lhs: Self, rhs: Self) -> Bool { lhs.parts.lexicographicallyPrecedes(rhs.parts) }
}

struct GitHubAsset: Decodable {
    let name: String
    let browser_download_url: String
    let size: Int64
    let digest: String?
    let state: String?
}
struct GitHubRelease: Decodable {
    let tag_name: String
    let body: String?
    let draft: Bool
    let prerelease: Bool
    let assets: [GitHubAsset]
}
struct ReleaseUpdate {
    static let repository = "Buildly-Marketplace/bb-code"
    static let apiURL = URL(string: "https://api.github.com/repos/\(repository)/releases/latest")!
    static let maximumSize: Int64 = 512 * 1024 * 1024
    let version: ReleaseVersion
    let notes: String
    let asset: GitHubAsset
    let checksum: GitHubAsset?
    let digest: String?
    let page: URL
    var url: URL { URL(string: asset.browser_download_url)! }

    static var architecture: String {
        #if arch(arm64)
        return "arm64"
        #else
        return "x86_64"
        #endif
    }
    static func validAssetURL(_ value: String, tag: String, name: String) -> Bool {
        guard let url = URL(string: value), url.scheme == "https", url.host == "github.com", url.port == nil,
              url.user == nil, url.password == nil, url.query == nil, url.fragment == nil else { return false }
        return url.path == "/\(repository)/releases/download/\(tag)/\(name)"
    }
    static func sha256(_ value: String?) -> String? {
        guard let value, value.count == 64, value.allSatisfy({ $0.isASCII && $0.isHexDigit }) else { return nil }
        return value.lowercased()
    }
    static func select(_ release: GitHubRelease, current: String, arch: String) throws -> ReleaseUpdate? {
        guard let installed = ReleaseVersion(current) else { throw UpdateError("The installed app version is invalid.") }
        guard !release.draft, !release.prerelease else { return nil }
        guard let version = ReleaseVersion(release.tag_name) else { throw UpdateError("The release tag must be a stable version such as v0.5.0.") }
        guard version > installed else { return nil }
        guard ["arm64", "x86_64"].contains(arch) else { throw UpdateError("Unsupported Mac architecture.") }
        let name = "buildly-code-\(version.string)-\(arch).pkg"
        guard let asset = release.assets.first(where: { $0.name == name && $0.state == "uploaded" }),
              asset.size > 0, asset.size <= maximumSize,
              validAssetURL(asset.browser_download_url, tag: release.tag_name, name: name) else {
            throw UpdateError("Release \(version.string) is published, but its \(arch) installer is not ready. Check again after the release build finishes.")
        }
        let digest = asset.digest.flatMap { $0.hasPrefix("sha256:") ? sha256(String($0.dropFirst(7))) : nil }
        let checksum = release.assets.first { $0.name == name + ".sha256" && $0.state == "uploaded" && $0.size > 0 && $0.size <= 8192 && validAssetURL($0.browser_download_url, tag: release.tag_name, name: $0.name) }
        guard digest != nil || checksum != nil else { throw UpdateError("This release has no SHA-256 checksum. Ask the publisher to attach one.") }
        return ReleaseUpdate(version: version, notes: String((release.body ?? "No release notes provided.").prefix(20000)),
                             asset: asset, checksum: checksum, digest: digest,
                             page: URL(string: "https://github.com/\(repository)/releases/tag/\(release.tag_name)")!)
    }
    static func parseChecksum(_ data: Data, name: String) throws -> String {
        guard data.count <= 8192, let text = String(data: data, encoding: .utf8) else { throw UpdateError("Invalid checksum file.") }
        let lines = text.split(whereSeparator: \.isNewline)
        guard lines.count == 1 else { throw UpdateError("Expected exactly one installer checksum.") }
        let fields = lines[0].split(maxSplits: 1, whereSeparator: \.isWhitespace)
        guard let first = fields.first, let hash = sha256(String(first)) else { throw UpdateError("Invalid SHA-256 checksum.") }
        if fields.count == 2 {
            let filename = fields[1].trimmingCharacters(in: .whitespaces).trimmingCharacters(in: CharacterSet(charactersIn: "*"))
            guard URL(fileURLWithPath: filename).lastPathComponent == name else { throw UpdateError("The checksum names a different installer.") }
        }
        return hash
    }
    static func verify(file: URL, expected: String, size: Int64) throws {
        let attributes = try FileManager.default.attributesOfItem(atPath: file.path)
        guard attributes[.type] as? FileAttributeType == .typeRegular,
              (attributes[.size] as? NSNumber)?.int64Value == size else { throw UpdateError("The downloaded installer size is incorrect.") }
        let handle = try FileHandle(forReadingFrom: file); defer { try? handle.close() }
        var hash = SHA256()
        while let data = try handle.read(upToCount: 1024 * 1024), !data.isEmpty { hash.update(data: data) }
        let actual = hash.finalize().map { String(format: "%02x", $0) }.joined()
        guard actual == expected else { throw UpdateError("Installer checksum mismatch. The download was rejected; try again.") }
    }
}
struct UpdateError: LocalizedError {
    let message: String
    init(_ message: String) { self.message = message }
    var errorDescription: String? { message }
}

final class UpdateNetworkPolicy: NSObject, URLSessionTaskDelegate, URLSessionDownloadDelegate {
    static func allowed(_ url: URL?) -> Bool {
        guard let url, url.scheme == "https", url.user == nil, url.password == nil, url.port == nil else { return false }
        return ["api.github.com", "github.com", "release-assets.githubusercontent.com", "objects.githubusercontent.com"].contains(url.host ?? "")
    }
    func urlSession(_ session: URLSession, task: URLSessionTask, willPerformHTTPRedirection response: HTTPURLResponse,
                    newRequest request: URLRequest, completionHandler: @escaping (URLRequest?) -> Void) {
        completionHandler(Self.allowed(request.url) ? request : nil)
    }
    func urlSession(_ session: URLSession, downloadTask: URLSessionDownloadTask, didFinishDownloadingTo location: URL) {}
    func urlSession(_ session: URLSession, downloadTask: URLSessionDownloadTask, didWriteData bytesWritten: Int64,
                    totalBytesWritten: Int64, totalBytesExpectedToWrite: Int64) {
        if totalBytesWritten > ReleaseUpdate.maximumSize || totalBytesExpectedToWrite > ReleaseUpdate.maximumSize { downloadTask.cancel() }
    }
}

final class ReleaseService {
    let session: URLSession
    let cacheDirectory: URL
    init(session: URLSession? = nil, cacheDirectory: URL? = nil) {
        self.cacheDirectory = cacheDirectory ?? FileManager.default.urls(for: .cachesDirectory, in: .userDomainMask)[0].appendingPathComponent("Buildly Code/Updates", isDirectory: true)
        if let session { self.session = session }
        else {
            let configuration = URLSessionConfiguration.ephemeral
            configuration.timeoutIntervalForRequest = 20
            configuration.timeoutIntervalForResource = 300
            configuration.httpShouldSetCookies = false
            self.session = URLSession(configuration: configuration, delegate: UpdateNetworkPolicy(), delegateQueue: nil)
        }
    }
    func latest(current: String, arch: String) async throws -> ReleaseUpdate? {
        var request = URLRequest(url: ReleaseUpdate.apiURL)
        request.timeoutInterval = 20
        request.setValue("application/vnd.github+json", forHTTPHeaderField: "Accept")
        request.setValue("2022-11-28", forHTTPHeaderField: "X-GitHub-Api-Version")
        request.setValue("Buildly-Code-Updater", forHTTPHeaderField: "User-Agent")
        let (data, response) = try await session.data(for: request)
        guard let response = response as? HTTPURLResponse else { throw UpdateError("GitHub returned no release response.") }
        if response.statusCode == 404 { throw UpdateError("No published stable release is available, or the repository is not public.") }
        if response.statusCode == 403 || response.statusCode == 429 { throw UpdateError("GitHub is rate-limiting update checks. Try again later.") }
        guard response.statusCode == 200, data.count <= 2 * 1024 * 1024 else { throw UpdateError("Could not read GitHub release information.") }
        return try ReleaseUpdate.select(JSONDecoder().decode(GitHubRelease.self, from: data), current: current, arch: arch)
    }
    func download(_ update: ReleaseUpdate) async throws -> (URL, String) {
        let expected: String
        if let digest = update.digest { expected = digest }
        else if let checksum = update.checksum, let url = URL(string: checksum.browser_download_url) {
            let (data, response) = try await session.data(from: url)
            guard (response as? HTTPURLResponse)?.statusCode == 200 else { throw UpdateError("Could not download the installer checksum.") }
            expected = try ReleaseUpdate.parseChecksum(data, name: update.asset.name)
        } else { throw UpdateError("Missing installer checksum.") }
        let destination = cacheDirectory.appendingPathComponent("BuildlyCodeUpdate.pkg")
        if (try? ReleaseUpdate.verify(file: destination, expected: expected, size: update.asset.size)) != nil {
            return (destination, expected)
        }
        let (temporary, response) = try await session.download(from: update.url)
        defer { try? FileManager.default.removeItem(at: temporary) }
        guard (response as? HTTPURLResponse)?.statusCode == 200, UpdateNetworkPolicy.allowed(response.url) else { throw UpdateError("Installer download failed.") }
        try Task.checkCancellation()
        try ReleaseUpdate.verify(file: temporary, expected: expected, size: update.asset.size)
        try FileManager.default.createDirectory(at: cacheDirectory, withIntermediateDirectories: true, attributes: [.posixPermissions: 0o700])
        let staging = cacheDirectory.appendingPathComponent(UUID().uuidString + ".partial")
        defer { try? FileManager.default.removeItem(at: staging) }
        try FileManager.default.moveItem(at: temporary, to: staging)
        try FileManager.default.setAttributes([.posixPermissions: 0o600], ofItemAtPath: staging.path)
        if FileManager.default.fileExists(atPath: destination.path) {
            _ = try FileManager.default.replaceItemAt(destination, withItemAt: staging)
        } else { try FileManager.default.moveItem(at: staging, to: destination) }
        return (destination, expected)
    }
}
