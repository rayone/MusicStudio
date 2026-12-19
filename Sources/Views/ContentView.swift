import SwiftUI
import AppKit

public struct ContentView: View {
    @ObservedObject var vm: StudioViewModel
    @State private var showModelPicker = false

    public init(vm: StudioViewModel) {
        self.vm = vm
    }

    public var body: some View {
        VStack(spacing: 0) {
            headerBar
                .zIndex(1)

            Divider().background(Theme.border)

            // Main Tab Content
            Group {
                switch vm.selectedTab {
                case .create:
                    createTabView
                case .studio:
                    studioTabView
                }
            }
            .frame(maxWidth: .infinity, maxHeight: .infinity)
            .layoutPriority(1)

            // Global Console (FR-001 / FR-002) - visible across both tabs
            if vm.showConsole {
                Divider().background(Theme.border)
                ConsoleView(vm: vm)
                    .padding(.horizontal, 10)
                    .padding(.vertical, 8)
                    .background(Theme.bgDark)
                    .frame(height: vm.consoleHeight)
            }
        }
        .background(Theme.bg)
        .ignoresSafeArea(.container, edges: .top)
        .preferredColorScheme(.dark)
        .sheet(isPresented: $vm.showSettingsSheet) {
            SettingsView(vm: vm)
        }
    }

    // MARK: - Create Tab
    private var createTabView: some View {
        VStack(spacing: 0) {
            if let jobId = vm.editingQueueJobId {
                editingQueueBanner(jobId: jobId)
                Divider().background(Theme.border)
            }

            HSplitView {
                // Left Column: Templates Library, Prompt Editor & Parameters (scrollable so
                // resizing panes or opening Advanced controls never locks the window height).
                ScrollView(.vertical, showsIndicators: true) {
                    VStack(alignment: .leading, spacing: 10) {
                        StyleLibraryView(vm: vm)
                        ParameterView(vm: vm)
                    }
                    .padding(12)
                }
                .frame(minWidth: 380, idealWidth: 540, maxWidth: .infinity, maxHeight: .infinity)

                // Right Column: Lyrics, ABC Score (YuE2 symbolic planning & cover workflow), Media Player
                VStack(alignment: .leading, spacing: 8) {
                    SongTitleView(vm: vm)
                    LyricsEditorView(vm: vm)
                    if vm.showsAbcEditor {
                        AbcEditorView(vm: vm)
                    }

                    Divider().background(Theme.border)
                    OutputAndHistoryView(vm: vm)
                        .frame(maxHeight: .infinity)
                }
                .padding(12)
                .frame(minWidth: 380, idealWidth: 500, maxWidth: .infinity, maxHeight: .infinity)
            }
        }
    }

    private func editingQueueBanner(jobId: Int) -> some View {
        let title = vm.editingQueueJob?.title ?? "Queued Song"
        return HStack(spacing: 8) {
            Image(systemName: "pencil.circle.fill")
                .font(.system(size: 12))
                .foregroundColor(Theme.cyan)
            Text("Editing Queued #\(jobId)")
                .font(Theme.smallBold)
                .foregroundColor(Theme.cyan)
            Text(title)
                .font(Theme.small)
                .foregroundColor(Theme.fg)
                .lineLimit(1)
            Text("• Changes save automatically")
                .font(Theme.small)
                .foregroundColor(Theme.comment)
                .lineLimit(1)

            Spacer()

            Button(action: { vm.revertEditingQueueJob() }) {
                Text("Revert")
                    .font(Theme.smallMedium)
                    .foregroundColor(vm.editingQueueJobModified ? Theme.yellow : Theme.comment)
                    .padding(.horizontal, 8)
                    .padding(.vertical, 3)
                    .background(Theme.bgDark)
                    .cornerRadius(4)
                    .overlay(RoundedRectangle(cornerRadius: 4).stroke(Theme.border, lineWidth: 1))
            }
            .buttonStyle(.plain)
            .disabled(!vm.editingQueueJobModified)
            .opacity(vm.editingQueueJobModified ? 1 : 0.45)
            .help("Restore this queued job to its parameters before you started editing")

            Button(action: { vm.finishEditingQueueJob() }) {
                Text("Done")
                    .font(Theme.smallBold)
                    .foregroundColor(Theme.bgDark)
                    .padding(.horizontal, 10)
                    .padding(.vertical, 3)
                    .background(Theme.cyan)
                    .cornerRadius(4)
            }
            .buttonStyle(.plain)
            .help("Finish editing this queued job")
        }
        .padding(.horizontal, 12)
        .padding(.vertical, 6)
        .background(Theme.cyan.opacity(0.10))
    }

    // MARK: - Studio Tab (FR-002)
    private var studioTabView: some View {
        HSplitView {
            OutputAndHistoryView(vm: vm)
                .frame(minWidth: 420, maxWidth: .infinity, maxHeight: .infinity)
            StudioInspectorView(vm: vm)
                .frame(minWidth: 360, idealWidth: 440, maxHeight: .infinity)
        }
        .padding(12)
    }

    // MARK: - Header Bar (Global Chrome)
    private var headerBar: some View {
        HStack(spacing: 8) {
            // macOS Traffic Light leading gutter (~78pt)
            Spacer().frame(width: 78)

            // Logo & Title
            HStack(spacing: 6) {
                Image(systemName: "music.note.house.fill")
                    .font(Theme.small)
                    .foregroundColor(Theme.blue)
                Text("MusicStudio")
                    .font(Theme.smallBold)
                    .foregroundColor(Theme.fg)
                    .lineLimit(1)
                    .fixedSize()
            }
            .layoutPriority(1)

            Divider().frame(height: 14)

            // Tab Switcher (Create ⌘1 / Studio ⌘2)
            HStack(spacing: 2) {
                Button(action: { vm.selectedTab = .create }) {
                    HStack(spacing: 4) {
                        Image(systemName: "slider.horizontal.3")
                            .font(.system(size: 11))
                        Text("Create")
                            .font(Theme.smallMedium)
                    }
                    .padding(.horizontal, 8)
                    .padding(.vertical, 4)
                    .background(vm.selectedTab == .create ? Theme.bgHighlight : Color.clear)
                    .foregroundColor(vm.selectedTab == .create ? Theme.fg : Theme.comment)
                    .cornerRadius(5)
                }
                .buttonStyle(.plain)
                .keyboardShortcut("1", modifiers: .command)
                .help("Create Tab (⌘1)")

                Button(action: { vm.selectedTab = .studio }) {
                    HStack(spacing: 4) {
                        Image(systemName: "play.square.stack.fill")
                            .font(.system(size: 11))
                        Text("Studio")
                            .font(Theme.smallMedium)

                        if vm.hasUnviewedGenerations {
                            Circle()
                                .fill(Theme.green)
                                .frame(width: 6, height: 6)
                        }
                    }
                    .padding(.horizontal, 8)
                    .padding(.vertical, 4)
                    .background(vm.selectedTab == .studio ? Theme.bgHighlight : Color.clear)
                    .foregroundColor(vm.selectedTab == .studio ? Theme.fg : (vm.hasUnviewedGenerations ? Theme.green : Theme.comment))
                    .cornerRadius(5)
                }
                .buttonStyle(.plain)
                .keyboardShortcut("2", modifiers: .command)
                .help("Studio Library & Player Tab (⌘2)")
            }
            .padding(2)
            .background(Theme.bgDark)
            .cornerRadius(6)

            Divider().frame(height: 14)

            // Model selection. A panel rather than a native menu: native menu items cannot
            // be coloured, and their multi-part labels lost the selected model's name.
            Button(action: {
                vm.refreshModels()
                showModelPicker.toggle()
            }) {
                HStack(spacing: 4) {
                    Image(systemName: "cpu")
                        .font(.system(size: 10))
                        .foregroundColor(vm.selectedModelFamily.accentColor)
                    Text(vm.selectedModel.isEmpty ? "No model downloaded" : (vm.modelNames[vm.selectedModel] ?? vm.selectedModel))
                        .font(Theme.smallMedium)
                        .foregroundColor(Theme.fg)
                        .lineLimit(1)
                    Image(systemName: "chevron.up.chevron.down")
                        .font(.system(size: 9))
                        .foregroundColor(Theme.comment)
                }
                .padding(.horizontal, 7)
                .padding(.vertical, 3)
                .background(Theme.bgDark)
                .cornerRadius(4)
                .contentShape(Rectangle())
            }
            .buttonStyle(.plain)
            .help("Choose the model")
            .popover(isPresented: $showModelPicker, arrowEdge: .bottom) {
                ModelPickerView(vm: vm) { showModelPicker = false }
            }
            .frame(minWidth: 130, idealWidth: 160, maxWidth: 190)
            .layoutPriority(1)

            if vm.isSongwriterEnabled && vm.showSongwriterInHeader {
                Button(action: {
                    vm.showSongwriterPopover.toggle()
                    if vm.showSongwriterPopover {
                        vm.loadSongwriterSongs(allRevisions: true)
                    }
                }) {
                    HStack(spacing: 4) {
                        Image(systemName: "square.and.arrow.down")
                            .font(.system(size: 10))
                        Text("Songwriter")
                            .font(Theme.smallMedium)
                            .lineLimit(1)
                    }
                    .foregroundColor(vm.selectedSongwriterId == nil ? Theme.comment : Theme.purple)
                    .padding(.horizontal, 7)
                    .padding(.vertical, 3)
                    .background(Theme.bgDark)
                    .cornerRadius(4)
                }
                .buttonStyle(.plain)
                .frame(maxWidth: 130)
                .help("Import a ready song from Songwriter")
                .sheet(isPresented: $vm.showSongwriterPopover) {
                    SongwriterPopoverView(vm: vm)
                }
            }
            Spacer()


            if vm.showEtaHeader {
                // Stable ETA display. Fixed dimensions prevent countdown text from shifting controls.
                HStack(spacing: 5) {
                Image(systemName: vm.isGenerating ? "clock.fill" : "clock")
                    .font(.system(size: 11))
                    .foregroundColor(vm.isGenerating ? Theme.green : Theme.comment)
                VStack(alignment: .leading, spacing: 1) {
                    if vm.isGenerating {
                        Text(vm.isEtaOverrun
                             ? "\(vm.liveStage.isEmpty ? "Working" : vm.liveStage) • Finishing…"
                             : "\(vm.liveStage.isEmpty ? "Working" : vm.liveStage) \(Int(vm.liveProgressFraction * 100))% • \(StudioViewModel.humanDuration(vm.liveRemainingSeconds)) left")
                            .font(Theme.smallBold)
                            .foregroundColor(Theme.green)
                            .lineLimit(1)
                        Text(vm.isEtaOverrun
                             ? (vm.queuePending > 1 ? "Current over estimate • queued work follows" : "Current job exceeded historical estimate")
                             : (vm.queuePending > 1 ? "Next \(vm.nextFinishEtaString) • All \(vm.queueFinishEtaString)" : "Done \(vm.nextFinishEtaString)"))
                            .font(.system(size: 10, design: .monospaced))
                            .foregroundColor(Theme.fgDark)
                            .lineLimit(1)
                    } else if vm.isQueuePaused && vm.queuePending > 0 {
                        Text("Queue paused")
                            .font(Theme.smallBold)
                            .foregroundColor(Theme.yellow)
                        Text("~\(StudioViewModel.humanDuration(vm.queueRemainingSeconds)) remaining")
                            .font(.system(size: 10, design: .monospaced))
                            .foregroundColor(Theme.comment)
                            .lineLimit(1)
                    } else {
                        Text("ETA ~\(vm.preClickEtaString)")
                            .font(Theme.smallBold)
                            .foregroundColor(Theme.fgDark)
                        if vm.queuePending > 0 && !vm.queueFinishEtaString.isEmpty {
                            Text("Queue done \(vm.queueFinishEtaString)")
                                .font(.system(size: 10, design: .monospaced))
                                .foregroundColor(Theme.comment)
                                .lineLimit(1)
                        }
                    }
                }
            }
            .frame(width: 300, alignment: .leading)
            .padding(.horizontal, 7)
            .padding(.vertical, 3)
            .background(Theme.bgDark)
            .cornerRadius(4)
            }
            // Open Output Folder Button
            Button(action: {
                let outDir = UserDefaults.standard.string(forKey: "outputDirectory") ?? SetupManager.defaultOutputDirectory.path
                NSWorkspace.shared.open(URL(fileURLWithPath: outDir))
            }) {
                Image(systemName: "folder")
                    .font(Theme.small)
                    .foregroundColor(Theme.fgDark)
            }
            .buttonStyle(.plain)
            .help("Open Output Folder in Finder")

            // Settings Button
            Button(action: {
                vm.showSettingsSheet = true
            }) {
                Image(systemName: "gearshape")
                    .font(Theme.small)
                    .foregroundColor(Theme.fgDark)
            }
            .buttonStyle(.plain)
            .help("Settings (⌘,)")
            // Console Toggle Button (FR-001)
            Button(action: {
                withAnimation(.easeInOut(duration: 0.2)) {
                    vm.showConsole.toggle()
                }
            }) {
                HStack(spacing: 4) {
                    Image(systemName: "terminal")
                        .font(.system(size: 10))
                    Text("Console")
                        .font(Theme.small)
                    if !vm.logEntries.isEmpty {
                        Text("\(vm.logEntries.count)")
                            .font(.system(size: 9, design: .monospaced))
                            .padding(.horizontal, 4)
                            .padding(.vertical, 1)
                            .background(Theme.bgHighlight)
                            .cornerRadius(3)
                    }
                }
                .foregroundColor(vm.showConsole ? Theme.blue : Theme.comment)
                .padding(.horizontal, 6)
                .padding(.vertical, 3)
                .background(vm.showConsole ? Theme.bgHighlight : Theme.bgDark)
                .cornerRadius(4)
            }
            .buttonStyle(.plain)
            .keyboardShortcut("k", modifiers: .command)
            .help("Toggle Live Console (⌘K)")

            // Single primary action at the far right. Tokyo Night green = enqueue/go.
            Button(action: { vm.addToQueue() }) {
                HStack(spacing: 4) {
                    Image(systemName: "plus.rectangle.fill")
                        .font(.system(size: 10))
                    Text("Queue")
                        .font(Theme.smallBold)
                }
                .padding(.horizontal, 10)
                .padding(.vertical, 4)
                .background(Theme.green)
                .foregroundColor(Theme.bgDark)
                .cornerRadius(5)
            }
            .buttonStyle(.plain)
            .keyboardShortcut(.return, modifiers: .command)
            .help("Add current settings to the queue and process them (⌘↩)")

            // Queue management lives directly beside + Queue. Tokyo Night blue = navigation/info.
            Button(action: {
                if !vm.showQueuePopover { vm.flushEditingQueueJob() }
                vm.showQueuePopover.toggle()
            }) {
                HStack(spacing: 4) {
                    Image(systemName: "list.bullet.rectangle.fill")
                        .font(.system(size: 10))
                    if vm.queuePending > 0 {
                        Text("\(vm.queuePending)")
                            .font(Theme.smallBold)
                    }
                }
                .padding(.horizontal, 8)
                .padding(.vertical, 4)
                .background(Theme.blue)
                .foregroundColor(Theme.bgDark)
                .cornerRadius(5)
            }
            .buttonStyle(.plain)
            .help("Manage queue: pause, resume, remove, or clear jobs")
            .popover(isPresented: $vm.showQueuePopover, arrowEdge: .bottom) {
                QueuePopoverView(vm: vm)
            }
        }
        .padding(.horizontal, 10)
        .frame(height: 38)
        .frame(maxWidth: .infinity)
        .fixedSize(horizontal: false, vertical: true)
        .background(Theme.bgFloat)
    }
}

/// Downloaded models only. The active model stays visible even if hidden in Settings.
struct ModelPickerView: View {
    @ObservedObject var vm: StudioViewModel
    let dismiss: () -> Void
    @State private var hoveredId: String?

    private func sectionTitle(_ family: ModelFamily) -> String { family.displayName }

    var body: some View {
        VStack(alignment: .leading, spacing: 2) {
            ForEach(ModelFamily.allCases) { family in
                let models = ModelCatalog.models(for: family)
                    .filter { vm.availableModels.contains($0.id) && (vm.isModelDisplayed(id: $0.id) || $0.id == vm.selectedModel) }
                if !models.isEmpty {
                    Text(sectionTitle(family).uppercased())
                        .font(.system(size: 9, weight: .semibold))
                        .foregroundColor(Theme.comment)
                        .padding(.horizontal, 8)
                        .padding(.top, 6)
                    ForEach(models) { row($0) }
                }
            }
            if !vm.availableModels.isEmpty {
                Divider().background(Theme.border).padding(.vertical, 4)
            }
            Button {
                dismiss()
                vm.settingsTab = .models
                vm.showSettingsSheet = true
            } label: {
                Text("Manage Models in Settings…")
                    .font(Theme.smallMedium)
                    .foregroundColor(hoveredId == "settings" ? Theme.fg : Theme.fgDark)
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .padding(.horizontal, 8).padding(.vertical, 4)
                    .background(hoveredId == "settings" ? Theme.bgHighlight : Color.clear)
                    .cornerRadius(4)
                    .contentShape(Rectangle())
            }
            .buttonStyle(.plain)
            .onHover { hoveredId = $0 ? "settings" : (hoveredId == "settings" ? nil : hoveredId) }
        }
        .padding(8)
        .frame(width: 300)
        .background(Theme.bgFloat)
    }

    private func row(_ model: ModelDefinition) -> some View {
        let selected = vm.selectedModel == model.id
        let hovered = hoveredId == model.id
        return Button {
            vm.selectModel(id: model.id)
            dismiss()
        } label: {
            HStack(spacing: 6) {
                Image(systemName: "checkmark")
                    .font(.system(size: 10, weight: .bold))
                    .opacity(selected ? 1 : 0)
                Text(model.name).lineLimit(1)
                if model.recommended {
                    Text("★").foregroundColor(Theme.yellow)
                }
                Spacer(minLength: 8)
                Text("Ready")
                    .font(Theme.small)
                    .foregroundColor(selected ? Theme.green : Theme.comment)
            }
            .font(Theme.smallMedium)
            .foregroundColor(selected ? Theme.green : Theme.fg)
            .padding(.horizontal, 8).padding(.vertical, 4)
            .background(selected ? Theme.green.opacity(hovered ? 0.2 : 0.12) : (hovered ? Theme.bgHighlight : Color.clear))
            .cornerRadius(4)
            .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .accessibilityAddTraits(selected ? .isSelected : [])
        .onHover { hoveredId = $0 ? model.id : (hoveredId == model.id ? nil : hoveredId) }
    }
}
