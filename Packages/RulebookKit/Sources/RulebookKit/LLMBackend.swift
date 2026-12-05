import Foundation

/// A language model that can turn retrieved rule excerpts into an answer.
public protocol LLMBackend: Sendable {
    /// Shown in the UI, e.g. "Gemma 4 E4B (on device)".
    var displayName: String { get }
    /// Tokens available for instructions + excerpts + question (excludes the answer).
    var promptTokenBudget: Int { get }
    /// Maximum number of excerpts worth giving this model.
    var maxExcerpts: Int { get }
    /// Streams the answer as text deltas.
    func stream(instructions: String, prompt: String) -> AsyncThrowingStream<String, Error>
}

/// Which engine the user wants. `.automatic` prefers Apple, then MLX, then search-only.
public enum EnginePreference: String, CaseIterable, Identifiable, Sendable, Codable {
    case automatic
    case mlx
    case apple
    case searchOnly

    public var id: String { rawValue }

    public var label: String {
        switch self {
        case .automatic: "Automatic"
        case .mlx: "Gemma 4 E4B (MLX)"
        case .apple: "Apple Intelligence"
        case .searchOnly: "Search only"
        }
    }
}

/// Thrown by a backend when the prompt didn't fit the model's context window, so the answer
/// can be retried with fewer excerpts.
public struct ContextOverflow: Error, Sendable {
    public init() {}
}

enum TokenEstimate {
    /// About 4 characters per token for English prose. Rule text is dense with numbers and
    /// punctuation ("601.4.6.2", "U14/U16"), which tokenizers split into pieces of one or two
    /// characters, so those count double.
    static func tokens(in text: String) -> Int {
        var dense = 0
        for byte in text.utf8 where byte > 0x20 && !(0x41...0x5A).contains(byte) && !(0x61...0x7A).contains(byte) && byte < 0x80 {
            dense += 1
        }
        return (text.utf8.count + dense + 3) / 4
    }
}
