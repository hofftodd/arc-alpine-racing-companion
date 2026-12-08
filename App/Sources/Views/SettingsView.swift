import RulebookKit
import RulebookMLX
import SwiftUI

struct SettingsView: View {
    @Environment(AppModel.self) private var model
    @Environment(\.dismiss) private var dismiss
    @State private var confirmDelete = false
    @State private var confirmMeteredDownload = false

    var body: some View {
        @Bindable var model = model
        Form {
            ContextDefaultsSections(context: $model.defaultContext)

            Section {
                Picker("Answer engine", selection: $model.preference) {
                    ForEach(model.availablePreferences) { Text($0.label).tag($0) }
                }
                LabeledContent("In use", value: model.engineName)
            } footer: {
                Text(ModelManager.deviceIsCapable
                    ? "Automatic uses Apple Intelligence when it's available. Without it, \(ModelManager.displayName) answers if it's downloaded; otherwise you get search only. Everything runs on this device; questions never leave it."
                    : "Automatic uses Apple Intelligence when it's available; otherwise you get search only. Everything runs on this device; questions never leave it.")
            }

            Section("\(ModelManager.displayName) model") {
                if ModelManager.deviceIsCapable {
                    modelStatus
                } else {
                    Text("\(ModelManager.displayName) needs \(ModelManager.requirement). On this device, answers come from Apple Intelligence.")
                        .font(.caption).foregroundStyle(.secondary)
                    // Downloaded before the limit: let the official get the space back.
                    if model.modelManager.isDownloaded {
                        Button("Delete Model (frees \(ModelManager.approximateDownloadSize))", role: .destructive) { confirmDelete = true }
                    }
                }
            }

            Section("Apple Intelligence") {
                LabeledContent("Status", value: FoundationModelsBackend.unavailableReason ?? "Available")
            }

            Section {
                LabeledContent("Model on this device", value: model.searchModel ?? "Not available")
                LabeledContent("Shipped search data", value: model.shippedSearchModel ?? "None")
            } header: {
                Text("Smart search")
            } footer: {
                Text(model.searchModel != nil && model.searchModel == model.shippedSearchModel
                    ? "The search data that came with ARC fits this device's language model."
                    : "The search data that came with ARC was made for another language model, so this device prepares its own once.")
            }
            .textSelection(.enabled)

            Section("Documents") {
                LabeledContent("Bundled documents", value: "\(model.store?.documents.count ?? 0)")
                Text("Browse them in the Library.").font(.caption).foregroundStyle(.secondary)
            }
        }
        .formStyle(.grouped)
        .navigationTitle("Settings")
        .toolbar {
            #if os(iOS)
                ToolbarItem(placement: .confirmationAction) { Button("Done") { dismiss() } }
            #endif
        }
        .confirmationDialog("Delete the downloaded model?", isPresented: $confirmDelete) {
            Button("Delete Model", role: .destructive) { model.modelManager.deleteDownload() }
        } message: {
            Text("You can download it again later (\(ModelManager.approximateDownloadSize)).")
        }
        .onChange(of: model.preference) {
            model.applyEnginePreference()
        }
    }

    @ViewBuilder private var modelStatus: some View {
        let manager = model.modelManager
        switch manager.state {
        case .notDownloaded:
            Button("Download (\(ModelManager.approximateDownloadSize), Wi-Fi recommended)", systemImage: "arrow.down.circle") {
                Task {
                    if await ModelManager.connectionIsMetered() {
                        confirmMeteredDownload = true
                    } else {
                        download()
                    }
                }
            }
            .confirmationDialog("Download over cellular data?", isPresented: $confirmMeteredDownload, titleVisibility: .visible) {
                Button("Download \(ModelManager.approximateDownloadSize)") { download() }
                Button("Cancel", role: .cancel) {}
            } message: {
                Text("This connection is cellular, a hotspot or in Low Data Mode. The model is \(ModelManager.approximateDownloadSize); Wi-Fi is recommended.")
            }
        case .downloading(let progress):
            ProgressView(value: progress) { Text("Downloading…") }
            Button("Cancel", role: .cancel) { manager.cancel() }
        case .downloaded:
            LabeledContent("Status", value: "Downloaded")
            Button("Load now") { manager.prepare() }
            deleteButton
        case .loading:
            HStack { ProgressView().controlSize(.small); Text("Loading…") }
        case .ready:
            LabeledContent("Status", value: "Ready")
            deleteButton
        case .failed(let message):
            Text(message).foregroundStyle(.red).font(.caption)
            Button("Try Again") { manager.prepare() }
            if manager.isDownloaded { deleteButton }
        }
    }

    private func download() {
        // Keep it in memory only if it will answer questions under the current setting.
        model.modelManager.prepare(keepLoaded: model.wantsMLX)
    }

    private var deleteButton: some View {
        Button("Delete Model", role: .destructive) { confirmDelete = true }
    }
}
