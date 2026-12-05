import Foundation
import HuggingFace
import MLX
import MLXHuggingFace
import MLXLLM
import MLXLMCommon
import Network
import Observation
import Tokenizers

#if os(iOS)
    import UIKit
#endif

/// Downloads, stores, loads and unloads the Gemma 4 E4B weights.
///
/// The weights (~5.2 GB) are downloaded once from Hugging Face into Application
/// Support (excluded from backup, not purged by iOS). After that the model loads
/// from that folder with no network access.
@MainActor
@Observable
public final class ModelManager {
    public enum State: Equatable, Sendable {
        case notDownloaded
        case downloading(progress: Double)
        case downloaded
        case loading
        case ready
        case failed(String)
    }

    /// Gemma 4 E4B was the most accurate small model in the bake-off (no wrong statements, every
    /// answer cited). The QAT build is larger (6.8 GB), so this is the plain 4-bit one.
    public static let repositoryID = "mlx-community/gemma-4-e4b-it-4bit"
    /// The exact upload that was tested, so a later change to the repository can't alter answers.
    public static let repositoryRevision = "475b9088d29754a3379866cf5aeb6b41acd313c2"
    public nonisolated static let displayName = "Gemma 4 E4B"
    public static let approximateDownloadSize = "5.2 GB"

    /// Gemma 4 E4B needs about 5 GB of RAM while running. A Mac with 8 GB manages, because macOS
    /// can swap. An iPhone or iPad can't: at 8 GB iOS closes the app, and those devices have Apple
    /// Intelligence anyway, so there Gemma needs 12 GB. Devices report a little less memory than
    /// they are sold with, hence 7 and 11.
    #if os(macOS)
        public static let minimumMemory: UInt64 = 7 * 1_073_741_824
    #else
        public static let minimumMemory: UInt64 = 11 * 1_073_741_824
    #endif
    /// For the Settings note on devices below the minimum.
    public static let requirement = "a Mac, or an iPhone or iPad with at least 12 GB of memory"
    /// Free space needed to download: the weights plus room to finish writing them.
    nonisolated static let requiredFreeSpace: Int64 = 6_500_000_000
    /// Memory MLX may keep for reuse between answers; without a limit the cache grows with every
    /// prompt and iOS closes the app.
    private static let cacheLimit = 256 * 1024 * 1024

    public private(set) var state: State
    private var container: ModelContainer?
    private var loadTask: Task<Void, Never>?

    private let storageDirectory: URL
    /// Keyed by repository, so a download of an earlier model is never loaded as this one.
    private static let snapshotPathKey = "mlx.snapshotRelativePath." + repositoryID
    private static let legacySnapshotPathKey = "mlx.snapshotRelativePath"

    public init() {
        let support = URL.applicationSupportDirectory.appending(path: "Models", directoryHint: .isDirectory)
        storageDirectory = support
        state = .notDownloaded
        // Qwen3 4B, the model before Gemma: free its 2.3 GB.
        if UserDefaults.standard.string(forKey: Self.legacySnapshotPathKey) != nil {
            try? FileManager.default.removeItem(at: storageDirectory)
            UserDefaults.standard.removeObject(forKey: Self.legacySnapshotPathKey)
        }
        if localSnapshot != nil { state = .downloaded }
    }

    public static var deviceIsCapable: Bool {
        ProcessInfo.processInfo.physicalMemory >= minimumMemory
    }

    public var isDownloaded: Bool { localSnapshot != nil }

    /// True on cellular data, a personal hotspot or in Low Data Mode, where a 5 GB download
    /// deserves a second look.
    public nonisolated static func connectionIsMetered() async -> Bool {
        for await path in NWPathMonitor() {
            return path.isExpensive || path.isConstrained
        }
        return false
    }

    struct NotEnoughSpace: LocalizedError {
        let free: Int64
        var errorDescription: String? {
            let format = { (bytes: Int64) in ByteCountFormatter.string(fromByteCount: bytes, countStyle: .file) }
            return "Not enough free space: the download needs about \(format(ModelManager.requiredFreeSpace)), and \(format(free)) is free."
        }
    }

    /// The backend, once the model is loaded.
    public var backend: MLXBackend? {
        container.map { MLXBackend(container: $0) }
    }

    /// Downloads if needed, then loads the model into memory.
    /// - Parameter keepLoaded: false to only download, when another engine answers questions;
    ///   the ~5 GB is then released straight away.
    public func prepare(keepLoaded: Bool = true) {
        guard loadTask == nil, container == nil else { return }
        loadTask = Task {
            defer { loadTask = nil }
            do {
                MLX.Memory.cacheLimit = Self.cacheLimit
                if let directory = localSnapshot {
                    state = .loading
                    container = try await LLMModelFactory.shared.loadContainer(
                        from: directory, using: #huggingFaceTokenizerLoader())
                } else {
                    var downloaded: ModelContainer? = try await download()
                    if keepLoaded { container = downloaded }
                    downloaded = nil
                    if !keepLoaded { MLX.Memory.clearCache() }
                }
                state = container == nil ? .downloaded : .ready
            } catch {
                // Cancel arrives as CancellationError or as the downloader's own error.
                if Task.isCancelled || error is CancellationError {
                    state = isDownloaded ? .downloaded : .notDownloaded
                } else {
                    state = .failed(error.localizedDescription)
                }
            }
        }
    }

    public func cancel() {
        loadTask?.cancel()
    }

    /// Frees the ~5 GB the model uses (e.g. when the app moves to the background on iPhone).
    public func unload() {
        guard container != nil else { return }
        container = nil
        // Dropping the reference alone leaves the weights in MLX's buffer cache.
        MLX.Memory.clearCache()
        if state == .ready { state = .downloaded }
    }

    public func deleteDownload() {
        cancel()
        unload()
        try? FileManager.default.removeItem(at: storageDirectory)
        UserDefaults.standard.removeObject(forKey: Self.snapshotPathKey)
        state = .notDownloaded
    }

    // MARK: Storage

    private var localSnapshot: URL? {
        guard let relative = UserDefaults.standard.string(forKey: Self.snapshotPathKey) else { return nil }
        let url = storageDirectory.appending(path: relative, directoryHint: .isDirectory)
        let hasWeights = (try? FileManager.default.contentsOfDirectory(atPath: url.path))?
            .contains { $0.hasSuffix(".safetensors") } ?? false
        return hasWeights ? url : nil
    }

    /// First-run path: downloads the weights and returns the loaded model.
    private func download() async throws -> ModelContainer {
        state = .downloading(progress: 0)
        try FileManager.default.createDirectory(at: storageDirectory, withIntermediateDirectories: true)
        var values = URLResourceValues()
        values.isExcludedFromBackup = true
        var directory = storageDirectory
        try? directory.setResourceValues(values)

        // Fail now, with a reason, rather than after several gigabytes.
        if let free = try? storageDirectory.resourceValues(forKeys: [.volumeAvailableCapacityForImportantUsageKey])
            .volumeAvailableCapacityForImportantUsage, free < Self.requiredFreeSpace
        {
            throw NotEnoughSpace(free: free)
        }

        // The download stops if the device goes to sleep, so keep it awake until it's done.
        #if os(iOS)
            UIApplication.shared.isIdleTimerDisabled = true
            defer { UIApplication.shared.isIdleTimerDisabled = false }
        #else
            let activity = ProcessInfo.processInfo.beginActivity(
                options: [.userInitiated, .idleSystemSleepDisabled], reason: "Downloading the \(Self.displayName) model")
            defer { ProcessInfo.processInfo.endActivity(activity) }
        #endif

        let hub = HubClient(cache: HubCache(cacheDirectory: storageDirectory))
        let recorder = SnapshotRecorder(upstream: #hubDownloader(hub))
        let container = try await LLMModelFactory.shared.loadContainer(
            from: recorder,
            using: #huggingFaceTokenizerLoader(),
            configuration: ModelConfiguration(id: Self.repositoryID, revision: Self.repositoryRevision)
        ) { progress in
            Task { @MainActor [weak self = self] in
                self?.state = .downloading(progress: progress.fractionCompleted)
            }
        }
        guard let snapshot = recorder.snapshotURL else {
            throw CocoaError(.fileNoSuchFile)
        }
        let relative = snapshot.path.replacingOccurrences(of: storageDirectory.path + "/", with: "")
        UserDefaults.standard.set(relative, forKey: Self.snapshotPathKey)
        return container
    }
}

/// Forwards to the Hugging Face downloader and remembers where the snapshot landed,
/// so later launches can load from disk without touching the network.
private final class SnapshotRecorder: MLXLMCommon.Downloader, @unchecked Sendable {
    let upstream: any MLXLMCommon.Downloader
    private let lock = NSLock()
    private var _snapshotURL: URL?

    init(upstream: any MLXLMCommon.Downloader) {
        self.upstream = upstream
    }

    var snapshotURL: URL? { lock.withLock { _snapshotURL } }

    func download(
        id: String, revision: String?, matching patterns: [String], useLatest: Bool,
        progressHandler: @Sendable @escaping (Progress) -> Void
    ) async throws -> URL {
        let url = try await upstream.download(
            id: id, revision: revision, matching: patterns, useLatest: useLatest,
            progressHandler: progressHandler)
        lock.withLock { if _snapshotURL == nil { _snapshotURL = url } }
        return url
    }
}
