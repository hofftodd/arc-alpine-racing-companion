import SwiftData
import SwiftUI

/// Sidebar of saved conversations and the library; the chat is the detail column.
/// On iPhone this collapses into a navigation stack.
struct RootView: View {
    @Environment(AppModel.self) private var model
    @Environment(\.modelContext) private var context
    @Query(sort: \Conversation.createdAt, order: .reverse) private var conversations: [Conversation]

    enum Destination: Hashable {
        /// "Ask": the most recent question's chat.
        case chat
        case conversation(PersistentIdentifier)
        case library
    }

    @State private var selection: Destination?
    @State private var showingSettings = false
    @State private var renaming: Conversation?
    @State private var newTitle = ""
    #if os(iOS)
        @Environment(\.horizontalSizeClass) private var sizeClass
    #endif

    var body: some View {
        if let error = model.loadError {
            ContentUnavailableView("Rulebook unavailable", systemImage: "exclamationmark.triangle", description: Text(error))
        } else {
            NavigationSplitView {
                List(selection: $selection) {
                    NavigationLink(value: Destination.chat) {
                        Label("Ask", systemImage: "bubble.left.and.text.bubble.right")
                    }
                    NavigationLink(value: Destination.library) {
                        Label("Library", systemImage: "books.vertical")
                    }
                    Section("Questions") {
                        ForEach(conversations) { conversation in
                            NavigationLink(value: Destination.conversation(conversation.persistentModelID)) {
                                VStack(alignment: .leading) {
                                    Text(conversation.title).lineLimit(2)
                                    Text(conversation.createdAt, style: .date)
                                        .font(.caption).foregroundStyle(.secondary)
                                }
                            }
                            // Right-click on the Mac, touch and hold on iPhone and iPad.
                            .contextMenu {
                                Button("Rename…", systemImage: "pencil") {
                                    newTitle = conversation.title
                                    renaming = conversation
                                }
                                Button("Delete", systemImage: "trash", role: .destructive) { delete(conversation) }
                            }
                        }
                        .onDelete { offsets in offsets.map { conversations[$0] }.forEach(delete) }
                    }
                }
                .navigationTitle("ARC")
                .toolbar {
                    // New Question is the + in the chat toolbar. On iPhone this list is its own
                    // screen, so it gets a + too.
                    #if os(iOS)
                        if sizeClass == .compact {
                            ToolbarItem(placement: .primaryAction) {
                                Button("New Question", systemImage: "plus", action: newConversation)
                            }
                        }
                        ToolbarItem(placement: .topBarLeading) {
                            Button("Settings", systemImage: "gearshape") { showingSettings = true }
                        }
                    #endif
                }
            } detail: {
                NavigationStack {
                    switch selection {
                    case .chat:
                        if let latest = conversations.first {
                            ChatView(conversation: latest, newQuestion: newConversation)
                        } else {
                            placeholder
                        }
                    case .library:
                        LibraryView()
                    case .conversation(let id):
                        if let conversation = conversations.first(where: { $0.persistentModelID == id }) {
                            ChatView(conversation: conversation, newQuestion: newConversation)
                        } else {
                            placeholder
                        }
                    case nil:
                        placeholder
                    }
                }
                .id(selection)
            }
            .sheet(isPresented: $showingSettings) {
                NavigationStack { SettingsView() }
            }
            .alert("Rename question", isPresented: Binding(get: { renaming != nil }, set: { if !$0 { renaming = nil } })) {
                TextField("Title", text: $newTitle)
                Button("Rename", action: rename)
                Button("Cancel", role: .cancel) { renaming = nil }
            }
            .onAppear {
                guard selection == nil else { return }
                if conversations.isEmpty {
                    newConversation()
                } else if showsDetailBesideList {
                    // iPad and Mac have room for the chat next to the list: open the latest
                    // question rather than an empty pane. iPhone starts on the list.
                    selection = .chat
                }
            }
            .onChange(of: selection) {
                // Ask with no questions yet starts one.
                if selection == .chat, conversations.isEmpty { newConversation() }
            }
        }
    }

    private var placeholder: some View {
        ContentUnavailableView {
            Label("Ask about the rules", systemImage: "figure.skiing.downhill")
        } description: {
            Text("Start a new question to search the officials' manual, study guides, and USSS, FIS and OISRA rules.")
        } actions: {
            Button("New Question", action: newConversation).buttonStyle(.borderedProminent)
        }
    }

    private func newConversation() {
        // Reuse an empty conversation instead of piling up blank ones.
        if let empty = conversations.first(where: { $0.messages.isEmpty }) {
            selection = .conversation(empty.persistentModelID)
            return
        }
        let conversation = Conversation(context: model.defaultContext)
        context.insert(conversation)
        try? context.save()
        selection = .conversation(conversation.persistentModelID)
    }

    private var showsDetailBesideList: Bool {
        #if os(iOS)
            sizeClass == .regular
        #else
            true
        #endif
    }

    private func rename() {
        let title = newTitle.trimmingCharacters(in: .whitespacesAndNewlines)
        if !title.isEmpty, let conversation = renaming {
            conversation.title = title
            try? context.save()
        }
        renaming = nil
    }

    private func delete(_ conversation: Conversation) {
        // "Ask" shows the latest question, so it is showing this one if this is the latest.
        let showing = selection == .conversation(conversation.persistentModelID)
            || (selection == .chat && conversations.first == conversation)
        if showing { selection = nil }
        context.delete(conversation)
        try? context.save()
    }
}
