// swift-tools-version: 6.2

import PackageDescription

let package = Package(
    name: "RulebookKit",
    platforms: [
        .iOS(.v26),
        .macOS(.v26),
    ],
    products: [
        // Retrieval, citations and the Apple Foundation Models backend. No third-party dependencies.
        .library(name: "RulebookKit", targets: ["RulebookKit"]),
        // On-device open model (Gemma 4 E4B) via MLX. Kept separate so RulebookKit tests stay fast.
        .library(name: "RulebookMLX", targets: ["RulebookMLX"]),
    ],
    dependencies: [
        // Exact versions: a TestFlight build must use the libraries that were tested, not whatever
        // was released since. To update, change a number here, then re-run the checks in README.md.
        .package(url: "https://github.com/ml-explore/mlx-swift-lm", exact: "3.32.3"),
        // The same range mlx-swift-lm asks for; named here because ModelManager calls MLX directly.
        .package(url: "https://github.com/ml-explore/mlx-swift", .upToNextMinor(from: "0.32.3")),
        .package(url: "https://github.com/huggingface/swift-huggingface", exact: "0.13.0"),
        .package(url: "https://github.com/huggingface/swift-transformers", exact: "1.3.5"),
    ],
    targets: [
        .target(
            name: "RulebookKit",
            linkerSettings: [.linkedLibrary("sqlite3")]
        ),
        .target(
            name: "RulebookMLX",
            dependencies: [
                "RulebookKit",
                .product(name: "MLX", package: "mlx-swift"),
                .product(name: "MLXLLM", package: "mlx-swift-lm"),
                .product(name: "MLXLMCommon", package: "mlx-swift-lm"),
                .product(name: "MLXHuggingFace", package: "mlx-swift-lm"),
                .product(name: "HuggingFace", package: "swift-huggingface"),
                .product(name: "Tokenizers", package: "swift-transformers"),
            ]
        ),
        // Mac command-line tool that computes the search embeddings shipped with the app.
        .executableTarget(
            name: "embed-index",
            dependencies: ["RulebookKit"],
            path: "Sources/EmbedIndex"
        ),
        .testTarget(
            name: "RulebookKitTests",
            dependencies: ["RulebookKit"],
            resources: [.copy("Fixtures")]
        ),
    ]
)
