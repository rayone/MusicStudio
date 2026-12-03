import Foundation
import Combine

extension StudioViewModel {
    /// The queued job currently loaded for editing, if it is still waiting in the queue.
    public var editingQueueJob: QueueJobItem? {
        guard let id = editingQueueJobId else { return nil }
        return queueJobs.first { $0.id == id && $0.status == "queued" }
    }

    /// Observe all editable Create-tab fields and auto-save changes back to the active queued job.
    func observeQueueJobEdits() {
        let publishers: [AnyPublisher<Void, Never>] = [
            $selectedModel.dropFirst().map { _ in () }.eraseToAnyPublisher(),
            $caption.dropFirst().map { _ in () }.eraseToAnyPublisher(),
            $lyrics.dropFirst().map { _ in () }.eraseToAnyPublisher(),
            $isInstrumental.dropFirst().map { _ in () }.eraseToAnyPublisher(),
            $abcScoreText.dropFirst().map { _ in () }.eraseToAnyPublisher(),
            $duration.dropFirst().map { _ in () }.eraseToAnyPublisher(),
            $timeWishSeconds.dropFirst().map { _ in () }.eraseToAnyPublisher(),
            $steps.dropFirst().map { _ in () }.eraseToAnyPublisher(),
            $guidance.dropFirst().map { _ in () }.eraseToAnyPublisher(),
            $cotMode.dropFirst().map { _ in () }.eraseToAnyPublisher(),
            $extraOptions.dropFirst().map { _ in () }.eraseToAnyPublisher(),
            $outputFormat.dropFirst().map { _ in () }.eraseToAnyPublisher(),
            $isSeedLocked.dropFirst().map { [weak self] locked in
                if !locked, let self, self.editingQueueJobId != nil, !self.isLoadingQueueJob {
                    self.editingQueueJobSeed = Int.random(in: 100_000...999_999_999)
                }
            }.eraseToAnyPublisher(),
            $lockedSeedString.dropFirst().map { _ in () }.eraseToAnyPublisher(),
            $selectedSongwriterId.dropFirst().map { _ in () }.eraseToAnyPublisher(),
            $selectedSongwriterRevision.dropFirst().map { _ in () }.eraseToAnyPublisher(),
            $selectedSongwriterTitle.dropFirst().map { _ in () }.eraseToAnyPublisher(),
            $selectedSongwriterGenre.dropFirst().map { _ in () }.eraseToAnyPublisher(),
            $selectedSongwriterSubgenre.dropFirst().map { _ in () }.eraseToAnyPublisher(),
        ]

        Publishers.MergeMany(publishers)
            .sink { [weak self] in
                self?.scheduleEditingQueueJobSave()
            }
            .store(in: &queueEditCancellables)
    }

    /// Load a queued (not running, not failed) job into the Create editor so edits update it in place.
    public func loadQueueJob(id: Int) {
        if let currentId = editingQueueJobId, currentId != id {
            flushEditingQueueJob()
        }

        guard let record = DB.shared.fetchQueueJob(id: id) else {
            refreshQueueDepth()
            statusText = "Job #\(id) is no longer in the queue"
            return
        }
        guard record.status == "queued" else {
            refreshQueueDepth()
            statusText = record.status == "running"
                ? "Job #\(id) is currently generating and cannot be edited"
                : "Job #\(id) is no longer queued and cannot be edited"
            return
        }
        guard requireDownloadedModel(record.modelId) else { return }

        applyQueueJobRecord(record)
        editingQueueJobId = record.id
        editingQueueJobOriginal = record
        editingQueueJobModified = false
        selectedTab = .create
        showQueuePopover = false
        statusText = "Editing queued job #\(record.id) — changes save automatically"
        appendLog(component: .queue, level: .info,
                  message: "Loaded queued job #\(record.id) into editor",
                  detail: "model=\(record.modelId) seed=\(record.seed)")
    }

    /// Persist any debounced edit right away (e.g., before opening the Queue popover or switching jobs).
    public func flushEditingQueueJob() {
        guard hasPendingQueueJobEdit else { return }
        queueEditSaveWorkItem?.cancel()
        queueEditSaveWorkItem = nil
        saveEditingQueueJob()
    }

    /// Exit queue-job editing mode after saving any pending changes.
    public func finishEditingQueueJob() {
        guard let jobId = editingQueueJobId else { return }
        flushEditingQueueJob()
        clearEditingQueueJobState()
        statusText = "Finished editing queued job #\(jobId)"
    }

    /// Restore the queued job to the exact parameters it had when opened in the editor.
    public func revertEditingQueueJob() {
        guard let original = editingQueueJobOriginal, editingQueueJobId == original.id else { return }
        queueEditSaveWorkItem?.cancel()
        queueEditSaveWorkItem = nil
        hasPendingQueueJobEdit = false

        guard requireDownloadedModel(original.modelId) else { return }
        let restored = DB.shared.updateQueuedJob(
            id: original.id,
            modelId: original.modelId,
            caption: original.caption,
            lyrics: original.lyrics,
            seed: original.seed,
            params: original.paramsJson
        )
        guard restored else {
            clearEditingQueueJobState()
            refreshQueueDepth()
            statusText = "Job #\(original.id) already started generating — could not revert"
            return
        }

        applyQueueJobRecord(original)
        editingQueueJobModified = false
        refreshQueueDepth()
        statusText = "Reverted queued job #\(original.id) to its original parameters"
        appendLog(component: .queue, level: .info, message: "Reverted queued job #\(original.id)")
    }

    /// Called whenever queue state refreshes; exits edit mode if the edited job started running or left the queue.
    func reconcileEditingQueueJob() {
        guard let jobId = editingQueueJobId else { return }
        if let job = queueJobs.first(where: { $0.id == jobId }) {
            if job.status != "queued" {
                clearEditingQueueJobState()
                statusText = job.status == "running"
                    ? "Job #\(jobId) started generating — editing ended"
                    : "Job #\(jobId) is no longer queued — editing ended"
                appendLog(component: .queue, level: .info,
                          message: "Ended editing for job #\(jobId)",
                          detail: "status=\(job.status)")
            }
        } else {
            clearEditingQueueJobState()
        }
    }

    // MARK: - Internal Helpers

    private func clearEditingQueueJobState() {
        queueEditSaveWorkItem?.cancel()
        queueEditSaveWorkItem = nil
        hasPendingQueueJobEdit = false
        editingQueueJobId = nil
        editingQueueJobOriginal = nil
        editingQueueJobModified = false
        editingQueueJobPreservedTitle = nil
        editingQueueJobLastAbcText = ""
        editingQueueJobLastAbcPath = nil
    }

    private func scheduleEditingQueueJobSave() {
        guard editingQueueJobId != nil, !isLoadingQueueJob else { return }
        hasPendingQueueJobEdit = true
        queueEditSaveWorkItem?.cancel()
        let work = DispatchWorkItem { [weak self] in
            self?.saveEditingQueueJob()
        }
        queueEditSaveWorkItem = work
        DispatchQueue.main.asyncAfter(deadline: .now() + 0.18, execute: work)
    }

    private func saveEditingQueueJob() {
        guard let jobId = editingQueueJobId, !isLoadingQueueJob else { return }
        queueEditSaveWorkItem?.cancel()
        queueEditSaveWorkItem = nil
        hasPendingQueueJobEdit = false

        guard requireDownloadedModel(selectedModel) else { return }
        guard let adapters = adapterSnapshot() else { return }

        let runCaption = caption
        let runLyrics = isInstrumental ? instrumentalLyrics : lyrics
        let timeWish = Self.instrumentalTimeWish(spec: engineSpec, lyrics: runLyrics, seconds: timeWishSeconds)
        let runDuration = timeWish ?? queuedDuration(for: selectedModelFamily)
        let runSteps = steps
        let runGuidance = guidance
        let runFormat = outputFormat.rawValue
        let runModel = selectedModel
        let runCot = cotMode.rawValue
        let runOptions = Self.queuedOptions(extraOptions, timeWish: timeWish)

        var paramsObj: [String: Any] = [
            "duration": runDuration,
            "steps": runSteps,
            "guidance": runGuidance,
            "format": runFormat,
            "cot": runCot,
            "options": runOptions
        ]
        paramsObj.merge(adapters) { _, snapshot in snapshot }

        if let title = selectedTemplate?.title, !title.isEmpty {
            paramsObj["title"] = title
        } else if let preservedTitle = editingQueueJobPreservedTitle, !preservedTitle.isEmpty {
            paramsObj["title"] = preservedTitle
        }
        if let t = selectedTemplate, !(t.subgenre.isEmpty && t.genre.isEmpty) {
            paramsObj["genre"] = t.genre
            paramsObj["subgenre"] = t.subgenre
        }
        if let songwriterId = selectedSongwriterId, let songwriterRevision = selectedSongwriterRevision {
            paramsObj["songwriter_id"] = songwriterId
            paramsObj["songwriter_revision"] = songwriterRevision
            if let title = selectedSongwriterTitle, !title.isEmpty {
                paramsObj["songwriter_title"] = title
            }
            let swGenre = selectedSongwriterGenre ?? ""
            let swSubgenre = selectedSongwriterSubgenre ?? ""
            if !(swGenre.isEmpty && swSubgenre.isEmpty) {
                paramsObj["genre"] = swGenre
                paramsObj["subgenre"] = swSubgenre
            }
        }

        let trimmedAbc = abcScoreText.trimmingCharacters(in: .whitespacesAndNewlines)
        if usesAbcScore, !trimmedAbc.isEmpty {
            if abcScoreText == editingQueueJobLastAbcText,
               let existingPath = editingQueueJobLastAbcPath,
               FileManager.default.fileExists(atPath: existingPath) {
                paramsObj["abc_file"] = existingPath
            } else {
                // Always write a new snapshot file so editing one job never mutates a sibling in the same batch.
                let abcDir = homeDirectory.appendingPathComponent("queue-abc", isDirectory: true)
                let queuedAbc = abcDir.appendingPathComponent("score_\(UUID().uuidString).abc")
                do {
                    try FileManager.default.createDirectory(at: abcDir, withIntermediateDirectories: true)
                    try abcScoreText.write(to: queuedAbc, atomically: true, encoding: .utf8)
                    editingQueueJobLastAbcText = abcScoreText
                    editingQueueJobLastAbcPath = queuedAbc.path
                    paramsObj["abc_file"] = queuedAbc.path
                } catch {
                    statusText = "Could not save ABC score for job #\(jobId): \(error.localizedDescription)"
                    appendLog(component: .abc, level: .error,
                              message: "Failed to save edited ABC score for job #\(jobId)",
                              detail: "error=\(error)")
                    return
                }
            }
        }

        if isSeedLocked, let parsed = Int(lockedSeedString.trimmingCharacters(in: .whitespaces)) {
            editingQueueJobSeed = parsed
        }
        let jobSeed = editingQueueJobSeed

        guard let data = try? JSONSerialization.data(withJSONObject: paramsObj),
              let paramsJson = String(data: data, encoding: .utf8) else {
            statusText = "Could not encode updated settings for job #\(jobId)"
            return
        }

        let updated = DB.shared.updateQueuedJob(
            id: jobId,
            modelId: runModel,
            caption: runCaption,
            lyrics: runLyrics,
            seed: jobSeed,
            params: paramsJson
        )
        guard updated else {
            clearEditingQueueJobState()
            refreshQueueDepth()
            statusText = "Job #\(jobId) started generating or was removed — editing ended"
            appendLog(component: .queue, level: .info,
                      message: "Could not update job #\(jobId) because it is no longer queued")
            return
        }

        editingQueueJobModified = true
        refreshQueueDepth()
    }

    private func applyQueueJobRecord(_ record: QueueJobRecord) {
        isLoadingQueueJob = true
        defer { isLoadingQueueJob = false }

        queueEditSaveWorkItem?.cancel()
        queueEditSaveWorkItem = nil
        hasPendingQueueJobEdit = false

        selectedTemplate = nil
        selectModel(id: record.modelId)

        let paramsObj: [String: Any]
        if let data = record.paramsJson.data(using: .utf8),
           let parsed = try? JSONSerialization.jsonObject(with: data) as? [String: Any] {
            paramsObj = parsed
        } else {
            paramsObj = [:]
        }

        // Caption & lyrics
        caption = record.caption
        lyrics = record.lyrics
        isInstrumental = engineSpec?.isInstrumentalLyrics(record.lyrics)
            ?? (record.lyrics.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
                || record.lyrics.trimmingCharacters(in: .whitespacesAndNewlines).lowercased() == "[instrumental]")

        // Numeric & choice parameters
        if engineSupportsDuration, let dur = paramsObj["duration"] as? Double {
            duration = dur
        }
        if let rawSteps = paramsObj["steps"] as? Int {
            steps = Self.validSteps(rawSteps, for: selectedModelFamily)
        }
        if let rawGuidance = paramsObj["guidance"] as? Double {
            guidance = rawGuidance
        }
        if let rawCot = paramsObj["cot"] as? String, let mode = CoTMode(rawValue: rawCot) {
            cotMode = mode
        }
        if let rawFormat = paramsObj["format"] as? String, let fmt = AudioFormat(rawValue: rawFormat) {
            outputFormat = fmt
        }

        // Engine-specific extra options & time wish
        let rawOptions = paramsObj["options"] as? [String: Any] ?? [:]
        timeWishSeconds = engineSpec?.timeWish(rawOptions["time_wish_sec"] as? Double) ?? 0
        var loadedExtra = extraOptions
        for (key, value) in rawOptions where key != "time_wish_sec" && !EngineSpec.dedicatedControls.contains(key) {
            if let str = value as? String {
                loadedExtra[key] = .text(str)
            } else if let num = value as? NSNumber, CFGetTypeID(num) != CFBooleanGetTypeID() {
                loadedExtra[key] = .number(num.doubleValue)
            }
        }
        extraOptions = loadedExtra

        // Seed (locked to the job's concrete seed)
        editingQueueJobSeed = record.seed
        lockedSeedString = String(record.seed)
        isSeedLocked = true

        // ABC score snapshot
        isLoadingEngineScore = true
        if let abcPath = paramsObj["abc_file"] as? String,
           FileManager.default.fileExists(atPath: abcPath),
           let score = try? String(contentsOfFile: abcPath, encoding: .utf8) {
            abcScoreText = score
            abcScoreIsUserEdited = !score.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
            editingQueueJobLastAbcText = score
            editingQueueJobLastAbcPath = abcPath
        } else {
            abcScoreText = ""
            abcScoreIsUserEdited = false
            editingQueueJobLastAbcText = ""
            editingQueueJobLastAbcPath = nil
        }
        isLoadingEngineScore = false

        // Songwriter metadata & preserved title
        editingQueueJobPreservedTitle = paramsObj["title"] as? String
        if let swId = paramsObj["songwriter_id"] as? String, !swId.isEmpty {
            selectedSongwriterId = swId
            selectedSongwriterRevision = paramsObj["songwriter_revision"] as? Int
            selectedSongwriterTitle = paramsObj["songwriter_title"] as? String
            selectedSongwriterGenre = paramsObj["genre"] as? String
            selectedSongwriterSubgenre = paramsObj["subgenre"] as? String
        } else {
            selectedSongwriterId = nil
            selectedSongwriterRevision = nil
            selectedSongwriterTitle = nil
            selectedSongwriterGenre = nil
            selectedSongwriterSubgenre = nil
        }

        updatePreClickEta()
    }
}
