import XCTest
import SwiftUI
import AppKit
@testable import BuildlyCode

final class UpdateViewTests: XCTestCase {
    @MainActor
    func testRenderUpdateSheet() throws {
        guard let path = ProcessInfo.processInfo.environment["BB_UPDATE_PREVIEW"] else { throw XCTSkip("Optional rendered UI preview") }
        _ = NSApplication.shared
        let updater = UpdateModel(currentVersion:"0.5.0")
        let name = "buildly-code-0.6.0-arm64.pkg"
        let release = GitHubRelease(tag_name:"v0.6.0",body:"Improved workspace navigation and agent progress.\n\nThis fixture previews the update screen without downloading or installing anything.",draft:false,prerelease:false,assets:[GitHubAsset(name:name,browser_download_url:"https://github.com/\(ReleaseUpdate.repository)/releases/download/v0.6.0/\(name)",size:100,digest:"sha256:" + String(repeating:"a",count:64),state:"uploaded")])
        updater.available = try ReleaseUpdate.select(release,current:"0.5.0",arch:"arm64")
        updater.message = "Buildly Code 0.6.0 is available."
        let view = NSHostingView(rootView:ReleaseUpdateView(updater:updater,desktop:DesktopModel()))
        view.frame = NSRect(x:0,y:0,width:620,height:520)
        view.appearance = NSAppearance(named:.darkAqua)
        let window = NSWindow(contentRect:view.frame,styleMask:[.titled],backing:.buffered,defer:false)
        window.contentView = view
        view.layoutSubtreeIfNeeded()
        window.displayIfNeeded()
        let bitmap = try XCTUnwrap(view.bitmapImageRepForCachingDisplay(in:view.bounds))
        view.cacheDisplay(in:view.bounds,to:bitmap)
        let png = try XCTUnwrap(bitmap.representation(using:.png,properties:[:]))
        try png.write(to:URL(fileURLWithPath:path))
        XCTAssertGreaterThan(png.count,1000)
    }
}
