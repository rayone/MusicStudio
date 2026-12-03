import Foundation

/// Installs, launches and runs local plugins (docs/PLUGINS.md).
///
/// Plugins ship as source inside the app bundle (`Resources/plugins/<id>/`) and are installed
/// on request into `~/.MusicStudio/plugins/<id>/<version>/` with their own Python environment.
/// A plugin process starts on its first job and exits `idleSeconds` after its last one, or as
/// soon as the music model starts generating, so only one heavyweight model is loaded at a time.
@MainActor
final class PluginHost: ObservableObject {
    struct Manifest: Decodable, Identifiable, Equatable {
        struct License: Decodable, Equatable {
            let name: String
            let file: String
            let commercial_use: Bool
            let summary: String?
        }
        struct Model: Decodable, Equatable {
            let repo: String
            let revision: String
            let bytes: Int64
        }
        let id: String
        let name: String
        let version: String
        let `protocol`: Int
        let description: String?
        let capabilities: [String]
        let run: [String]
        let python: String?
        let license: License
        let models: [Model]
        let memory_estimate_bytes: Int64?

        var downloadBytes: Int64 { models.reduce(0) { $0 + $1.bytes } }
    }

    enum Activity: Equatable {
        case installing(stage: String, fraction: Double?)
        case failed(String)
    }

    static let protocolVersion = 1
    static let idleSeconds: TimeInterval = 60

    /// `$MUSICSTUDIO_PLUGINS_DIR`, else `~/.MusicStudio/plugins`.
    static var root: URL {
        if let custom = ProcessInfo.processInfo.environment["MUSICSTUDIO_PLUGINS_DIR"], !custom.isEmpty {
            return URL(fileURLWithPath: custom, isDirectory: true)
        }
        return FileManager.default.homeDirectoryForCurrentUser
            .appendingPathComponent(".MusicStudio/plugins", isDirectory: true)
    }

    /// Plugins this build can install.
    @Published private(set) var bundled: [Manifest] = []
    /// Installed version of each plugin, by id.
    @Published private(set) var installed: [String: Manifest] = [:]
    /// Install progress or the last install failure, by id.
    @Published var activity: [String: Activity] = [:]
    /// Installed plugins the user has switched on.
    @Published private(set) var enabled: Set<String>

    /// Console output: plugin stderr and host events. `isError` marks failures.
    var onLog: ((_ isError: Bool, _ message: String) -> Void)?

    /// Runs when no plugin job is running, so work held back for one (a worker start) can go.
    var onIdle: (() -> Void)?

    /// Set while the music model is generating. One heavyweight job runs at a time: plugin jobs
    /// wait until it is cleared (the worker pausing after a song, or the queue draining), and
    /// idle plugin processes exit when it is set.
    var generationActive = false {
        didSet {
            guard generationActive != oldValue else { return }
            if generationActive { stopIdleSessions() } else { pumpJobs() }
        }
    }

    /// A plugin job is running now (queued jobs do not count).
    var isRunningJob: Bool { runningJob != nil }

    struct PendingJob {
        let token: UUID
        let pluginId: String
        let method: String
        let params: [String: Any]
        let progress: PluginSession.Progress?
        let completion: PluginSession.Completion
        /// The song file the job writes into, when it has one.
        var audioPath: String? { params["audio_path"] as? String }
    }
    struct RunningJob {
        let token: UUID
        let pluginId: String
        let audioPath: String?
        var requestId: Int?
        var cancelRequested = false
    }
    var jobQueue: [PendingJob] = []
    var runningJob: RunningJob?
    /// Other writers of song files (the user's rating): waiting for a file, or holding it.
    typealias FileWork = (path: String, work: (_ done: @escaping () -> Void) -> Void)
    var fileWaiters: [FileWork] = []
    var heldPaths: Set<String> = []

    let bundleRoot: URL
    let uv: String?
    var sessions: [String: PluginSession] = [:]
    var starting: [String: Task<PluginSession?, Never>] = [:]
    var idleTokens: [String: UUID] = [:]
    /// Memory a new job can use; the system figure, replaceable to test low-memory behaviour.
    var memoryAvailable: () -> UInt64 = PluginHost.systemAvailableMemory
    private static let enabledKey = "enabledPlugins"

    init(bundleRoot: URL, uv: String?) {
        self.bundleRoot = bundleRoot
        self.uv = uv
        self.enabled = Set(UserDefaults.standard.stringArray(forKey: Self.enabledKey) ?? [])
        refresh()
        updateInstalledPlugins()
    }

    /// Installed and switched on: the app may hand it work.
    func isActive(_ id: String) -> Bool { installed[id] != nil && enabled.contains(id) }

    func setEnabled(_ id: String, _ on: Bool) {
        if on { enabled.insert(id) } else { enabled.remove(id) }
        UserDefaults.standard.set(enabled.sorted(), forKey: Self.enabledKey)
        if !on { stop(id) }
    }

    /// Rescans the bundled plugin sources and the installed versions.
    func refresh() {
        let fm = FileManager.default
        bundled = ((try? fm.contentsOfDirectory(at: bundleRoot, includingPropertiesForKeys: nil)) ?? [])
            .compactMap { Self.manifest(in: $0) }
            .sorted { $0.name < $1.name }
        var found: [String: Manifest] = [:]
        for pluginDir in (try? fm.contentsOfDirectory(at: Self.root, includingPropertiesForKeys: nil)) ?? [] {
            let versions = ((try? fm.contentsOfDirectory(at: pluginDir, includingPropertiesForKeys: nil)) ?? [])
                .filter { !$0.lastPathComponent.hasPrefix(".") && $0.lastPathComponent != "data" }
                .compactMap { Self.manifest(in: $0) }
                .filter { $0.id == pluginDir.lastPathComponent && $0.protocol == Self.protocolVersion }
            if let latest = versions.max(by: { $0.version.compare($1.version, options: .numeric) == .orderedAscending }) {
                found[latest.id] = latest
            }
        }
        installed = found
    }

    func versionFolder(_ manifest: Manifest) -> URL {
        Self.root.appendingPathComponent(manifest.id, isDirectory: true)
            .appendingPathComponent(manifest.version, isDirectory: true)
    }

    func dataFolder(_ id: String) -> URL {
        Self.root.appendingPathComponent(id, isDirectory: true).appendingPathComponent("data", isDirectory: true)
    }

    private static func manifest(in folder: URL) -> Manifest? {
        guard let data = try? Data(contentsOf: folder.appendingPathComponent("plugin.json")) else { return nil }
        return try? JSONDecoder().decode(Manifest.self, from: data)
    }

    func log(_ message: String, error: Bool = false) { onLog?(error, message) }
}
