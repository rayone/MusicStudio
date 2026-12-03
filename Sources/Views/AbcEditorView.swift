import SwiftUI
import AppKit
import UniformTypeIdentifiers

public struct AbcEditorView: View {
    @ObservedObject var vm: StudioViewModel
    @State private var isDropTargeted = false
    @State private var manualExpanded = false

    public init(vm: StudioViewModel) {
        self.vm = vm
    }

    private var hasScore: Bool {
        !vm.abcScoreText.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
    }

    private var isExpanded: Bool {
        hasScore || manualExpanded || vm.isComposingScore || vm.isTranscribingCover
    }

    public var body: some View {
        VStack(alignment: .leading, spacing: 6) {
            headerBar

            if isExpanded {
                ResizableEditor(
                    text: $vm.abcScoreText,
                    height: $vm.abcEditorHeight,
                    minHeight: 40,
                    maxHeight: 600,
                    defaultHeight: 60,
                    dimmed: vm.cotMode == .off && !hasScore
                )

                statusFooter
            }
        }
        .padding(.horizontal, 10)
        .padding(.vertical, isExpanded ? 8 : 6)
        .background(Theme.bgFloat)
        .cornerRadius(8)
        .overlay(
            RoundedRectangle(cornerRadius: 8)
                .stroke(isDropTargeted ? Theme.cyan : Theme.border, lineWidth: isDropTargeted ? 1.5 : 1)
        )
        .onDrop(of: [.fileURL], isTargeted: $isDropTargeted) { providers in
            handleDrop(providers)
        }
    }

    private var headerBar: some View {
        HStack(spacing: 8) {
            Button(action: {
                if !hasScore { manualExpanded.toggle() }
            }) {
                HStack(spacing: 5) {
                    Image(systemName: "music.quarternote.3")
                        .foregroundColor(hasScore ? Theme.green : Theme.yellow)
                        .font(.system(size: 11))
                    Text("ABC SCORE")
                        .font(Theme.smallBold)
                        .foregroundColor(Theme.comment)
                    if hasScore {
                        Text("(\(vm.abcScoreText.count) chars)")
                            .font(Theme.small)
                            .foregroundColor(Theme.green)
                    }
                }
            }
            .buttonStyle(.plain)

            Spacer(minLength: 4)

            // 1. Cover Audio upload
            if vm.isTranscribingCover {
                HStack(spacing: 4) {
                    ProgressView().controlSize(.mini)
                    Text(vm.activeCoverActivityText ?? "Transcribing…")
                        .font(Theme.small)
                        .foregroundColor(Theme.cyan)
                        .lineLimit(1)
                    if !vm.isInstallingTranscribe {
                        Button(action: { vm.cancelCoverTranscription() }) {
                            Image(systemName: "xmark.circle.fill")
                                .font(.system(size: 10))
                                .foregroundColor(Theme.red)
                        }
                        .buttonStyle(.plain)
                    }
                }
            } else {
                Button(action: { vm.promptCoverFromAudio(task: "melody-full") }) {
                    Label("Cover Audio…", systemImage: "waveform.badge.plus")
                        .font(Theme.small)
                }
                .buttonStyle(.plain)
                .foregroundColor(Theme.cyan)
                .disabled(vm.isComposingScore)
                .help("Upload an audio file (.mp3, .wav, .m4a, .flac) or drop it here to transcribe its melody & lyrics")
            }

            // 2. Compose Score Only (`studio.py plan`)
            if vm.isComposingScore {
                Button(action: { vm.cancelComposeScore() }) {
                    Label("Stop", systemImage: "stop.circle.fill")
                        .font(Theme.small)
                }
                .buttonStyle(.plain)
                .foregroundColor(Theme.red)
                .help("Stop symbolic score composition")
            } else {
                Button(action: { vm.composeScoreOnly() }) {
                    Label("Compose", systemImage: "sparkles")
                        .font(Theme.small)
                }
                .buttonStyle(.plain)
                .foregroundColor(Theme.purple)
                .disabled(vm.isGenerating || vm.isTranscribingCover)
                .help("Compose only the symbolic ABC score and lock the seed before rendering audio")
            }

            // 3. Import .abc / audio
            Button(action: {
                let panel = NSOpenPanel()
                panel.allowedContentTypes = []
                panel.allowsMultipleSelection = false
                panel.prompt = "Load Score or Audio"
                if panel.runModal() == .OK, let url = panel.url {
                    handleFileURL(url)
                }
            }) {
                Label("Import", systemImage: "square.and.arrow.down")
                    .font(Theme.small)
            }
            .buttonStyle(.plain)
            .foregroundColor(Theme.blue)
            .help("Import a .abc score file or an audio track")

            if hasScore {
                Button(action: {
                    let panel = NSSavePanel()
                    panel.nameFieldStringValue = "song.abc"
                    panel.prompt = "Export Score"
                    if panel.runModal() == .OK, let url = panel.url {
                        try? vm.abcScoreText.write(to: url, atomically: true, encoding: .utf8)
                    }
                }) {
                    Text("Export")
                        .font(Theme.small)
                }
                .buttonStyle(.plain)
                .foregroundColor(Theme.blue)

                Button(action: {
                    NSPasteboard.general.clearContents()
                    NSPasteboard.general.setString(vm.abcScoreText, forType: .string)
                }) {
                    Text("Copy")
                        .font(Theme.small)
                }
                .buttonStyle(.plain)
                .foregroundColor(Theme.blue)

                Button(action: {
                    vm.abcScoreText = ""
                    manualExpanded = false
                }) {
                    Text("Clear")
                        .font(Theme.small)
                }
                .buttonStyle(.plain)
                .foregroundColor(Theme.comment)
            } else {
                Button(action: { manualExpanded.toggle() }) {
                    HStack(spacing: 2) {
                        Text(manualExpanded ? "Hide" : "Edit")
                        Image(systemName: manualExpanded ? "chevron.up" : "chevron.down")
                            .font(.system(size: 8, weight: .semibold))
                    }
                    .font(Theme.small)
                    .foregroundColor(Theme.comment)
                }
                .buttonStyle(.plain)
                .help(manualExpanded ? "Collapse empty ABC editor" : "Open ABC editor to type or paste notation manually")
            }
        }
    }

    @ViewBuilder
    private var statusFooter: some View {
        if vm.isComposingScore {
            HStack(spacing: 6) {
                ProgressView().controlSize(.mini)
                Text("Composing symbolic ABC score…")
                    .font(Theme.small)
                    .foregroundColor(Theme.purple)
                    .lineLimit(1)
                Spacer()
            }
        } else if hasScore {
            HStack(spacing: 6) {
                Image(systemName: vm.cotMode == .off ? "exclamationmark.circle.fill" : "checkmark.circle.fill")
                    .foregroundColor(vm.cotMode == .off ? Theme.yellow : Theme.green)
                    .font(.system(size: 10))
                Text(vm.cotMode == .off
                     ? "Planning is Off — Add to Queue will switch Planning to Melody to render this score"
                     : "Active score — rendered via Planning: \(vm.cotMode.displayName)")
                    .font(Theme.small)
                    .foregroundColor(vm.cotMode == .off ? Theme.yellow : Theme.green)
                    .lineLimit(1)
                Spacer()
            }
        }
    }

    private func handleFileURL(_ url: URL) {
        let ext = url.pathExtension.lowercased()
        if StudioViewModel.supportedCoverAudioExtensions.contains(ext) {
            vm.transcribeCoverAudio(url: url, task: "melody-full", language: vm.coverLanguage)
        } else if let text = try? String(contentsOf: url, encoding: .utf8) {
            vm.abcScoreText = text
        }
    }

    private func handleDrop(_ providers: [NSItemProvider]) -> Bool {
        guard let provider = providers.first(where: { $0.hasItemConformingToTypeIdentifier(UTType.fileURL.identifier) }) else {
            return false
        }
        provider.loadItem(forTypeIdentifier: UTType.fileURL.identifier, options: nil) { item, _ in
            let url: URL?
            if let data = item as? Data {
                url = URL(dataRepresentation: data, relativeTo: nil)
            } else if let direct = item as? URL {
                url = direct
            } else {
                url = nil
            }
            guard let fileURL = url else { return }
            DispatchQueue.main.async {
                handleFileURL(fileURL)
            }
        }
        return true
    }
}
