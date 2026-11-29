import Foundation

/// Installing and removing plugins (docs/PLUGINS.md, "Install").
extension PluginHost {
    struct InstallError: Error {
        let message: String
    }

    /// Installs a bundled plugin: copies its source into a hidden staging folder, builds its
    /// Python environment there, moves it into place, then runs the plugin's `setup` method
    /// over a normal session, which downloads its weights or reuses them from `importFrom`.
    /// A failed install leaves no version folder behind; partly downloaded weights in `data/`
    /// are kept so a retry resumes.
    func install(_ manifest: Manifest, importFrom: URL? = nil) {
        if case .installing = activity[manifest.id] { return }
        activity[manifest.id] = .installing(stage: "Preparing", fraction: nil)
        log("Installing \(manifest.name) \(manifest.version)")
        Task { [weak self] in
            guard let self else { return }
            do {
                try await self.performInstall(manifest, importFrom: importFrom)
                self.activity[manifest.id] = nil
                self.refresh()
                self.setEnabled(manifest.id, true)
                self.log("Installed \(manifest.name) \(manifest.version)")
            } catch {
                let message = (error as? InstallError)?.message ?? error.localizedDescription
                self.activity[manifest.id] = .failed(message)
                self.log("Installing \(manifest.name) failed: \(message)", error: true)
                self.refresh()
            }
        }
    }

    /// Stops the plugin and deletes every installed version and its weights.
    func uninstall(_ id: String) {
        stop(id)
        setEnabled(id, false)
        try? FileManager.default.removeItem(at: Self.root.appendingPathComponent(id, isDirectory: true))
        activity[id] = nil
        refresh()
        log("Uninstalled \(id)")
    }

    private func performInstall(_ manifest: Manifest, importFrom: URL?) async throws {
        let fm = FileManager.default
        guard let uv, fm.isExecutableFile(atPath: uv) else {
            throw InstallError(message: "The bundled package installer (uv) is missing")
        }
        let source = bundleRoot.appendingPathComponent(manifest.id, isDirectory: true)
        let pluginDir = Self.root.appendingPathComponent(manifest.id, isDirectory: true)
        let staging = pluginDir.appendingPathComponent(".install-\(manifest.version)", isDirectory: true)
        let final = versionFolder(manifest)
        try? fm.removeItem(at: staging)
        try fm.createDirectory(at: pluginDir, withIntermediateDirectories: true)
        do {
            try fm.copyItem(at: source, to: staging)
            try fm.copyItem(at: bundleRoot.appendingPathComponent("sdk/plugin_rpc.py"),
                            to: staging.appendingPathComponent("src/plugin_rpc.py"))
            stage(manifest, "Creating Python environment")
            let venv = staging.appendingPathComponent("venv", isDirectory: true)
            try await runTool(uv, ["venv", "--python", manifest.python ?? SetupManager.pythonVersion, venv.path])
            stage(manifest, "Installing Python packages")
            try await runTool(uv, ["pip", "install", "--python", venv.appendingPathComponent("bin/python3").path,
                                   "-r", staging.appendingPathComponent("requirements.txt").path])
            stop(manifest.id)
            try? fm.removeItem(at: final)
            try fm.moveItem(at: staging, to: final)
        } catch {
            try? fm.removeItem(at: staging)
            throw (error as? InstallError) ?? InstallError(message: error.localizedDescription)
        }
        do {
            try await runSetup(manifest, in: final, importFrom: importFrom)
        } catch {
            try? fm.removeItem(at: final)
            throw error
        }
    }

    private func runSetup(_ manifest: Manifest, in folder: URL, importFrom: URL?) async throws {
        stage(manifest, "Starting \(manifest.name)")
        guard let session = await launch(manifest, in: folder) else {
            throw InstallError(message: "\(manifest.name) did not start")
        }
        defer { session.shutdown() }
        let params: [String: Any] = importFrom.map { ["import_from": $0.path] } ?? [:]
        let result = await withCheckedContinuation { continuation in
            session.call("setup", params: params, progress: { [weak self] stage, fraction, _ in
                self?.activity[manifest.id] = .installing(stage: Self.describe(stage), fraction: fraction)
            }) { continuation.resume(returning: $0) }
        }
        switch result {
        case .failure(let error):
            throw InstallError(message: error.message)
        case .success(let status) where status["ready"] as? Bool != true:
            throw InstallError(message: status["message"] as? String ?? "\(manifest.name) is not ready")
        case .success:
            break
        }
    }

    private func stage(_ manifest: Manifest, _ text: String) {
        activity[manifest.id] = .installing(stage: text, fraction: nil)
    }

    /// "download model.safetensors" -> "Download model.safetensors".
    private static func describe(_ stage: String) -> String {
        stage.isEmpty ? "Working" : stage.prefix(1).uppercased() + stage.dropFirst()
    }

    /// Runs a command off the main thread; throws with the end of its output on failure.
    private func runTool(_ executable: String, _ arguments: [String]) async throws {
        let result = await withCheckedContinuation { continuation in
            DispatchQueue.global(qos: .userInitiated).async {
                continuation.resume(returning: EngineProcess.run(
                    python: executable, arguments: arguments,
                    environment: ProcessInfo.processInfo.environment))
            }
        }
        guard result.status == 0 else {
            let tail = result.output.split(separator: "\n").suffix(4).joined(separator: "\n")
            throw InstallError(message: tail.isEmpty ? "\(URL(fileURLWithPath: executable).lastPathComponent) failed" : tail)
        }
    }
}
