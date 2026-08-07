// swift-tools-version: 6.0
import PackageDescription

let package = Package(
    name: "CodexTokenMonitor",
    platforms: [.macOS(.v14)],
    products: [
        .executable(name: "CodexTokenMonitor", targets: ["CodexTokenMonitor"])
    ],
    targets: [
        .systemLibrary(
            name: "CSQLite",
            path: "Sources/CSQLite",
            pkgConfig: "sqlite3"
        ),
        .executableTarget(
            name: "CodexTokenMonitor",
            dependencies: ["CSQLite"],
            path: "Sources/CodexTokenMonitor",
            resources: [.copy("Resources/collector.py")]
        )
    ],
    swiftLanguageModes: [.v5]
)
