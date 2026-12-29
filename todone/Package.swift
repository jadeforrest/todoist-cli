// swift-tools-version:5.10
import PackageDescription

let package = Package(
    name: "Todone",
    platforms: [.macOS(.v14)],
    targets: [
        // Models, the helper transport and formatting: everything testable without a UI.
        .target(name: "TodoneCore"),
        .executableTarget(name: "Todone", dependencies: ["TodoneCore"]),
        .testTarget(name: "TodoneCoreTests", dependencies: ["TodoneCore"]),
        // The logic moving here from todoist_cli/, and the program that lets the Python call it
        // (todoist_cli/engine.py). No UI and no TodoneCore, so an iPhone app can use it too.
        .target(name: "TodoistEngine"),
        .executableTarget(name: "todoist-engine", dependencies: ["TodoistEngine"]),
        .testTarget(name: "TodoistEngineTests", dependencies: ["TodoistEngine"]),
    ]
)
