import Foundation
import Observation
import RulebookKit
import RulebookMLX

/// Owns the rulebook index, the search stack and the language-model engines.
@MainActor
@Observable
final class AppModel {
    enum Engine: Equatable {
        case mlx
        case apple
        case searchOnly(reason: String)
    }

    let store: RulebookStore?
    let loadError: String?
    let answerService: AnswerService?
    let semanticIndex: SemanticIndex?
    /// Apple's embedding model on this device, and the one the shipped vectors were made with
    /// (Settings shows both: App/Config/ios-embedding-model.txt is set from the first).
    let searchModel: String?
    let shippedSearchModel: String?
    let modelManager = ModelManager()
    private(set) var semanticProgress: Double?

    var preference: EnginePreference {
        didSet { UserDefaults.standard.set(preference.rawValue, forKey: "enginePreference") }
    }

    /// Race context, role and rule sets that new conversations start with (Settings).
    var defaultContext: AnswerContext {
        didSet { UserDefaults.standard.set(try? JSONEncoder().encode(defaultContext), forKey: "defaultContext") }
    }

    init() {
        var chosen = UserDefaults.standard.string(forKey: "enginePreference")
            .flatMap(EnginePreference.init(rawValue:)) ?? .automatic
        // Chosen before the downloaded model was limited to devices with enough memory for it.
        if chosen == .mlx, !ModelManager.deviceIsCapable { chosen = .automatic }
        preference = chosen
        defaultContext = UserDefaults.standard.data(forKey: "defaultContext")
            .flatMap { try? JSONDecoder().decode(AnswerContext.self, from: $0) } ?? .default

        let embedder = ContextualTextEmbedder()
        // Computed on the Mac by scripts/build_resources.sh; absent in a plain build.
        let bundledEmbeddings = Bundle.main.url(forResource: "Embeddings", withExtension: nil)
        searchModel = embedder?.identifier
        shippedSearchModel = EmbeddingStamp.read(from: bundledEmbeddings)?.model
        do {
            guard let url = Bundle.main.url(forResource: "rulebook", withExtension: "sqlite") else {
                throw CocoaError(.fileNoSuchFile)
            }
            let store = try RulebookStore(url: url)
            let semantic = embedder.map {
                SemanticIndex(
                    embedder: $0,
                    cacheDirectory: URL.applicationSupportDirectory.appending(path: "Embeddings"),
                    indexVersion: store.indexVersion,
                    bundledDirectory: bundledEmbeddings)
            }
            self.store = store
            self.semanticIndex = semantic
            self.answerService = AnswerService(retriever: HybridRetriever(store: store, semantic: semantic))
            self.loadError = nil
        } catch {
            store = nil
            semanticIndex = nil
            answerService = nil
            loadError = "The rulebook index is missing or damaged (\(error.localizedDescription)). Rebuild it with scripts/build_resources.sh."
        }
    }

    /// Starts background work: embedding the rules and, if wanted, loading the MLX model.
    func start() {
        if let store, let semanticIndex {
            Task.detached(priority: .utility) {
                guard let chunks = try? store.allChunks() else { return }
                await semanticIndex.build(chunks: chunks) { progress in
                    Task { @MainActor in self.semanticProgress = progress < 1 ? progress : nil }
                }
            }
        }
        applyEnginePreference()
    }

    /// Loads the downloaded model when the chosen engine will use it, and frees its memory when
    /// it won't (Apple Intelligence or search only is answering).
    func applyEnginePreference() {
        if wantsMLX {
            if modelManager.isDownloaded { modelManager.prepare() }
        } else {
            modelManager.unload()
        }
    }

    /// Whether answers would come from the downloaded model under the current setting.
    var wantsMLX: Bool {
        switch preference {
        // Apple Intelligence answers as well and about four times faster, so Automatic loads the
        // downloaded model only where Apple Intelligence is unavailable.
        case .automatic: ModelManager.deviceIsCapable && !FoundationModelsBackend.isAvailable
        case .mlx: ModelManager.deviceIsCapable
        case .apple, .searchOnly: false
        }
    }

    /// The engine questions are answered with right now.
    var engine: Engine {
        switch preference {
        case .searchOnly:
            return .searchOnly(reason: "Search-only mode is selected in Settings.")
        case .mlx:
            if modelManager.backend != nil { return .mlx }
            return .searchOnly(reason: mlxStatusText)
        case .apple:
            if FoundationModelsBackend.isAvailable { return .apple }
            return .searchOnly(reason: FoundationModelsBackend.unavailableReason ?? "Apple Intelligence is unavailable.")
        case .automatic:
            if FoundationModelsBackend.isAvailable { return .apple }
            if modelManager.backend != nil { return .mlx }
            if !ModelManager.deviceIsCapable {
                // The downloaded model isn't offered here, so don't suggest downloading it.
                return .searchOnly(reason: FoundationModelsBackend.unavailableReason ?? "Apple Intelligence is unavailable.")
            }
            return .searchOnly(reason: mlxStatusText)
        }
    }

    /// The engines offered in Settings: the downloaded model only where the device can run it.
    var availablePreferences: [EnginePreference] {
        EnginePreference.allCases.filter { $0 != .mlx || ModelManager.deviceIsCapable }
    }

    var backend: (any LLMBackend)? {
        switch engine {
        case .mlx: modelManager.backend
        case .apple: FoundationModelsBackend()
        case .searchOnly: nil
        }
    }

    var engineName: String {
        switch engine {
        case .mlx: "\(ModelManager.displayName) · on device"
        case .apple: "Apple Intelligence · on device"
        case .searchOnly: "Search only"
        }
    }

    private var mlxStatusText: String {
        switch modelManager.state {
        case .notDownloaded: "Download the \(ModelManager.displayName) model in Settings to get written answers."
        case .downloading(let p): "Downloading the model (\(Int(p * 100))%)…"
        case .downloaded, .loading: "Loading the model…"
        case .ready: ""
        case .failed(let message): "The model failed to load: \(message)"
        }
    }

    /// iPhone/iPad: release the model's memory in the background so iOS doesn't terminate the app.
    func didEnterBackground() {
        #if os(iOS)
            modelManager.unload()
        #endif
    }

    func didBecomeActive() {
        applyEnginePreference()
    }
}
