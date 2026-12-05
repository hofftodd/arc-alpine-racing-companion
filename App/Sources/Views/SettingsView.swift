import RulebookKit
import RulebookMLX
import SwiftUI

struct SettingsView: View {
    @Environment(AppModel.self) private var model
    @Environment(\.dismiss) private var dismiss
    @State private var confirmDelete = false

    var body: some View {
        @Bindable var model = model
        Form {
            ContextDefaultsSections(context: $model.defaultContext)

            Section {
                Picker("Answer engine", selection: $model.preference) {
                    ForEach(EnginePreference.allCases) { Text($0.label).tag($0) }
                }
                LabeledContent("In use", value: model.engineName)
            } footer: {
                Text("Automatic uses Apple Intelligence when it's available. Without it, \(ModelManager.displayName) answers if it's downloaded and this device has enough memory; otherwise you get search only. Everything runs on this device; questions never leave it.")
            }

            Section("\(ModelManager.displayName) model") {
                modelStatus
                if !ModelManager.deviceIsCapable {
                    Text("This device has less than 8 GB of memory, so \(ModelManager.displayName) may be slow or be closed by the system. Apple Intelligence is recommended instead.")
                        .font(.caption).foregroundStyle(.secondary)
                }
            }

            Section("Apple Intelligence") {
                LabeledContent("Status", value: FoundationModelsBackend.unavailableReason ?? "Available")
            }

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
                // Keep it in memory only if it will answer questions under the current setting.
                manager.prepare(keepLoaded: model.wantsMLX)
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

    private var deleteButton: some View {
        Button("Delete Model", role: .destructive) { confirmDelete = true }
    }
}
