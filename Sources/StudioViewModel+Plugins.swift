import Foundation

/// SongBench through the plugin host: after each queued song, and from a track's Eval pill.
extension StudioViewModel {
    static let songBenchId = "songbench"

    var isSongBenchInstalled: Bool { plugins.isActive(Self.songBenchId) }

    /// The worker has saved a song and is waiting. Run the active plugins on it (SongBench,
    /// then the cover), then reply on the worker's stdin so it continues with the next job.
    /// Every path replies exactly once.
    func handlePostProcess(_ msg: EventMessage) {
        guard let request = msg.request else { return }
        plugins.generationActive = false
        guard let generationId = msg.generation_id, let path = msg.output_file else {
            replyToWorker(["request": request])
            return
        }
        let finish: ([String: Any]?) -> Void = { [weak self] songbench in
            guard let self else { return }
            self.coverAfterSong(generationId, audioPath: path) {
                var reply: [String: Any] = ["request": request]
                if let songbench { reply["songbench"] = songbench }
                self.replyToWorker(reply)
            }
        }
        guard isSongBenchInstalled else {
            warnSongBenchMissing()
            finish(nil)
            return
        }
        evalProgress[generationId] = "Waiting"
        postProcessToken = plugins.run(Self.songBenchId, "evaluate.song", params: ["audio_path": path],
                                       progress: { [weak self] stage, fraction, _ in
            self?.evalProgress[generationId] = Self.describe(stage, fraction)
        }) { [weak self] result in
            guard let self else { return }
            self.postProcessToken = nil
            self.evalProgress[generationId] = nil
            finish(Self.payload(result))
        }
    }

    /// Scoring is a plugin: without it every song is saved unscored. Say so once per worker
    /// run. A user who switched SongBench off on purpose is not warned.
    private func warnSongBenchMissing() {
        guard plugins.installed[Self.songBenchId] == nil, !songBenchMissingWarned else { return }
        songBenchMissingWarned = true
        let message = "SongBench is not installed, so new songs are saved without a score. Install it in Settings › Plugins."
        appendLog(component: .eval, level: .warn, message: message)
        statusText = message
    }

    private func replyToWorker(_ reply: [String: Any]) {
        guard let input = workerInput, var data = try? JSONSerialization.data(withJSONObject: reply) else { return }
        data.append(0x0A)
        do { try input.write(contentsOf: data) } catch {
            appendLog(component: .plugin, level: .warn, message: "Worker exited before the plugin results arrived")
        }
    }

    /// The Eval pill: score one stored track. Waits while a song generates.
    public func evaluateGeneration(_ item: GenerationHistoryItem) {
        guard evaluationToken == nil else { return }
        guard isSongBenchInstalled else {
            settingsTab = .plugins
            showSettingsSheet = true
            statusText = "Install SongBench in Settings › Plugins to evaluate tracks"
            return
        }
        guard let generationId = Int(item.id), FileManager.default.fileExists(atPath: item.output_file) else {
            appendLog(component: .eval, level: .warn, message: "Generation audio is unavailable", detail: item.output_file)
            return
        }
        evalProgress[generationId] = isGenerating ? "Waiting for the current song" : "Waiting"
        evaluationToken = plugins.run(Self.songBenchId, "evaluate.song", params: ["audio_path": item.output_file],
                                      progress: { [weak self] stage, fraction, _ in
            self?.evalProgress[generationId] = Self.describe(stage, fraction)
        }) { [weak self] result in
            guard let self else { return }
            self.evalProgress[generationId] = "Saving"
            self.recordEvaluation(generationId, Self.payload(result)) {
                self.evaluationToken = nil
                self.evalProgress[generationId] = nil
            }
        }
    }

    /// Stores a result with `studio.py record-evaluation` (database row only: the plugin
    /// already wrote the SB_* tags into the file).
    private func recordEvaluation(_ generationId: Int, _ payload: [String: Any], done: @escaping @MainActor () -> Void) {
        guard let body = try? JSONSerialization.data(withJSONObject: payload) else { done(); return }
        let process = Process()
        process.executableURL = URL(fileURLWithPath: pythonBin)
        process.arguments = [studioScript, "--db", dbPath, "record-evaluation", "--generation-id", String(generationId)]
        process.environment = engineEnvironment.merging([
            "SONGWRITER_API_URL": SongwriterAPI.configuredBaseURL,
            "SONGWRITER_API_TOKEN": SongwriterAPI.configuredToken,
        ]) { $1 }
        let input = Pipe(), output = Pipe(), errors = Pipe()
        process.standardInput = input
        process.standardOutput = output
        process.standardError = errors
        _ = fcntl(input.fileHandleForWriting.fileDescriptor, F_SETNOSIGPIPE, 1)
        LineReader.attach(to: output) { [weak self] lines in self?.parseWorkerLines(lines) }
        LineReader.attach(to: errors) { [weak self] lines in self?.logProcessOutput(lines, component: .eval) }
        process.terminationHandler = { _ in
            DispatchQueue.main.async { [weak self] in
                self?.loadHistory()
                done()
            }
        }
        do {
            try process.run()
            try input.fileHandleForWriting.write(contentsOf: body)
            try input.fileHandleForWriting.close()
        } catch {
            appendLog(component: .eval, level: .warn, message: "Could not save the SongBench result", detail: error.localizedDescription)
            done()
        }
    }

    /// The reply shape studio.py expects: {"result": {...}} or {"error": "..."}.
    private static func payload(_ result: Result<[String: Any], PluginSession.RPCError>) -> [String: Any] {
        switch result {
        case .success(let value) where value["schema"] as? String == "evaluate.song/2":
            return ["result": value]
        case .success:
            return ["error": "SongBench returned an unknown result version"]
        case .failure(let error):
            return ["error": error.code == PluginSession.RPCError.cancelledCode ? "Evaluation cancelled" : error.message]
        }
    }

    /// "score", 0.4 -> "Scoring 40%".
    private static func describe(_ stage: String, _ fraction: Double?) -> String {
        let name = ["decode": "Decoding", "load": "Loading", "score": "Scoring"][stage] ?? stage.capitalized
        guard let fraction else { return name }
        return "\(name) \(Int(fraction * 100))%"
    }
}
