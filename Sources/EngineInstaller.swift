import Foundation

/// Installs the music engines bundled in `Resources/engines` (docs/ENGINE_PLUGINS.md), each into
/// `<engines>/<id>/<version>/` with its own Python environment. An install is complete once its
/// `.installed` marker exists. A failed install leaves no version folder behind, and a newer
/// version reuses an existing compatible `venv` when `requirements.txt`, `engine-requirements.txt`
/// and `python` are unchanged while keeping the engine's `data/` folder.
enum EngineInstaller {
    /// The installer and the Create tab read the same manifest.
    typealias Manifest = EngineSpec

    /// Engines shipped with this build, with the folder each manifest was read from.
    static func bundled(in bundleEngines: URL) -> [(source: URL, manifest: Manifest)] {
        let folders = (try? FileManager.default.contentsOfDirectory(at: bundleEngines, includingPropertiesForKeys: nil)) ?? []
        return folders.sorted { $0.lastPathComponent < $1.lastPathComponent }.compactMap { folder in
            guard let data = try? Data(contentsOf: folder.appendingPathComponent("plugin.json")) else { return nil }
            do {
                return (folder, try JSONDecoder().decode(Manifest.self, from: data))
            } catch {
                // A broken manifest would otherwise just vanish from the model list.
                FileHandle.standardError.write(Data("Engine \(folder.lastPathComponent): plugin.json is invalid: \(error)\n".utf8))
                return nil
            }
        }
    }

    static func isInstalled(_ manifest: Manifest, in enginesDir: URL) -> Bool {
        let folder = enginesDir.appendingPathComponent(manifest.id).appendingPathComponent(manifest.version)
        let fm = FileManager.default
        return fm.fileExists(atPath: folder.appendingPathComponent(".installed").path)
            && fm.fileExists(atPath: folder.appendingPathComponent("venv/bin/python3").path)
    }

    /// Bundled engines that are not installed at their bundled version.
    static func missing(bundleEngines: URL, enginesDir: URL) -> [Manifest] {
        bundled(in: bundleEngines).map(\.manifest).filter { !isInstalled($0, in: enginesDir) }
    }

    /// Installs every missing engine. `stage` receives progress text. Returns nil on success,
    /// or a one-line reason with the command output that failed.
    static func installMissing(bundleEngines: URL, sdk: URL, enginesDir: URL, uv: String,
                               defaultPython: String, stage: @Sendable (String) -> Void) -> String? {
        let fm = FileManager.default
        for (source, engine) in bundled(in: bundleEngines) where !isInstalled(engine, in: enginesDir) {
            let python = engine.python ?? defaultPython
            stage("Installing the \(engine.name) engine (Python \(python))...")
            let parent = enginesDir.appendingPathComponent(engine.id, isDirectory: true)
            let staging = parent.appendingPathComponent(".install-\(engine.version)", isDirectory: true)
            let final = parent.appendingPathComponent(engine.version, isDirectory: true)
            func fail(_ reason: String) -> String {
                try? fm.removeItem(at: staging)
                return "\(engine.name): \(reason)"
            }
            try? fm.removeItem(at: staging)
            do {
                try fm.createDirectory(at: parent, withIntermediateDirectories: true)
                try fm.copyItem(at: source, to: staging)
                let sdkDir = sdk.deletingLastPathComponent()
                try fm.copyItem(at: sdk, to: staging.appendingPathComponent("src/plugin_rpc.py"))
                try fm.copyItem(at: sdkDir.appendingPathComponent("music_engine.py"),
                                to: staging.appendingPathComponent("src/music_engine.py"))
                try fm.copyItem(at: sdkDir.appendingPathComponent("music_lora.py"),
                                to: staging.appendingPathComponent("src/music_lora.py"))
            } catch {
                return fail("could not copy the engine: \(error.localizedDescription)")
            }

            let venv = staging.appendingPathComponent("venv", isDirectory: true)
            let py = venv.appendingPathComponent("bin/python3").path
            let statusScript = staging.appendingPathComponent("src/plugin.py").path

            // Reuse an already-installed sibling venv when Python and pinned requirements match,
            // avoiding multi-gigabyte network fetches on code-only engine updates.
            var reusedReady = false
            if let existingVenv = reusableVenv(in: parent, matching: staging, python: python, defaultPython: defaultPython) {
                stage("Updating the \(engine.name) engine...")
                if (try? fm.copyItem(at: existingVenv, to: venv)) != nil,
                   run(py, [statusScript, "status"]).status == 0 {
                    reusedReady = true
                } else {
                    try? fm.removeItem(at: venv)
                }
            }

            if !reusedReady {
                var result = run(uv, ["venv", "--python", python, venv.path])
                guard result.status == 0 else {
                    return fail("could not create its Python \(python) environment:\n\(tail(result.output))")
                }
                result = pipInstall(uv: uv, python: py, args: ["-r", staging.appendingPathComponent("requirements.txt").path])
                guard result.status == 0 else {
                    return fail("installing its packages failed (check your network connection, then retry):\n\(tail(result.output))")
                }
                let enginePackage = staging.appendingPathComponent("engine-requirements.txt")
                if fm.fileExists(atPath: enginePackage.path) {
                    // The engine package itself, without its own pins: they would replace the ones
                    // requirements.txt chose for this Python.
                    result = pipInstall(uv: uv, python: py, args: ["--no-deps", "-r", enginePackage.path])
                    guard result.status == 0 else {
                        return fail("installing the engine package failed:\n\(tail(result.output))")
                    }
                }
                result = run(py, [statusScript, "status"])
                guard result.status == 0 else {
                    return fail("the installed engine does not start:\n\(tail(result.output))")
                }
            }

            do {
                try Data().write(to: staging.appendingPathComponent(".installed"))
                try? fm.removeItem(at: final)
                try fm.moveItem(at: staging, to: final)
            } catch {
                return fail("could not finish the install: \(error.localizedDescription)")
            }
            for old in (try? fm.contentsOfDirectory(at: parent, includingPropertiesForKeys: nil)) ?? []
            where ![engine.version, "data"].contains(old.lastPathComponent) && !old.lastPathComponent.hasPrefix(".") {
                try? fm.removeItem(at: old)
            }
        }
        return nil
    }

    /// Finds an installed sibling version whose Python and requirements match `staging` byte-for-byte.
    private static func reusableVenv(in parent: URL, matching staging: URL, python: String, defaultPython: String) -> URL? {
        struct PythonManifest: Decodable { let python: String? }
        let fm = FileManager.default
        guard let targetReq = try? Data(contentsOf: staging.appendingPathComponent("requirements.txt")) else { return nil }
        let targetEngReq = try? Data(contentsOf: staging.appendingPathComponent("engine-requirements.txt"))
        let entries = (try? fm.contentsOfDirectory(at: parent, includingPropertiesForKeys: nil)) ?? []
        for candidate in entries.sorted(by: { $0.lastPathComponent > $1.lastPathComponent }) {
            let name = candidate.lastPathComponent
            if name == "data" || name.hasPrefix(".") { continue }
            let venv = candidate.appendingPathComponent("venv", isDirectory: true)
            guard fm.fileExists(atPath: candidate.appendingPathComponent(".installed").path),
                  fm.fileExists(atPath: venv.appendingPathComponent("bin/python3").path),
                  let candReq = try? Data(contentsOf: candidate.appendingPathComponent("requirements.txt")),
                  candReq == targetReq,
                  (try? Data(contentsOf: candidate.appendingPathComponent("engine-requirements.txt"))) == targetEngReq,
                  let manifestData = try? Data(contentsOf: candidate.appendingPathComponent("plugin.json")),
                  let oldManifest = try? JSONDecoder().decode(PythonManifest.self, from: manifestData),
                  (oldManifest.python ?? defaultPython) == python
            else { continue }
            return venv
        }
        return nil
    }

    /// Tries uv's local wheel cache (`--offline`) first so cached installs never hang on network timeouts.
    private static func pipInstall(uv: String, python: String, args: [String]) -> (status: Int32, output: String) {
        let offline = run(uv, ["pip", "install", "--offline", "--python", python] + args)
        if offline.status == 0 { return offline }
        return run(uv, ["pip", "install", "--python", python] + args)
    }

    private static func run(_ executable: String, _ arguments: [String]) -> (status: Int32, output: String) {
        EngineProcess.run(python: executable, arguments: arguments, environment: ProcessInfo.processInfo.environment)
    }

    private static func tail(_ output: String, lines: Int = 8) -> String {
        output.split(separator: "\n", omittingEmptySubsequences: true).suffix(lines).joined(separator: "\n")
    }
}
