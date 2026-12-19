import SwiftUI
import AppKit

public struct AudioPlayerBarView: View {
    @ObservedObject var vm: StudioViewModel
    @ObservedObject private var net: NetAudioController
    @State private var castExpanded = false
    // Seek drag state: show the target position while dragging, commit on release.
    @State private var seekDragging = false
    @State private var seekTarget: Double = 0

    public init(vm: StudioViewModel) {
        self.vm = vm
        self._net = ObservedObject(wrappedValue: vm.netAudio)
    }

    /// Player-bar label. VST3 previews play from a temp file, so show the track and
    /// plugin name instead of the temp filename.
    private var playingLabel: String {
        guard let path = vm.currentPlayingFile else { return "No track loaded" }
        let name = URL(fileURLWithPath: path).lastPathComponent
        if name.hasPrefix("musicstudio_preview_"), let track = vm.selectedTrack {
            return "\(track.historyTitle) · \(vm.loadedPlugin?.name ?? "effect") preview"
        }
        if let track = vm.selectedTrack, track.output_file == path { return track.historyTitle }
        return vm.history.first { $0.output_file == path }?.historyTitle ?? "Untitled"
    }

    public var body: some View {
        VStack(spacing: 0) {
            if vm.isCasting {
                castingBanner
            }
            playerRow
            if let error = vm.playbackError {
                Text(error)
                    .font(Theme.small)
                    .foregroundStyle(Theme.red)
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .padding(.horizontal, 12)
                    .padding(.bottom, 8)
            }
        }
        .background(Theme.bgFloat)
        .cornerRadius(8)
        .overlay(RoundedRectangle(cornerRadius: 8).stroke(
            vm.isCasting ? Theme.green.opacity(0.5) : Theme.border, lineWidth: 1))
    }

    // MARK: - Casting banner (point 5)

    private var castingBanner: some View {
        VStack(alignment: .leading, spacing: 0) {
            Button(action: { withAnimation(.easeInOut(duration: 0.15)) { castExpanded.toggle() } }) {
                HStack(spacing: 8) {
                    Image(systemName: castStateIcon)
                        .font(.system(size: 12))
                        .foregroundColor(castStateColor)
                    Text(castHeadline)
                        .font(Theme.smallBold)
                        .foregroundColor(Theme.fg)
                        .lineLimit(1)
                    if let proto = net.activeProtocolLabel {
                        Text(proto.uppercased())
                            .font(.system(size: 9, weight: .bold))
                            .foregroundColor(castStateColor)
                            .padding(.horizontal, 5).padding(.vertical, 1)
                            .background(castStateColor.opacity(0.15))
                            .cornerRadius(3)
                    }
                    Spacer()
                    if net.state == .connecting || net.state == .reconnecting {
                        ProgressView().controlSize(.small)
                    }
                    Image(systemName: castExpanded ? "chevron.up" : "chevron.down")
                        .font(.system(size: 9))
                        .foregroundColor(Theme.comment)
                }
                .contentShape(Rectangle())
            }
            .buttonStyle(.plain)

            if castExpanded {
                VStack(alignment: .leading, spacing: 4) {
                    castDetailRow("Receiver", net.activeReceiverName ?? "—")
                    if let model = net.activeReceiverModel, !model.isEmpty {
                        castDetailRow("Model", model)
                    }
                    castDetailRow("Protocol", net.activeProtocolLabel ?? "—")
                    if let host = net.activeHost { castDetailRow("Address", host) }
                    if !net.castingTitle.isEmpty { castDetailRow("Track", net.castingTitle) }
                    castDetailRow("Status", net.statusDetail.isEmpty ? net.state.rawValue : net.statusDetail)
                    if net.state == .streaming || net.state == .reconnecting {
                        HStack(spacing: 8) {
                            Text("Volume").font(.system(size: 10)).foregroundColor(Theme.comment)
                                .frame(width: 64, alignment: .leading)
                            Image(systemName: "speaker.fill").font(.system(size: 9)).foregroundColor(Theme.comment)
                            Slider(value: Binding(get: { net.activeVolume },
                                                  set: { vm.netAudio.setVolume($0) }), in: 0...1)
                                .tint(Theme.green)
                            Text("\(Int(net.activeVolume * 100))%")
                                .font(Theme.mono).foregroundColor(Theme.comment)
                                .frame(width: 34, alignment: .trailing)
                        }
                    }
                    Button(action: { vm.stopCasting() }) {
                        Text("Stop casting · play locally")
                            .font(Theme.small).foregroundColor(Theme.red)
                    }
                    .buttonStyle(.plain)
                    .padding(.top, 2)
                }
                .padding(.top, 6)
            }
        }
        .padding(.horizontal, 12)
        .padding(.vertical, 8)
        .background(castStateColor.opacity(0.06))
    }

    private func castDetailRow(_ label: String, _ value: String) -> some View {
        HStack(spacing: 8) {
            Text(label).font(.system(size: 10)).foregroundColor(Theme.comment)
                .frame(width: 64, alignment: .leading)
            Text(value).font(Theme.mono).foregroundColor(Theme.fg).lineLimit(1)
            Spacer()
        }
    }

    private var castHeadline: String {
        switch net.state {
        case .streaming: return "Casting to \(net.activeReceiverName ?? "receiver")"
        case .connecting: return "Connecting to \(net.activeReceiverName ?? "receiver")…"
        case .reconnecting: return "Reconnecting to \(net.activeReceiverName ?? "receiver")…"
        case .error: return "Casting error"
        default: return "Network output"
        }
    }

    private var castStateIcon: String {
        net.state == .error ? "exclamationmark.triangle.fill" : "airplayaudio"
    }

    private var castStateColor: Color {
        switch net.state {
        case .streaming: return Theme.green
        case .connecting, .reconnecting: return Theme.yellow
        case .error: return Theme.red
        default: return Theme.comment
        }
    }

    private var playerRow: some View {
        HStack(spacing: 12) {
            Button(action: { vm.previousTrack() }) {
                Image(systemName: "backward.fill")
                    .font(Theme.small)
                    .foregroundColor(vm.history.isEmpty ? Theme.comment : Theme.fg)
                    .frame(width: 24, height: 24)
            }
            .buttonStyle(.plain)
            .disabled(vm.history.isEmpty)
            .help("Previous track")

            Button(action: {
                vm.togglePlayPause()
            }) {
                Image(systemName: vm.isPlayingAudio ? "pause.fill" : "play.fill")
                    .font(Theme.body)
                    .foregroundColor(vm.currentPlayingFile == nil ? Theme.comment : Theme.green)
                    .frame(width: 30, height: 30)
                    .background(Theme.bgHighlight)
                    .cornerRadius(15)
            }
            .buttonStyle(.plain)
            .disabled(vm.currentPlayingFile == nil && vm.history.isEmpty)

            Button(action: { vm.nextTrack() }) {
                Image(systemName: "forward.fill")
                    .font(Theme.small)
                    .foregroundColor(vm.history.isEmpty ? Theme.comment : Theme.fg)
                    .frame(width: 24, height: 24)
            }
            .buttonStyle(.plain)
            .disabled(vm.history.isEmpty)
            .help("Next track")

            // Plugin bypass toggle, visible only when a live plugin is loaded. Flips
            // processing on/off mid-track without disturbing the playhead or a cast
            // session.
            if vm.pluginLiveActive {
                Button(action: { vm.toggleEffectBypass() }) {
                    Image(systemName: vm.effectBypassed ? "powerplug" : "powerplug.fill")
                        .font(Theme.small)
                        .foregroundColor(vm.effectBypassed ? Theme.comment : Theme.purple)
                        .frame(width: 24, height: 24)
                }
                .buttonStyle(.plain)
                .help(vm.effectBypassed ? "Effect bypassed — click to enable"
                                        : "Effect active — click to bypass")
            }

            Text(playingLabel)
                .font(Theme.smallMedium)
                .foregroundColor(vm.currentPlayingFile == nil ? Theme.comment : Theme.fg)
                .lineLimit(1)
                .frame(maxWidth: 180, alignment: .leading)

            Text(formatTime(seekDragging ? seekTarget : vm.audioProgress))
                .font(Theme.mono)
                .foregroundColor(seekDragging ? Theme.yellow : Theme.comment)

            Slider(
                value: Binding(
                    get: { seekDragging ? seekTarget : vm.audioProgress },
                    set: { seekTarget = $0 }
                ),
                in: 0...max(vm.audioDuration, 1.0),
                onEditingChanged: { editing in
                    if editing {
                        seekDragging = true
                        seekTarget = vm.audioProgress
                        vm.beginSeek()
                    } else {
                        // Commit exactly one seek on release.
                        seekDragging = false
                        vm.endSeek(to: seekTarget)
                    }
                }
            )
            .tint(Theme.green)
            .disabled(vm.currentPlayingFile == nil)

            Text(formatTime(vm.audioDuration))
                .font(Theme.mono)
                .foregroundColor(Theme.comment)

            if let path = vm.currentPlayingFile {
                Button(action: {
                    NSWorkspace.shared.selectFile(path, inFileViewerRootedAtPath: "")
                }) {
                    Image(systemName: "folder")
                        .font(Theme.small)
                        .foregroundColor(Theme.blue)
                }
                .buttonStyle(.plain)
                .help("Reveal track in Finder")
            }

            // Output Folder Reveal
            Button(action: {
                let outDir = UserDefaults.standard.string(forKey: "outputDirectory") ?? SetupManager.defaultOutputDirectory.path
                NSWorkspace.shared.open(URL(fileURLWithPath: outDir))
            }) {
                Image(systemName: "tray.and.arrow.down")
                    .font(Theme.small)
                    .foregroundColor(Theme.comment)
            }
            .buttonStyle(.plain)
            .help("Open Output Folder")

            CastButton(vm: vm)
        }
        .padding(.horizontal, 12)
        .padding(.vertical, 8)
    }
}

public struct OutputAndHistoryView: View {
    @ObservedObject var vm: StudioViewModel
    @State private var selectedSongBench: SongBenchEvaluation? = nil

    public init(vm: StudioViewModel) {
        self.vm = vm
    }

    public var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            HStack {
                HStack(spacing: 6) {
                    Image(systemName: "clock.arrow.circlepath")
                        .foregroundColor(Theme.purple)
                    Text("GENERATION HISTORY")
                        .font(Theme.smallBold)
                        .foregroundColor(Theme.comment)
                }

                Spacer()

                Text("\(vm.history.count) tracks")
                    .font(Theme.small)
                    .foregroundColor(Theme.comment)

                Menu {
                    Button("Delete tracks shorter than 90 seconds", role: .destructive) {
                        let shortTracks = DB.shared.fetchGenerations(limit: -1).filter {
                            guard let duration = $0.audio_duration else { return false }
                            return duration > 0 && duration < 90
                        }
                        for track in shortTracks { vm.deleteGeneration(track) }
                    }
                } label: {
                    Image(systemName: "ellipsis.circle")
                }
                .menuStyle(.borderlessButton)
                .accessibilityLabel("History actions")

                Button(action: {
                    let outDir = UserDefaults.standard.string(forKey: "outputDirectory") ?? SetupManager.defaultOutputDirectory.path
                    NSWorkspace.shared.open(URL(fileURLWithPath: outDir))
                }) {
                    Image(systemName: "folder")
                        .font(Theme.small)
                        .foregroundColor(Theme.blue)
                }
                .buttonStyle(.plain)
                .help("Open Output Folder in Finder")
            }

            historyTable
                .frame(minHeight: 180, maxHeight: .infinity)
                .overlay {
                    if vm.history.isEmpty {
                        Text("Add a song to the queue to render your first track.")
                            .font(Theme.small)
                            .foregroundColor(Theme.comment)
                            .allowsHitTesting(false)
                    }
                }


            // Audio Player Bar
            AudioPlayerBarView(vm: vm)
        }
        .padding(12)
        .background(Theme.bgFloat)
        .cornerRadius(8)
        .overlay(RoundedRectangle(cornerRadius: 8).stroke(Theme.border, lineWidth: 1))
    }

    // Keep header and row widths identical; only Title grows with the available space.
    private enum Col {
        static let actions: CGFloat = 78
        static let model: CGFloat = 85
        static let eval: CGFloat = 54
        static let score: CGFloat = 46
        static let duration: CGFloat = 64
        static let size: CGFloat = 60
        static let created: CGFloat = 124
        static let fixedWidth = actions + model + eval + score + duration + size + created
    }

    private var historyTable: some View {
        GeometryReader { geometry in
            let titleWidth = max(100, geometry.size.width - Col.fixedWidth)
            ScrollView(.horizontal) {
                VStack(spacing: 0) {
                    tableHeader(titleWidth: titleWidth)
                    Divider().background(Theme.border)
                    ScrollView {
                        LazyVStack(spacing: 0) {
                            ForEach(vm.history) { item in
                                historyRow(item, titleWidth: titleWidth)
                                Divider().background(Theme.border.opacity(0.45))
                            }
                        }
                    }
                }
                .frame(width: titleWidth + Col.fixedWidth, height: geometry.size.height, alignment: .top)
            }
        }
        .font(Theme.small)
        .foregroundColor(Theme.fgDark)
        .background(Theme.bgDark)
        .cornerRadius(5)
        .overlay(RoundedRectangle(cornerRadius: 5).stroke(Theme.border, lineWidth: 1))
    }

    private func tableHeader(titleWidth: CGFloat) -> some View {
        HStack(spacing: 0) {
            Text("Actions").frame(width: Col.actions, alignment: .center)
            sortHeader("Title", keyPath: \.historyTitle, width: titleWidth)
            sortHeader("Model", keyPath: \.historyModelName, width: Col.model)
            sortHeader("Eval", keyPath: \.historyEvalScore, width: Col.eval)
            sortHeader("Score", keyPath: \.historyScore, width: Col.score)
            sortHeader("Duration", keyPath: \.historyDuration, width: Col.duration)
            sortHeader("Size", keyPath: \.size_mb, width: Col.size)
            sortHeader("Created", keyPath: \.timestamp, width: Col.created)
        }
        .font(.system(size: 10, weight: .semibold))
        .foregroundColor(Theme.comment)
        .frame(height: 26)
        .background(Theme.bgFloat)
    }

    private func sortHeader<Value: Comparable>(
        _ title: String, keyPath: KeyPath<GenerationHistoryItem, Value>, width: CGFloat
    ) -> some View {
        let current = vm.historySortOrder.first
        let isSorted = current?.keyPath == keyPath
        return Button {
            let order: SortOrder = isSorted && current?.order == .forward ? .reverse : .forward
            vm.historySortOrder = [KeyPathComparator(keyPath, order: order)]
        } label: {
            HStack(spacing: 3) {
                Text(title).lineLimit(1)
                if isSorted {
                    Image(systemName: current?.order == .reverse ? "chevron.down" : "chevron.up")
                        .font(.system(size: 7, weight: .bold))
                }
            }
            .foregroundColor(isSorted ? Theme.purple : Theme.comment)
            .padding(.horizontal, 4)
            .frame(width: width, alignment: .leading)
            .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
    }

    private func historyRow(_ item: GenerationHistoryItem, titleWidth: CGFloat) -> some View {
        let adapters = [item.lora].compactMap { $0 }
        return HStack(spacing: 0) {
            rowActions(item).padding(.horizontal, 4).frame(width: Col.actions)
            titleCell(item)
                .padding(.horizontal, 4)
                .frame(width: titleWidth, alignment: .leading)
            Text(([item.historyModelName] + adapters.map(\.name)).joined(separator: " + "))
                .foregroundColor(ModelFamily.of(modelId: item.model)?.accentColor ?? Theme.cyan)
                .lineLimit(1)
                .help(([item.model] + adapters.map { "\($0.id) \($0.strengths)" }).joined(separator: "\n"))
                .padding(.horizontal, 4)
                .frame(width: Col.model, alignment: .leading)
            evaluationPill(item).frame(width: Col.eval, alignment: .leading)
            UserScoreCell(rating: item.user_rating) { rating in
                vm.setUserRating(rating, for: item)
            }
            .id(item.id)
            .padding(.horizontal, 4)
            .frame(width: Col.score)
            Text(item.audio_duration.map(formatTime) ?? "—")
                .help(item.audio_duration == nil ? "Audio length not measured yet"
                      : (item.timeWishSeconds.map { "Time wish: \(Int($0))s" }
                         ?? (StudioViewModel.setsOwnLength(item.model) ? "The engine sets its own length"
                                                                      : "Requested \(Int(item.duration))s")))
                .monospacedDigit()
                .padding(.horizontal, 4)
                .frame(width: Col.duration, alignment: .leading)
            Text(String(format: "%.1f MB", item.size_mb))
                .monospacedDigit()
                .padding(.horizontal, 4)
                .frame(width: Col.size, alignment: .leading)
            Text(item.timestamp)
                .font(.system(size: 10, design: .monospaced))
                .lineLimit(1)
                .help(item.timestamp)
                .padding(.horizontal, 4)
                .frame(width: Col.created, alignment: .leading)
        }
        .padding(.vertical, 4)
        .background(vm.selectedTrack?.id == item.id ? Theme.bgHighlight
                    : (vm.currentPlayingFile == item.output_file ? Theme.green.opacity(0.08) : Theme.bgDark))
        .contentShape(Rectangle())
        .onTapGesture { vm.selectTrack(item) }
        .accessibilityElement(children: .contain)
    }

    private func titleCell(_ item: GenerationHistoryItem) -> some View {
        VStack(alignment: .leading, spacing: 2) {
            Text(item.historyTitle)
                .foregroundColor(vm.currentPlayingFile == item.output_file ? Theme.green : Theme.fg)
                .lineLimit(1)
                .help(item.output_file)
            Button {
                vm.lockedSeedString = String(item.seed)
                vm.isSeedLocked = true
                NSPasteboard.general.clearContents()
                NSPasteboard.general.setString(String(item.seed), forType: .string)
                vm.appendLog(component: .ui, level: .info, message: "Reused seed #\(item.seed) from generation", detail: "seed=\(item.seed)")
            } label: {
                Text(verbatim: String(item.seed))
                    .font(Theme.mono)
                    .foregroundColor(Theme.blue)
            }
            .buttonStyle(.plain)
            .help("Copy and lock seed " + String(item.seed))
        }
    }

    private func rowActions(_ item: GenerationHistoryItem) -> some View {
        HStack(spacing: 5) {
            Button {
                if vm.currentPlayingFile == item.output_file && vm.isPlayingAudio {
                    vm.togglePlayPause()
                } else {
                    vm.selectTrack(item)
                    vm.playAudio(path: item.output_file)
                }
            } label: {
                Image(systemName: vm.currentPlayingFile == item.output_file && vm.isPlayingAudio
                      ? "pause.fill" : "play.fill")
                    .foregroundColor(Theme.green)
            }
            .help("Play / pause")
            .accessibilityLabel("Play / pause")

            Button {
                vm.loadFromHistory(item)
            } label: {
                Image(systemName: "arrow.uturn.left")
                    .foregroundColor(Theme.blue)
            }
            .help("Reload this song's settings into the Create tab")
            .accessibilityLabel("Reload settings")

            Button {
                NSWorkspace.shared.selectFile(item.output_file, inFileViewerRootedAtPath: "")
            } label: {
                Image(systemName: "folder")
                    .foregroundColor(Theme.cyan)
            }
            .help("Reveal file in Finder")
            .accessibilityLabel("Reveal file")

            Button {
                vm.deleteGeneration(item)
            } label: {
                Image(systemName: "trash")
                    .foregroundColor(Theme.red)
            }
            .help("Delete track")
            .accessibilityLabel("Delete track")
        }
        .font(.system(size: 12))
        .buttonStyle(.plain)
    }
    @ViewBuilder
    private func evaluationPill(_ item: GenerationHistoryItem) -> some View {
        let evaluation = item.songbench
        let progress = Int(item.id).flatMap { vm.evalProgress[$0] }
        let isBusy = vm.isEvaluationRunning
        let retryHelp = !vm.isSongBenchInstalled ? "Install SongBench in Settings › Plugins"
            : isBusy ? "Another evaluation is already running" : "Run SongBench evaluation"

        Button(action: {
            if evaluation?.status == "completed" {
                selectedSongBench = evaluation
            } else if !isBusy {
                vm.evaluateGeneration(item)
            }
        }) {
            HStack(spacing: 3) {
                if progress != nil {
                    ProgressView()
                        .controlSize(.mini)
                        .frame(width: 10, height: 10)
                } else if evaluation?.status != "completed" {
                    Image(systemName: evaluationIcon(evaluation))
                        .font(.system(size: 8, weight: .bold))
                }
                Text(progress ?? evaluationLabel(evaluation))
                    .font(.system(size: 9, weight: .bold))
            }
            .foregroundColor(evaluationColor(evaluation))
            .padding(.horizontal, 5)
            .padding(.vertical, 1)
            .background(evaluationColor(evaluation).opacity(0.15))
            .cornerRadius(3)
        }
        .buttonStyle(.plain)
        .disabled(isBusy && evaluation?.status != "completed")
        .help(evaluation?.status == "completed" ? "Click to view all seven SongBench scores" : (isBusy ? retryHelp : (evaluation?.status == "failed" ? (evaluation?.error ?? retryHelp) : retryHelp)))
        .popover(isPresented: Binding(
            get: { selectedSongBench?.generationId == evaluation?.generationId && evaluation?.status == "completed" },
            set: { if !$0 { selectedSongBench = nil } }
        ), arrowEdge: .bottom) {
            if let score = selectedSongBench {
                SongBenchPopoverView(evaluation: score)
            }
        }
    }

    private func evaluationIcon(_ evaluation: SongBenchEvaluation?) -> String {
        switch evaluation?.status {
        case "failed": return "exclamationmark.triangle.fill"
        default: return "chart.bar.xaxis"
        }
    }

    private func evaluationLabel(_ evaluation: SongBenchEvaluation?) -> String {
        switch evaluation?.status {
        case "failed": return "Eval failed"
        case "completed": return String(format: "%.1f", evaluation?.overall ?? 0)
        default: return "Eval"
        }
    }

    private func evaluationColor(_ evaluation: SongBenchEvaluation?) -> Color {
        guard evaluation?.status == "completed", let overall = evaluation?.overall else {
            return evaluation?.status == "failed" ? Theme.red : Theme.purple
        }
        if overall >= 8 { return Theme.green }
        if overall >= 6 { return Theme.yellow }
        return Theme.orange
    }
}

private struct SongBenchPopoverView: View {
    let evaluation: SongBenchEvaluation

    private var dimensions: [(String, String, Double?)] {
        let instrumentalIcon = NSImage(systemSymbolName: "guitars.fill", accessibilityDescription: nil) == nil ? "pianokeys" : "guitars.fill"
        return [
            ("Melody", "music.note", evaluation.melody),
            ("Arrangement", "square.stack.3d.up.fill", evaluation.arrangement),
            ("Musicality", "sparkles", evaluation.musicality),
            ("Vocal", "mic.fill", evaluation.vocal),
            ("Instrumental", instrumentalIcon, evaluation.instrumental),
            ("Mixing", "slider.horizontal.3", evaluation.mixing),
            ("Structure", "rectangle.3.group.fill", evaluation.structure),
        ]
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            HStack {
                Image(systemName: "star.fill").foregroundColor(Theme.yellow)
                Text("SongBench").font(Theme.bodyBold).foregroundColor(Theme.fg)
                Spacer()
                Text(String(format: "%.1f/10", evaluation.overall ?? 0))
                    .font(.system(size: 18, weight: .bold, design: .rounded))
                    .foregroundColor(overallColor)
            }
            ForEach(dimensions, id: \.0) { name, icon, value in
                HStack(spacing: 7) {
                    Image(systemName: icon)
                        .font(.system(size: 10))
                        .foregroundColor(Theme.purple)
                        .frame(width: 14)
                    Text(name).font(Theme.small).foregroundColor(Theme.fgDark).frame(width: 72, alignment: .leading)
                    GeometryReader { proxy in
                        ZStack(alignment: .leading) {
                            Capsule().fill(Theme.bgHighlight)
                            Capsule().fill(Theme.purple).frame(width: proxy.size.width * CGFloat((value ?? 0) / 10.0))
                        }
                    }
                    .frame(height: 6)
                    Text(String(format: "%.2f", value ?? 0))
                        .font(Theme.mono)
                        .foregroundColor(Theme.fg)
                        .frame(width: 34, alignment: .trailing)
                }
            }
            Text("\(evaluation.evaluatorVersion) · \(evaluation.device ?? "unknown") · \(String(format: "%.1fs", evaluation.elapsedSec))")
                .font(.system(size: 9, design: .monospaced))
                .foregroundColor(Theme.comment)
        }
        .padding(14)
        .frame(width: 320)
        .background(Theme.bgFloat)
        .overlay(RoundedRectangle(cornerRadius: 8).stroke(Theme.border, lineWidth: 1))
    }

    private var overallColor: Color {
        let overall = evaluation.overall ?? 0
        if overall >= 8 { return Theme.green }
        if overall >= 6 { return Theme.yellow }
        return Theme.orange
    }
}

/// Minutes and seconds, truncated like the player bar so both show the same length.
fileprivate func formatTime(_ sec: Double) -> String {
    let m = Int(sec) / 60
    let s = Int(sec) % 60
    return String(format: "%d:%02d", m, s)
}

private extension GenerationHistoryItem {
    var historyTitle: String { title ?? "Untitled" }
    var historyModelName: String { model.components(separatedBy: ":").last ?? model }
    // Missing values sort before rated tracks ascending, after them descending.
    var completedEvalScore: Double? { songbench?.status == "completed" ? songbench?.overall : nil }
    var historyEvalScore: Double { completedEvalScore ?? -.infinity }
    var historyScore: Double { user_rating ?? -.infinity }
    var historyDuration: Double { audio_duration ?? -1 }
}

/// Score cell: the listener's own rating, 0.0-10.0, separate from the Eval (SongBench)
/// score. Clicking it turns the cell into an input box; Return or clicking away saves,
/// Escape cancels, and a blank box clears it. Invalid input is never saved: Return keeps
/// the box open, clicking away restores the saved value.
private struct UserScoreCell: View {
    let rating: Double?
    let save: (Double?) -> Void
    @State private var isEditing = false
    @State private var text = ""
    @FocusState private var focused: Bool

    private var trimmed: String { text.trimmingCharacters(in: .whitespaces) }
    private var entered: Double? {
        guard let value = Double(trimmed), UserRating.isValid(value) else { return nil }
        return (value * 10).rounded() / 10
    }
    /// Blank is valid: saving it clears the rating.
    private var isValid: Bool { trimmed.isEmpty || entered != nil }

    var body: some View {
        if isEditing {
            TextField("0.0", text: $text)
                .textFieldStyle(.plain)
                .monospacedDigit()
                .padding(.horizontal, 3)
                .padding(.vertical, 2)
                .background(Theme.bgFloat)
                .cornerRadius(3)
                .overlay(RoundedRectangle(cornerRadius: 3).stroke(isValid ? Theme.blue : Theme.red, lineWidth: 1))
                .foregroundColor(isValid ? Theme.yellow : Theme.red)
                .focused($focused)
                .accessibilityLabel("Your score")
                .help(isValid ? "Your score, 0.0–10.0. Return saves, Escape cancels, blank clears it."
                      : "Enter a number from 0.0 to 10.0 with at most one decimal.")
                .onAppear { DispatchQueue.main.async { focused = true } }
                .onSubmit { if isValid { finish(saving: true) } }
                .onExitCommand { finish(saving: false) }
                .onChange(of: focused) { _, isFocused in
                    if !isFocused && isEditing { finish(saving: isValid) }
                }
        } else {
            Button(action: begin) {
                Text(rating.map { String(format: "%.1f", $0) } ?? "—")
                    .monospacedDigit()
                    .foregroundColor(rating == nil ? Theme.comment : Theme.yellow)
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .contentShape(Rectangle())
            }
            .buttonStyle(.plain)
            .accessibilityLabel("Score")
            .help(rating.map { String(format: "Your score %.1f, also saved in the MP3. Click to edit.", $0) }
                  ?? "Click to add your score (0.0–10.0).")
        }
    }

    private func begin() {
        text = rating.map { String(format: "%g", $0) } ?? ""
        isEditing = true
    }

    private func finish(saving: Bool) {
        guard isEditing else { return }
        isEditing = false
        if saving, entered != rating { save(entered) }
    }
}
