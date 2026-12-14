// swift-tools-version: 5.9
import PackageDescription
let package = Package(name: "BuildlyCode", platforms: [.macOS(.v13)],
    products: [.executable(name: "BuildlyCode", targets: ["BuildlyCode"])],
    targets: [.executableTarget(name: "BuildlyCode"), .testTarget(name: "BuildlyCodeTests", dependencies: ["BuildlyCode"])])
