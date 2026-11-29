import Foundation

/// Shared environment and synchronous launcher for engine (Python) processes.
enum EngineProcess {
    /// Inherited environment plus the engine's data-location variables; `extra` wins.
    static func environment(home: String, db: String, outputDir: String, modelsDir: String,
                            extra: [String: String] = [:]) -> [String: String] {
        var env = ProcessInfo.processInfo.environment
        env["PYTHONUNBUFFERED"] = "1"
        env["MUSICSTUDIO_HOME"] = home
        env["MUSICSTUDIO_DB"] = db
        env["MUSICSTUDIO_OUTPUT_DIR"] = outputDir
        env["MUSICSTUDIO_MODELS_DIR"] = modelsDir
        env.merge(extra) { _, new in new }
        return env
    }

    /// Runs an executable with an argument vector (no shell, so paths with spaces or
    /// quotes pass through intact). Returns the exit status and merged stdout/stderr.
    static func run(python: String, arguments: [String],
                    environment: [String: String]) -> (status: Int32, output: String) {
        let task = Process()
        let pipe = Pipe()
        task.standardOutput = pipe
        task.standardError = pipe
        task.standardInput = nil
        task.executableURL = URL(fileURLWithPath: python)
        task.arguments = arguments
        task.environment = environment
        do {
            try task.run()
            let data = pipe.fileHandleForReading.readDataToEndOfFile()
            task.waitUntilExit()
            return (task.terminationStatus, String(data: data, encoding: .utf8) ?? "")
        } catch {
            return (-1, error.localizedDescription)
        }
    }
}
