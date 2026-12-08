import Foundation
import RulebookKit

// Computes the search embeddings on the Mac, so the app ships with them instead of spending the
// first minute after install computing them. Run by scripts/build_resources.sh:
//
//   swift run --package-path Packages/RulebookKit embed-index <rulebook.sqlite> <output folder>
//
// The file is named after the index version and Apple's embedding model. The app uses it only
// when both match what it finds on the device; otherwise it computes its own, as before.
// embeddings.json beside it records both, so scripts/check_embeddings.py can stop a release whose
// vectors were made with a model iPhones don't have.

func fail(_ message: String) -> Never {
    FileHandle.standardError.write(Data("embed-index: \(message)\n".utf8))
    exit(1)
}

let arguments = CommandLine.arguments
guard arguments.count == 3 else {
    fail("usage: embed-index <rulebook.sqlite> <output folder>")
}
guard let embedder = ContextualTextEmbedder() else {
    fail("Apple's embedding model is not available on this Mac")
}
let folder = URL(fileURLWithPath: arguments[2], isDirectory: true)

do {
    let store = try RulebookStore(url: URL(fileURLWithPath: arguments[1]))
    let chunks = try store.allChunks()
    let index = SemanticIndex(embedder: embedder, cacheDirectory: folder, indexVersion: store.indexVersion)
    await index.build(chunks: chunks)
    if case .unavailable(let reason) = await index.state {
        fail(reason)
    }
    let file = folder.appending(path: index.fileName)
    guard FileManager.default.fileExists(atPath: file.path) else {
        fail("could not write \(file.path)")
    }
    let stamp = try await index.writeStamp()
    print("Wrote \(file.path): \(stamp.passages) passages, model \(stamp.model)")
} catch {
    fail(error.localizedDescription)
}
