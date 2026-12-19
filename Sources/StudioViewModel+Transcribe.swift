import Foundation
import AppKit
import UniformTypeIdentifiers

/// Sample-to-cover audio transcription (`SongTranscribe` plugin) and YuE2 symbolic score-only
/// composition (`studio.py plan`).
extension StudioViewModel {
    static let transcribeId = "transcribe"

    public static let transcribeLanguages: [(label: String, code: String)] = [
        ("Auto-detect", "auto"),
        ("English", "en"),
        ("Chinese", "zh"),
        ("Japanese", "ja"),
        ("Korean", "ko"),
        ("Spanish", "es"),
        ("French", "fr"),
        ("German", "de"),
        ("Italian", "it"),
        ("Portuguese", "pt"),
    ]

    public static let supportedCoverAudioExtensions: Set<String> = [
        "mp3", "wav", "m4a", "aac", "flac", "aif", "aiff", "caf", "ogg", "opus"
    ]

    public var isTranscribeInstalled: Bool { plugins.isActive(Self.transcribeId) }
    public var isTranscribingCover: Bool { transcribeToken != nil || isInstallingTranscribe }

    public var isInstallingTranscribe: Bool {
        if case .installing = plugins.activity[Self.transcribeId] { return true }
        return false
    }

    public var activeCoverActivityText: String? {
        if case .installing(let stage, let fraction) = plugins.activity[Self.transcribeId] {
            if let fraction { return "Installing (\(Int(fraction * 100))%)…" }
            return "\(stage)…"
        }
        return transcribeStatus
    }

    /// Always opens the file picker first so uploading a reference track is immediate and obvious,
    /// then installs/enables SongTranscribe with 1 click if needed and transcribes the chosen file.
    public func promptCoverFromAudio(task: String = "melody-full") {
        guard !isTranscribingCover else { return }
        let panel = NSOpenPanel()
        var types: [UTType] = [.audio, .mp3, .wav, .mpeg4Audio, .aiff]
        if let flac = UTType(filenameExtension: "flac") { types.append(flac) }
        panel.allowedContentTypes = types
        panel.allowsMultipleSelection = false
        panel.prompt = "Upload & Transcribe"
        panel.title = "Select Sample Audio Track to Cover"
        panel.message = "Extracts melody/chords (ABC score) and structured lyrics so YuE2 can render a cover."
        if panel.runModal() == .OK, let url = panel.url {
            transcribeCoverAudio(url: url, task: task, language: coverLanguage)
        }
    }

    public func transcribeCoverAudio(url: URL, task: String = "melody-full", language: String = "auto") {
        guard !isTranscribingCover else { return }

        // If already installed cleanly, enable if needed and run right away.
        if plugins.installed[Self.transcribeId] != nil {
            if !plugins.enabled.contains(Self.transcribeId) {
                plugins.setEnabled(Self.transcribeId, true)
            }
            startTranscriptionJob(url: url, task: task, language: language)
            return
        }

        // Otherwise prompt 1-click plugin installation and transcribe automatically on completion.
        plugins.refresh()
        guard let manifest = plugins.bundled.first(where: { $0.id == Self.transcribeId }) else {
            statusText = "SongTranscribe plugin is missing from this app bundle"
            return
        }
        let sizeText = ByteCountFormatter.string(fromByteCount: manifest.downloadBytes, countStyle: .file)
        let alert = NSAlert()
        alert.alertStyle = .informational
        alert.messageText = "Install SongTranscribe to Cover “\(url.lastPathComponent)”?"
        alert.informativeText = """
        Covering an audio track transcribes its melody score (SheetSage2 + MERT2) and section-tagged lyrics (Whisper) locally on your Mac.

        One-time download: \(sizeText)
        Licence: \(manifest.license.name)
        \(manifest.license.summary ?? "Non-commercial use only.")
        """
        alert.addButton(withTitle: "Accept & Install")
        alert.addButton(withTitle: "Cancel")
        guard alert.runModal() == .alertFirstButtonReturn else { return }

        statusText = "Installing SongTranscribe (\(sizeText)) — will transcribe \(url.lastPathComponent) next…"
        plugins.install(manifest) { [weak self] ok in
            guard let self else { return }
            if ok {
                self.startTranscriptionJob(url: url, task: task, language: language)
            } else if case .failed(let msg) = self.plugins.activity[Self.transcribeId] {
                self.statusText = "SongTranscribe install failed: \(msg)"
            }
        }
    }

    private func startTranscriptionJob(url: URL, task: String, language: String) {
        guard transcribeToken == nil else { return }
        transcribeStatus = isGenerating ? "Waiting…" : "Transcribing…"
        statusText = "Transcribing \(url.lastPathComponent)…"
        appendLog(component: .abc, level: .info,
                  message: "Transcribing cover source: \(url.lastPathComponent)",
                  detail: "task=\(task) language=\(language)")

        let params: [String: Any] = [
            "audio_path": url.path,
            "task": task,
            "language": language,
        ]
        transcribeToken = plugins.run(Self.transcribeId, "music.transcribe", params: params,
                                      progress: { [weak self] stage, fraction, message in
            guard let self else { return }
            let text = Self.describeTranscribe(stage: stage, fraction: fraction, message: message)
            self.transcribeStatus = text
            self.statusText = text
        }) { [weak self] result in
            guard let self else { return }
            self.transcribeToken = nil
            self.transcribeStatus = nil
            self.applyTranscriptionResult(url: url, result: result)
        }
    }

    public func cancelCoverTranscription() {
        guard let token = transcribeToken else { return }
        plugins.cancel(token)
        transcribeToken = nil
        transcribeStatus = nil
        statusText = "Cover transcription cancelled"
    }

    private func applyTranscriptionResult(url: URL, result: Result<[String: Any], PluginSession.RPCError>) {
        switch result {
        case .failure(let error):
            if error.code == PluginSession.RPCError.cancelledCode {
                statusText = "Cover transcription cancelled"
                appendLog(component: .abc, level: .info, message: "Cover transcription cancelled")
            } else {
                statusText = "Transcription failed: \(error.message)"
                appendLog(component: .abc, level: .error, message: "Cover transcription failed", detail: error.message)
            }
        case .success(let value) where value["schema"] as? String != "music.transcribe/1":
            statusText = "SongTranscribe returned an unknown result version"
            appendLog(component: .plugin, level: .warn, message: "SongTranscribe returned an unknown schema")
        case .success(let value):
            let abc = (value["abc"] as? String ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
            guard !abc.isEmpty else {
                statusText = "Transcription produced an empty ABC score"
                return
            }
            let cotRaw = (value["cot"] as? String) ?? "melody"
            if let mode = CoTMode(rawValue: cotRaw), mode != .off {
                cotMode = supportedPlanMode(mode)
            } else if cotMode == .off {
                cotMode = scoreFollowingMode
            }
            abcScoreText = abc

            let isInst = (value["instrumental"] as? Bool) ?? false
            let extractedLyrics = (value["lyrics"] as? String ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
            if isInst {
                if !isInstrumental { toggleInstrumental() }
            } else {
                if isInstrumental { toggleInstrumental() }
                if !extractedLyrics.isEmpty {
                    lyrics = extractedLyrics
                }
            }

            let suggestedStyle = (value["suggested_style"] as? String ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
            if caption.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty, !suggestedStyle.isEmpty {
                caption = suggestedStyle
            }

            var summaryBits: [String] = [url.lastPathComponent]
            if let bpm = value["bpm"] as? Double { summaryBits.append("\(Int(bpm.rounded())) BPM") }
            let key = (value["key"] as? String ?? "").trimmingCharacters(in: .whitespaces)
            let scale = (value["scale"] as? String ?? "").trimmingCharacters(in: .whitespaces)
            if !key.isEmpty { summaryBits.append("\(key) \(scale)".trimmingCharacters(in: .whitespaces)) }
            if let elapsed = value["elapsed_sec"] as? Double {
                summaryBits.append(String(format: "%.1fs", elapsed))
            }
            let summary = summaryBits.joined(separator: " · ")
            statusText = "Cover ready (\(summary)) — choose a target style and Add to Queue"
            appendLog(component: .abc, level: .info,
                      message: "Transcribed cover score & lyrics (\(summary))",
                      detail: suggestedStyle.isEmpty ? "cot=\(cotMode.rawValue)" : "hints=\(suggestedStyle)")
        }
    }

    private static func describeTranscribe(stage: String, fraction: Double?, message: String?) -> String {
        let shortStage = [
            "decode": "Decoding",
            "load": "Loading",
            "score": "Score",
            "lyrics": "Lyrics",
            "done": "Done",
        ][stage] ?? stage.capitalized
        if let fraction {
            return "\(shortStage) \(Int(fraction * 100))%"
        }
        return message?.isEmpty == false ? message! : shortStage
    }

    // MARK: - Compose Score Only (`studio.py plan`)

    public func composeScoreOnly() {
        guard !isComposingScore, !isGenerating else {
            statusText = "Wait for the active generation to finish before composing a score"
            return
        }
        guard !plugins.isRunningJob else {
            statusText = "Wait for the active plugin job to finish before composing a score"
            return
        }
        guard requireDownloadedModel(selectedModel) else { return }
        guard adapterSnapshot() != nil else { return }

        if cotMode == .off {
            cotMode = scoreFollowingMode
        }
        let runCot = cotMode.rawValue
        let runCaption = caption
        let runLyrics = isInstrumental ? instrumentalLyrics : lyrics
        let timeWish = Self.instrumentalTimeWish(spec: engineSpec, lyrics: runLyrics, seconds: timeWishSeconds) ?? 0
        let seedVal: Int
        if isSeedLocked, let locked = Int(lockedSeedString.trimmingCharacters(in: .whitespaces)) {
            seedVal = locked
        } else {
            seedVal = Int.random(in: 100_000...999_999_999)
        }

        var args = [
            studioScript, "--db", dbPath, "plan",
            "--model", selectedModel,
            "--caption", runCaption,
            "--lyrics", runLyrics,
            "--cot", runCot,
            "--guidance", String(guidance),
            "--seed", String(seedVal),
        ]
        if timeWish > 0 {
            args += ["--time-wish-sec", String(timeWish)]
        }

        let task = Process()
        task.executableURL = URL(fileURLWithPath: pythonBin)
        task.arguments = args
        task.environment = engineEnvironment

        let outPipe = Pipe(), errPipe = Pipe()
        task.standardOutput = outPipe
        task.standardError = errPipe
        LineReader.attach(to: outPipe) { [weak self] lines in self?.parseWorkerLines(lines) }
        LineReader.attach(to: errPipe) { [weak self] lines in self?.logProcessOutput(lines, component: .cot) }

        isComposingScore = true
        plugins.generationActive = true
        statusText = "Composing symbolic ABC score (seed \(seedVal))…"
        appendLog(component: .cot, level: .info, message: "Started score-only composition",
                  detail: "cot=\(runCot) seed=\(seedVal)")

        task.terminationHandler = { [weak self] proc in
            DispatchQueue.main.async {
                guard let self else { return }
                self.planProcess = nil
                self.isComposingScore = false
                self.plugins.generationActive = false
                if proc.terminationStatus != 0 && self.statusText.hasPrefix("Composing symbolic") {
                    self.statusText = "Score composition stopped"
                }
            }
        }

        planProcess = task
        do {
            try task.run()
        } catch {
            planProcess = nil
            isComposingScore = false
            plugins.generationActive = false
            statusText = "Could not start score planner: \(error.localizedDescription)"
            appendLog(component: .cot, level: .error, message: "Score planner failed to launch", detail: "\(error)")
        }
    }

    public func cancelComposeScore() {
        guard let proc = planProcess, proc.isRunning else { return }
        proc.terminate()
        statusText = "Stopping score composition…"
    }
}
