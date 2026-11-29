import Foundation

/// Installs the music engines bundled in `Resources/engines` (docs/ENGINE_PLUGINS.md), each into
/// `<engines>/<id>/<version>/` with its own Python environment. An install is complete once its
/// `.installed` marker exists. A failed install leaves no version folder behind, and a newer
/// version replaces the old one while keeping the engine's `data/` folder. Runs off the main
/// thread during setup, because an install takes minutes.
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
                try fm.copyItem(at: sdk, to: staging.appendingPathComponent("src/plugin_rpc.py"))
                if engine.engine.lora_stages != nil {
                    try fm.copyItem(at: sdk.deletingLastPathComponent().appendingPathComponent("music_lora.py"),
                                    to: staging.appendingPathComponent("src/music_lora.py"))
                }
            } catch {
                return fail("could not copy the engine: \(error.localizedDescription)")
            }
            let venv = staging.appendingPathComponent("venv", isDirectory: true)
            let py = venv.appendingPathComponent("bin/python3").path
            var result = run(uv, ["venv", "--python", python, venv.path])
            guard result.status == 0 else {
                return fail("could not create its Python \(python) environment:\n\(tail(result.output))")
            }
            result = run(uv, ["pip", "install", "--python", py, "-r", staging.appendingPathComponent("requirements.txt").path])
            guard result.status == 0 else {
                return fail("installing its packages failed (check your network connection, then retry):\n\(tail(result.output))")
            }
            let enginePackage = staging.appendingPathComponent("engine-requirements.txt")
            if fm.fileExists(atPath: enginePackage.path) {
                // The engine package itself, without its own pins: they would replace the ones
                // requirements.txt chose for this Python.
                result = run(uv, ["pip", "install", "--python", py, "--no-deps", "-r", enginePackage.path])
                guard result.status == 0 else {
                    return fail("installing the engine package failed:\n\(tail(result.output))")
                }
            }
            result = run(py, [staging.appendingPathComponent("src/plugin.py").path, "status"])
            guard result.status == 0 else {
                return fail("the installed engine does not start:\n\(tail(result.output))")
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

    private static func run(_ executable: String, _ arguments: [String]) -> (status: Int32, output: String) {
        EngineProcess.run(python: executable, arguments: arguments, environment: ProcessInfo.processInfo.environment)
    }

    private static func tail(_ output: String, lines: Int = 8) -> String {
        output.split(separator: "\n", omittingEmptySubsequences: true).suffix(lines).joined(separator: "\n")
    }
}
