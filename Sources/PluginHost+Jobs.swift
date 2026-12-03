import Foundation

/// Running capability calls: one plugin job at a time, never while the music model generates.
extension PluginHost {
    /// Queues one capability call, for example ("songbench", "evaluate.song"). Returns a token
    /// for `cancel`. `completion` runs exactly once.
    @discardableResult
    func run(_ pluginId: String, _ method: String, params: [String: Any],
             progress: PluginSession.Progress? = nil,
             completion: @escaping PluginSession.Completion) -> UUID {
        let job = PendingJob(token: UUID(), pluginId: pluginId, method: method, params: params,
                             progress: progress, completion: completion)
        guard isActive(pluginId) else {
            completion(.failure(.init(code: -32001, message: "\(pluginId) is not installed")))
            return job.token
        }
        jobQueue.append(job)
        pumpJobs()
        return job.token
    }

    /// True while the job is queued behind other work rather than running.
    func isWaiting(_ token: UUID) -> Bool { jobQueue.contains { $0.token == token } }

    func cancel(_ token: UUID) {
        if let index = jobQueue.firstIndex(where: { $0.token == token }) {
            let job = jobQueue.remove(at: index)
            job.completion(.failure(.init(code: PluginSession.RPCError.cancelledCode, message: "Cancelled")))
            return
        }
        guard var running = runningJob, running.token == token else { return }
        running.cancelRequested = true
        runningJob = running
        if let id = running.requestId { sessions[running.pluginId]?.cancel(id) }
    }

    func pumpJobs() {
        guard runningJob == nil, !generationActive,
              // A job whose song file is held by another writer (a rating save) or whose plugin
              // is updating in place waits for it.
              let index = jobQueue.firstIndex(where: { job in
                  if case .installing = activity[job.pluginId] { return false }
                  return job.audioPath.map { !heldPaths.contains($0) } ?? true
              })
        else { return }
        let job = jobQueue.remove(at: index)
        runningJob = RunningJob(token: job.token, pluginId: job.pluginId, audioPath: job.audioPath)
        idleTokens[job.pluginId] = nil
        makeRoom(for: job.pluginId)
        Task { [weak self] in
            guard let self else { return }
            guard let session = await self.session(for: job.pluginId) else {
                self.finish(job, .failure(.init(code: -32004, message: "\(job.pluginId) could not start")))
                return
            }
            guard self.runningJob?.token == job.token, self.runningJob?.cancelRequested != true else {
                self.finish(job, .failure(.init(code: PluginSession.RPCError.cancelledCode, message: "Cancelled")))
                return
            }
            let id = session.call(job.method, params: job.params, progress: job.progress) { [weak self] result in
                self?.finish(job, result)
            }
            if self.runningJob?.token == job.token {
                self.runningJob?.requestId = id
                if self.runningJob?.cancelRequested == true { session.cancel(id) }
            }
        }
    }

    /// Runs `work` once no plugin job is writing `path` and no other `withFile` holds it, then
    /// holds the file until `work` calls `done`. Plugin jobs for that file wait meanwhile, so
    /// two writers never replace the same song file at once. Works while a song generates,
    /// since the worker only writes the new song.
    func withFile(_ path: String, _ work: @escaping (_ done: @escaping () -> Void) -> Void) {
        fileWaiters.append((path: path, work: work))
        pumpFileWork()
    }

    private func pumpFileWork() {
        var index = 0
        while index < fileWaiters.count {
            let waiter = fileWaiters[index]
            guard !heldPaths.contains(waiter.path), runningJob?.audioPath != waiter.path else {
                index += 1
                continue
            }
            fileWaiters.remove(at: index)
            heldPaths.insert(waiter.path)
            var released = false
            waiter.work { [weak self] in
                guard let self, !released else { return }
                released = true
                self.heldPaths.remove(waiter.path)
                self.pumpFileWork()
                self.pumpJobs()
            }
        }
    }

    private func finish(_ job: PendingJob, _ result: Result<[String: Any], PluginSession.RPCError>) {
        if runningJob?.token == job.token { runningJob = nil }
        recordMemory(job.pluginId)
        job.completion(result)
        scheduleIdleStop(job.pluginId)
        pumpFileWork()   // a rating waiting on this file goes before the next plugin job
        pumpJobs()
        if runningJob == nil { onIdle?() }
    }

    /// The running session for a plugin, started (and initialized) on first use.
    func session(for id: String) async -> PluginSession? {
        if let existing = sessions[id], existing.isRunning { return existing }
        if let pending = starting[id] { return await pending.value }
        guard let manifest = installed[id] else { return nil }
        let task = Task<PluginSession?, Never> { [weak self] in
            await self?.launch(manifest, in: self?.versionFolder(manifest))
        }
        starting[id] = task
        let session = await task.value
        starting[id] = nil
        if let session { sessions[id] = session }
        return session
    }

    /// Starts `manifest.run` in `folder` and completes the `initialize` handshake.
    func launch(_ manifest: Manifest, in folder: URL?) async -> PluginSession? {
        guard let folder, let executable = manifest.run.first else { return nil }
        var env = ProcessInfo.processInfo.environment
        env["PLUGIN_HOME"] = folder.path
        env["PLUGIN_DATA"] = dataFolder(manifest.id).path
        env["PYTHONUNBUFFERED"] = "1"
        env["HF_HUB_DISABLE_PROGRESS_BARS"] = "1"
        env["TQDM_DISABLE"] = "1"
        let session = PluginSession(pluginId: manifest.id,
                                    executable: folder.appendingPathComponent(executable),
                                    arguments: Array(manifest.run.dropFirst()),
                                    directory: folder, environment: env)
        session.onLog = { [weak self] line in self?.log("[\(manifest.id)] \(line)") }
        session.onExit = { [weak self, weak session] status in
            guard let self else { return }
            if let session, self.sessions[manifest.id] === session { self.sessions[manifest.id] = nil }
            if status != 0 { self.log("\(manifest.name) stopped with status \(status)", error: true) }
        }
        do {
            try session.start()
        } catch {
            log("Could not start \(manifest.name): \(error.localizedDescription)", error: true)
            return nil
        }
        let hello = await withCheckedContinuation { continuation in
            session.call("initialize", params: ["protocol": Self.protocolVersion,
                                                "host": ["name": "MusicStudio", "version": AppInfo.version]]) {
                continuation.resume(returning: $0)
            }
        }
        switch hello {
        case .success(let info) where info["protocol"] as? Int == Self.protocolVersion:
            return session
        case .success(let info):
            log("\(manifest.name) speaks protocol \(info["protocol"] ?? "?"), not \(Self.protocolVersion)", error: true)
        case .failure(let error):
            log("\(manifest.name) did not start: \(error.message)", error: true)
        }
        session.kill()
        return nil
    }

    /// Ends a plugin process `idleSeconds` after its last job. Only an idle process is ended:
    /// if a job has been queued for it since, the process stays and nothing is failed.
    func scheduleIdleStop(_ id: String) {
        guard sessions[id] != nil, !isWanted(id) else { return }
        let token = UUID()
        idleTokens[id] = token
        DispatchQueue.main.asyncAfter(deadline: .now() + Self.idleSeconds) { [weak self] in
            guard let self, self.idleTokens[id] == token else { return }
            self.idleTokens[id] = nil
            guard !self.isWanted(id) else { return }
            self.sessions.removeValue(forKey: id)?.shutdown()
        }
    }

    private func isWanted(_ id: String) -> Bool {
        runningJob?.pluginId == id || jobQueue.contains { $0.pluginId == id }
    }

    /// Ends the plugin's process (freeing its memory) and fails its queued jobs.
    func stop(_ id: String) {
        idleTokens[id] = nil
        let dropped = jobQueue.filter { $0.pluginId == id }
        jobQueue.removeAll { $0.pluginId == id }
        dropped.forEach { $0.completion(.failure(.stopped)) }
        sessions.removeValue(forKey: id)?.shutdown()
    }

    /// Frees memory before the music model generates: every plugin process without a running
    /// job exits. Queued jobs stay queued and start a fresh process when their turn comes.
    func stopIdleSessions() {
        for id in Array(sessions.keys) where runningJob?.pluginId != id {
            idleTokens[id] = nil
            sessions.removeValue(forKey: id)?.shutdown()
        }
    }
}
