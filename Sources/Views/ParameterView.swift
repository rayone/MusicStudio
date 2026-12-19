import SwiftUI
import AppKit
import UniformTypeIdentifiers

public struct ParameterView: View {
    @ObservedObject var vm: StudioViewModel
    @State private var isDropTargeted = false
    @AppStorage("layoutShowAdvancedEngineControls") private var showAdvancedControls = false

    public init(vm: StudioViewModel) {
        self.vm = vm
    }

    public var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            headerRow
            slidersRow
            numericExtrasRow
            controlsStrip
        }
        .padding(10)
        .background(Theme.bgFloat)
        .cornerRadius(8)
        .overlay(
            RoundedRectangle(cornerRadius: 8)
                .stroke(isDropTargeted ? Theme.cyan : Theme.border, lineWidth: isDropTargeted ? 1.5 : 1)
        )
        .onDrop(of: [.fileURL], isTargeted: $isDropTargeted) { providers in
            guard vm.showsAbcEditor else { return false }
            return handleAudioDrop(providers)
        }
    }

    // MARK: - Row 0: Header + Cover Audio Upload + Instrumental + Family Badge

    private var headerRow: some View {
        HStack(spacing: 8) {
            Text("PARAMETERS")
                .font(Theme.smallBold)
                .foregroundColor(Theme.comment)

            Spacer(minLength: 4)

            if vm.showsAbcEditor {
                coverUploadControl
            }

            Button(action: { vm.toggleInstrumental() }) {
                HStack(spacing: 4) {
                    Image(systemName: vm.isInstrumental ? "checkmark.square.fill" : "square")
                    Text("Instrumental")
                }
                .font(Theme.small)
                .foregroundColor(vm.isInstrumental ? Theme.green : Theme.comment)
            }
            .buttonStyle(.plain)
            .help("Generate an instrumental track with no vocals (collapses the Lyrics pane)")

            Text(vm.selectedModelFamily.displayName)
                .font(Theme.smallMedium)
                .foregroundColor(Theme.blue)
                .padding(.horizontal, 6)
                .padding(.vertical, 2)
                .background(Theme.blue.opacity(0.12))
                .cornerRadius(4)

            // Attribution an engine's model license requires on this screen (ACE Music).
            if let credit = vm.engineSpec?.engine.attribution, let url = URL(string: credit.url) {
                Link(credit.text, destination: url)
                    .font(Theme.small)
                    .foregroundColor(Theme.cyan)
                    .help(credit.url)
            }
        }
    }

    @ViewBuilder
    private var coverUploadControl: some View {
        if vm.isTranscribingCover {
            HStack(spacing: 5) {
                ProgressView().controlSize(.mini)
                Text(vm.activeCoverActivityText ?? "Working…")
                    .font(Theme.smallMedium)
                    .foregroundColor(Theme.cyan)
                    .lineLimit(1)
                if !vm.isInstallingTranscribe {
                    Button(action: { vm.cancelCoverTranscription() }) {
                        Image(systemName: "xmark.circle.fill")
                            .font(.system(size: 11))
                            .foregroundColor(Theme.red)
                    }
                    .buttonStyle(.plain)
                    .help("Cancel transcription")
                }
            }
            .padding(.horizontal, 7)
            .padding(.vertical, 2)
            .background(Theme.cyan.opacity(0.14))
            .cornerRadius(5)
            .overlay(RoundedRectangle(cornerRadius: 5).stroke(Theme.cyan.opacity(0.45), lineWidth: 1))
        } else {
            HStack(spacing: 0) {
                Button(action: { vm.promptCoverFromAudio(task: "melody-full") }) {
                    HStack(spacing: 4) {
                        Image(systemName: "waveform.badge.plus")
                            .font(.system(size: 10, weight: .semibold))
                        Text("Cover Audio…")
                            .font(Theme.smallMedium)
                    }
                    .foregroundColor(Theme.cyan)
                    .padding(.leading, 7)
                    .padding(.trailing, 5)
                    .padding(.vertical, 3)
                    .contentShape(Rectangle())
                }
                .buttonStyle(.plain)
                .help("Upload an MP3, WAV, M4A, or FLAC song (or drop it here) to extract its melody score and lyrics for a cover")

                Rectangle()
                    .fill(Theme.cyan.opacity(0.3))
                    .frame(width: 1, height: 12)

                Menu {
                    Button("Upload Audio — Melody Score (Recommended)") {
                        vm.promptCoverFromAudio(task: "melody-full")
                    }
                    Button("Upload Audio — Vocal Melody Only") {
                        vm.promptCoverFromAudio(task: "melody-vocal")
                    }
                    Button("Upload Audio — Melody + Chords") {
                        vm.promptCoverFromAudio(task: "full")
                    }
                    Divider()
                    Menu("Lyric Language (\(currentLanguageLabel))") {
                        ForEach(StudioViewModel.transcribeLanguages, id: \.code) { lang in
                            Button {
                                vm.coverLanguage = lang.code
                            } label: {
                                if vm.coverLanguage == lang.code {
                                    Label(lang.label, systemImage: "checkmark")
                                } else {
                                    Text(lang.label)
                                }
                            }
                        }
                    }
                } label: {
                    Image(systemName: "chevron.down")
                        .font(.system(size: 8, weight: .semibold))
                        .foregroundColor(Theme.cyan)
                        .frame(width: 16, height: 20)
                        .contentShape(Rectangle())
                }
                .menuStyle(.borderlessButton)
                .menuIndicator(.hidden)
                .fixedSize()
                .help("Cover transcription mode and lyric language")
            }
            .background(Theme.cyan.opacity(0.12))
            .cornerRadius(5)
            .overlay(RoundedRectangle(cornerRadius: 5).stroke(Theme.cyan.opacity(0.4), lineWidth: 1))
            .disabled(vm.isComposingScore)
        }
    }

    // MARK: - Row 1: Continuous Sliders (only active sliders shown — no dead space)

    private var slidersRow: some View {
        HStack(alignment: .top, spacing: 14) {
            if vm.engineSupportsDuration {
                VStack(alignment: .leading, spacing: 2) {
                    HStack {
                        Text("Duration")
                            .font(Theme.small)
                            .foregroundColor(Theme.fgDark)
                        Spacer()
                        Text("\(Int(vm.duration))s")
                            .font(Theme.monoBody)
                            .foregroundColor(Theme.cyan)
                    }
                    Slider(value: $vm.duration, in: vm.engineSpec?.durationRange ?? 10...360, step: 5)
                        .tint(Theme.cyan)
                        .controlSize(.small)
                }
                .frame(maxWidth: .infinity)
            } else if vm.isInstrumental, let wish = vm.engineSpec?.control("time_wish_sec"), let max = wish.max {
                VStack(alignment: .leading, spacing: 2) {
                    HStack {
                        Text(wish.label)
                            .font(Theme.small)
                            .foregroundColor(Theme.fgDark)
                        Spacer()
                        Text(vm.timeWishSeconds > 0 ? "\(Int(vm.timeWishSeconds))s" : "Auto")
                            .font(Theme.monoBody)
                            .foregroundColor(Theme.cyan)
                    }
                    Slider(value: $vm.timeWishSeconds, in: 0...max, step: wish.step ?? 1)
                        .tint(Theme.cyan)
                        .controlSize(.small)
                        .accessibilityLabel(wish.label)
                }
                .frame(maxWidth: .infinity)
                .help("Suggest a target length for YuE2 instrumentals.")
            }

            if let control = vm.engineSpec?.control("guidance"), let lo = control.min, let hi = control.max {
                VStack(alignment: .leading, spacing: 2) {
                    HStack {
                        Text(control.label)
                            .font(Theme.small)
                            .foregroundColor(Theme.fgDark)
                        Spacer()
                        Text(String(format: "%.2f", vm.guidance))
                            .font(Theme.monoBody)
                            .foregroundColor(Theme.yellow)
                    }
                    Slider(value: $vm.guidance, in: lo...hi, step: control.step ?? 0.05)
                        .tint(Theme.yellow)
                        .controlSize(.small)
                }
                .frame(maxWidth: .infinity)
            }

            if let spec = vm.engineSpec, spec.control("steps") != nil {
                VStack(alignment: .leading, spacing: 2) {
                    HStack(spacing: 5) {
                        Text("Steps")
                            .font(Theme.small)
                            .foregroundColor(Theme.fgDark)
                        Spacer()
                        if let name = vm.activePreset {
                            Text(name.capitalized)
                                .font(Theme.small)
                                .foregroundColor(Theme.comment)
                        }
                        Text("\(vm.steps)")
                            .font(Theme.monoBody)
                            .foregroundColor(Theme.purple)
                    }
                    stepsSlider(spec)
                }
                .frame(maxWidth: .infinity)
            }
        }
    }

    // Manifest `number` extraControls (sampling and other engine-specific values), folded away
    // under Advanced so engines with many of them keep the panel compact.
    @ViewBuilder
    private var numericExtrasRow: some View {
        let numeric = (vm.engineSpec?.extraControls ?? []).filter { $0.type == "number" }
        if !numeric.isEmpty {
            DisclosureGroup(isExpanded: $showAdvancedControls) {
                LazyVGrid(columns: [GridItem(.adaptive(minimum: 150), spacing: 14, alignment: .top)],
                          alignment: .leading, spacing: 8) {
                    ForEach(numeric, id: \.name) { control in
                        if let lo = control.min, let hi = control.max, lo < hi {
                            let binding = Binding<Double>(
                                get: { (vm.extraOptions[control.name] ?? control.default)?.number ?? lo },
                                set: { vm.extraOptions[control.name] = .number($0) }
                            )
                            VStack(alignment: .leading, spacing: 2) {
                                HStack {
                                    Text(control.label)
                                        .font(Theme.small)
                                        .foregroundColor(Theme.fgDark)
                                    Spacer()
                                    Text(String(format: "%g", binding.wrappedValue))
                                        .font(Theme.monoBody)
                                        .foregroundColor(Theme.cyan)
                                }
                                Slider(value: binding, in: lo...hi, step: control.step ?? (hi - lo) / 100)
                                    .tint(Theme.cyan)
                                    .controlSize(.small)
                            }
                            .frame(maxWidth: .infinity)
                        }
                    }
                }
                .padding(.top, 4)
            } label: {
                Text("ADVANCED · \(numeric.count)")
                    .font(Theme.smallBold)
                    .foregroundColor(Theme.comment)
            }
        }
    }

    // MARK: - Row 2: Dense Flow Strip of Compact Pill Controls (0 wasted space)

    private var controlsStrip: some View {
        FlowLayout(spacing: 6) {
            // 1. Planning (`cot`)
            if let control = vm.engineSpec?.control("cot"), let values = control.values {
                pillMenu(prefix: "Plan", value: shortCotLabel(vm.cotMode), accent: Theme.yellow) {
                    ForEach(CoTMode.allCases.filter { values.contains($0.rawValue) }) { mode in
                        Button {
                            vm.cotMode = mode
                        } label: {
                            if vm.cotMode == mode {
                                Label(mode.displayName, systemImage: "checkmark")
                            } else {
                                Text(mode.displayName)
                            }
                        }
                    }
                }
                .help("Symbolic ABC planning mode before acoustic synthesis")
            }

            // 2. Engine choice controls (`ode_method`, `preview_limit`, `keyscale`, `timesignature`, etc.)
            ForEach((vm.engineSpec?.extraControls ?? []).filter { $0.type == "choice" }, id: \.name) { control in
                if let values = control.values {
                    let current = (vm.extraOptions[control.name] ?? control.default)?.text ?? values.first ?? ""
                    let isMusicalHighlight = (control.name == "keyscale" || control.name == "timesignature") && current != "auto"
                    pillMenu(
                        prefix: shortControlLabel(control),
                        value: displayChoice(control.name, current),
                        accent: isMusicalHighlight ? Theme.cyan : Theme.fg,
                        highlighted: isMusicalHighlight
                    ) {
                        ForEach(values, id: \.self) { choice in
                            Button {
                                vm.extraOptions[control.name] = .text(choice)
                            } label: {
                                let label = menuChoiceLabel(control.name, choice)
                                if current == choice {
                                    Label(label, systemImage: "checkmark")
                                } else {
                                    Text(label)
                                }
                            }
                        }
                    }
                    .help(controlHelp(control.name, fallback: control.label))
                }
            }

            // 2b. Dedicated BPM pill when the engine exposes a `bpm` control (e.g. ACE Music)
            if let bpmCtrl = vm.engineSpec?.control("bpm") {
                let currentBpm = Int(((vm.extraOptions["bpm"] ?? bpmCtrl.default)?.number ?? 0).rounded())
                pillMenu(
                    prefix: "BPM",
                    value: currentBpm > 0 ? "\(currentBpm)" : "Auto",
                    accent: currentBpm > 0 ? Theme.cyan : Theme.fg,
                    highlighted: currentBpm > 0
                ) {
                    Button {
                        vm.extraOptions["bpm"] = .number(0)
                    } label: {
                        if currentBpm == 0 { Label("Auto (Plan)", systemImage: "checkmark") }
                        else { Text("Auto (Plan)") }
                    }
                    Divider()
                    ForEach([60, 70, 80, 90, 100, 110, 118, 124, 128, 134, 140, 150, 174], id: \.self) { tempo in
                        Button {
                            vm.extraOptions["bpm"] = .number(Double(tempo))
                        } label: {
                            if currentBpm == tempo { Label("\(tempo) BPM", systemImage: "checkmark") }
                            else { Text("\(tempo) BPM") }
                        }
                    }
                }
                .help("Target tempo for the plan (Auto lets the model choose; fine-tune any BPM in Advanced)")
            }

            // 3. Seed (lockable pill)
            seedPill

            // 5. Audio Format
            pillMenu(prefix: nil, value: vm.outputFormat.rawValue.uppercased()) {
                ForEach(AudioFormat.allCases) { fmt in
                    Button {
                        vm.outputFormat = fmt
                    } label: {
                        if vm.outputFormat == fmt {
                            Label(fmt.displayName, systemImage: "checkmark")
                        } else {
                            Text(fmt.displayName)
                        }
                    }
                }
            }
            .help("Output file format (WAV and FLAC preserve 24-bit audio)")

            // 6. Batch Count
            pillMenu(prefix: "Batch", value: "\(vm.batchCount)x") {
                ForEach(1...8, id: \.self) { count in
                    Button {
                        vm.batchCount = count
                    } label: {
                        if vm.batchCount == count {
                            Label("\(count)x", systemImage: "checkmark")
                        } else {
                            Text("\(count)x")
                        }
                    }
                }
            }
            .disabled(vm.editingQueueJobId != nil)
            .opacity(vm.editingQueueJobId != nil ? 0.45 : 1)
            .help(vm.editingQueueJobId != nil
                  ? "Batch count applies when queueing new tracks"
                  : "Number of takes to enqueue in one batch")
        }
    }

    // MARK: - Subviews & Helpers

    private var seedPill: some View {
        HStack(spacing: 4) {
            Text("Seed")
                .font(Theme.small)
                .foregroundColor(Theme.comment)
            if vm.isSeedLocked {
                TextField("Seed", text: $vm.lockedSeedString)
                    .textFieldStyle(.plain)
                    .font(Theme.mono)
                    .foregroundColor(Theme.fg)
                    .frame(width: 62)
            } else {
                Text("Random")
                    .font(Theme.smallMedium)
                    .foregroundColor(Theme.green)
            }
            Button(action: {
                if vm.isSeedLocked {
                    vm.isSeedLocked = false
                    vm.lockedSeedString = ""
                } else {
                    let newSeed = Int.random(in: 100_000...999_999_999)
                    vm.lockedSeedString = String(newSeed)
                    vm.isSeedLocked = true
                }
            }) {
                Image(systemName: vm.isSeedLocked ? "lock.fill" : "lock.open.fill")
                    .font(.system(size: 9))
                    .foregroundColor(vm.isSeedLocked ? Theme.yellow : Theme.comment)
            }
            .buttonStyle(.plain)
        }
        .padding(.horizontal, 7)
        .frame(height: 22)
        .background(Theme.bgDark)
        .cornerRadius(5)
        .overlay(
            RoundedRectangle(cornerRadius: 5)
                .stroke(vm.isSeedLocked ? Theme.yellow : Theme.border, lineWidth: 1)
        )
        .help(vm.isSeedLocked
              ? "Seed locked (\(vm.lockedSeedString.isEmpty ? "custom" : vm.lockedSeedString)); batches derive deterministically. Click lock to randomize."
              : "Fresh random seed per track. Click lock to fix a reproducible seed.")
    }

    private func pillMenu<Content: View>(
        prefix: String?,
        value: String,
        accent: Color = Theme.fg,
        highlighted: Bool = false,
        @ViewBuilder content: () -> Content
    ) -> some View {
        HStack(spacing: 4) {
            if let prefix {
                Text(prefix)
                    .font(Theme.small)
                    .foregroundColor(Theme.comment)
            }
            Text(value)
                .font(Theme.smallMedium)
                .foregroundColor(accent)
                .lineLimit(1)
            Image(systemName: "chevron.down")
                .font(.system(size: 8, weight: .semibold))
                .foregroundColor(Theme.comment)
        }
        .padding(.horizontal, 7)
        .frame(height: 22)
        .background(Theme.bgDark)
        .cornerRadius(5)
        .overlay(
            RoundedRectangle(cornerRadius: 5)
                .stroke(highlighted ? accent.opacity(0.55) : Theme.border, lineWidth: 1)
        )
        .fixedSize()
        .overlay {
            // Transparent native menu covering the exact pill bounds so macOS never
            // strips custom pill backgrounds or multi-text labels.
            Menu {
                content()
            } label: {
                Color.clear
                    .frame(maxWidth: .infinity, maxHeight: .infinity)
            }
            .menuStyle(.borderlessButton)
            .menuIndicator(.hidden)
            .opacity(0.02)
        }
    }

    @ViewBuilder
    private func stepsSlider(_ spec: EngineSpec) -> some View {
        if let control = spec.control("steps"), let rawLo = control.min, let rawHi = control.max {
            let increment = max(control.step ?? 2, 1)
            let lo = (rawLo / increment).rounded(.up) * increment
            let hi = (rawHi / increment).rounded(.down) * increment
            let marks: [(name: String, steps: Double)] = spec.presetNames.compactMap { name in
                guard let steps = spec.settings(forPreset: name)["steps"]?.number else { return nil }
                return (name, steps)
            }
            VStack(alignment: .leading, spacing: 2) {
                Slider(value: Binding(
                    get: { Double(vm.steps) },
                    set: { vm.steps = Int(($0 / increment).rounded() * increment) }
                ), in: lo...hi, step: increment)
                .tint(Theme.purple)
                .controlSize(.small)
                if marks.count > 1, hi > lo {
                    HStack(spacing: 6) {
                        ForEach(marks, id: \.name) { mark in
                            Button(mark.name.capitalized) { vm.applyPreset(mark.name) }
                                .buttonStyle(.plain)
                                .font(.system(size: 10, weight: vm.activePreset == mark.name ? .semibold : .regular))
                                .foregroundColor(vm.activePreset == mark.name ? Theme.purple : Theme.comment)
                                .lineLimit(1)
                            if mark.name != marks.last?.name {
                                Spacer(minLength: 4)
                            }
                        }
                    }
                    .frame(height: 13)
                }
            }
        }
    }

    private var currentLanguageLabel: String {
        StudioViewModel.transcribeLanguages.first { $0.code == vm.coverLanguage }?.label ?? vm.coverLanguage
    }

    private func shortCotLabel(_ mode: CoTMode) -> String {
        switch mode {
        case .full: return "Full"
        case .melody: return "Melody"
        case .off: return "Off"
        }
    }

    private func shortControlLabel(_ control: EngineSpec.Control) -> String {
        switch control.name {
        case "ode_method": return "Solver"
        case "preview_limit": return "Cap"
        default: return control.label
        }
    }

    private func displayChoice(_ controlName: String, _ raw: String) -> String {
        switch (controlName, raw) {
        case ("ode_method", "midpoint"): return "Midpoint"
        case ("ode_method", "euler"): return "Euler"
        case ("preview_limit", "full"): return "Full"
        default: return raw.prefix(1).uppercased() + raw.dropFirst()
        }
    }

    private func menuChoiceLabel(_ controlName: String, _ raw: String) -> String {
        switch (controlName, raw) {
        case ("ode_method", "midpoint"): return "Midpoint (High Quality, 2x evals)"
        case ("ode_method", "euler"): return "Euler (Fast, 1x eval)"
        case ("preview_limit", "full"): return "Full Song (No Cap)"
        case ("preview_limit", _): return "\(raw) Preview Cap"
        default: return raw.capitalized
        }
    }

    private func controlHelp(_ controlName: String, fallback: String) -> String {
        switch controlName {
        case "ode_method": return "Acoustic flow-matching ODE solver: Euler runs twice as fast per step as Midpoint"
        case "preview_limit": return "Optional semantic length ceiling for quick song previews"
        case "length": return "Target: aim for the Duration. Auto: the plan picks the length from the lyrics, up to the Duration"
        case "keyscale", "timesignature": return "Auto lets the plan choose; any other value is written into the plan"
        case "sampler": return "DiT solver: AB3 with 15 steps is the evaluated recipe"
        case "loop_depth": return "Passes through the language model's recurrent block: 2 is the default, 3 scores slightly higher, 1 is fastest"
        case "render": return "Streamed renders while the song is written; whole song renders once after the last music token"
        case "redo": return "Frames recomputed at each 30.72 s window seam"
        case "score_batch": return "Bars written per score update"
        case "memory": return "Staged unloads the language model before the audio models start, for small-memory Macs (no streaming)"
        case "draft_text", "draft_music": return "Draft model proposals per round; 0 turns drafting off, auto uses the measured default"
        default: return fallback
        }
    }

    private func handleAudioDrop(_ providers: [NSItemProvider]) -> Bool {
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
            let ext = fileURL.pathExtension.lowercased()
            DispatchQueue.main.async {
                if StudioViewModel.supportedCoverAudioExtensions.contains(ext) {
                    vm.transcribeCoverAudio(url: fileURL, task: "melody-full", language: vm.coverLanguage)
                } else if ext == "abc", let text = try? String(contentsOf: fileURL, encoding: .utf8) {
                    vm.abcScoreText = text
                }
            }
        }
        return true
    }
}
