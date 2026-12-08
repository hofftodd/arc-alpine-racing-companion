import Foundation

/// Says which index and which embedding model the shipped vectors were computed for. The
/// embed-index tool writes it next to the vectors as embeddings.json; scripts/check_embeddings.py
/// reads it before a release and stops when the model is not the one iPhones use, because the app
/// would then ignore the shipped vectors and compute its own ("Preparing smart search…").
public struct EmbeddingStamp: Codable, Equatable, Sendable {
    public static let fileName = "embeddings.json"

    /// Bumped if the fields below change meaning.
    public var format = 1
    /// RulebookStore.indexVersion of the rulebook the vectors were computed from.
    public var indexVersion: String
    /// TextEmbedder.identifier of the model that computed them, as Settings shows it on a device.
    public var model: String
    public var dimension: Int
    public var passages: Int
    /// The vectors file, named by SemanticIndex.fileName.
    public var file: String

    public init(indexVersion: String, model: String, dimension: Int, passages: Int, file: String) {
        self.indexVersion = indexVersion
        self.model = model
        self.dimension = dimension
        self.passages = passages
        self.file = file
    }

    enum CodingKeys: String, CodingKey {
        case format
        case indexVersion = "index_version"
        case model, dimension, passages, file
    }

    public func write(to directory: URL) throws {
        let encoder = JSONEncoder()
        encoder.outputFormatting = [.prettyPrinted, .sortedKeys]
        try encoder.encode(self).write(to: directory.appending(path: Self.fileName), options: .atomic)
    }

    /// The stamp in `directory`, or nil when there is none (a plain build ships no vectors).
    public static func read(from directory: URL?) -> EmbeddingStamp? {
        guard let directory, let data = try? Data(contentsOf: directory.appending(path: fileName)) else { return nil }
        return try? JSONDecoder().decode(EmbeddingStamp.self, from: data)
    }
}
