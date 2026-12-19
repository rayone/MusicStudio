import Foundation
import SwiftUI
import AVFoundation
import AppKit
import Combine
import Darwin
import IOKit
import IOKit.pwr_mgt

@MainActor
public class StudioViewModel: ObservableObject {
    public let homeDirectory: URL
    public let dbPath: String
    public let pythonBin: String
    public let studioScript: String

    // MARK: - Model Selection & Visibility Configuration
    @Published public var selectedModel: String = ""
    @Published public var selectedModelFamily: ModelFamily = .primary
    @Published public var availableModels: [String] = []
    @Published public var modelNames: [String: String] = [:]
    @Published var musicLoRAs: [MusicLoRAEntry] = []
    @Published var musicLoRABusy = false
    @Published var musicLoRAError: String?
    let musicLoRAQueue = DispatchQueue(label: "studio.music-lora.serial")

    /// Set of model IDs that the user chose to display in the main header model menu.
    @Published public var displayedModelIds: Set<String> = {
        if let saved = UserDefaults.standard.stringArray(forKey: "displayedModelIds"), !saved.isEmpty {
            return Set(saved)
        }
        return Set(ModelCatalog.bundledModels.map(\.id))
    }() {
        didSet {
            UserDefaults.standard.set(Array(displayedModelIds), forKey: "displayedModelIds")
        }
    }

    public func isModelDisplayed(id: String) -> Bool {
        displayedModelIds.contains(id)
    }

    public func setModelDisplay(id: String, displayed: Bool) {
        if displayed {
            displayedModelIds.insert(id)
        } else if displayedModelIds.count > 1 {
            displayedModelIds.remove(id)
        }
    }

    public func enableAllModelsDisplay() {
        displayedModelIds = Set(ModelCatalog.bundledModels.map(\.id))
    }

    public func enableOnlyRecommendedModels() {
        let rec = Set(ModelCatalog.bundledModels.filter(\.recommended).map(\.id))
        displayedModelIds = rec.isEmpty ? Set(ModelCatalog.bundledModels.prefix(2).map(\.id)) : rec
    }
    // MARK: - Prompt & Lyrics Inputs
    /// The song's title: it names the output files, tags and history row. Filled from a
    /// Songwriter import, a reloaded render or a preset; anything typed here wins.
    @Published public var songTitle: String = ""
    @Published public var caption: String = "Dark trap beat, 140 BPM, heavy 808s, male vocal"
    /// Default sample lyrics shown on first launch; replaced automatically when a template
    /// provides its own lyric segment blueprint.
    private static let defaultSampleLyrics = """
[verse 1]
Neon lights reflecting on the wet pavement
Walking through the city where the dreams are made
Rhythm in the concrete, pulse inside the veins
Turn the sound up, let it wash away the pain

[chorus]
Echoes in the midnight, bass is running deep
Electric frequency that never falls asleep
Catch the melody, hold it in your hands
Sound of the future rolling through the land
"""
    @Published public var lyrics: String = StudioViewModel.defaultSampleLyrics
    /// Tracks the last template lyric skeleton auto-loaded so switching templates cleanly
    /// swaps skeletons while never clobbering lyrics the user actually wrote.
    private var lastAppliedTemplateLyrics: String = ""
    @Published public var hasPendingTemplateLyricStructure: Bool = false
    @Published public var isInstrumental: Bool = false
    @Published public var abcScoreText: String = "" {
        didSet {
            // Any manual edit (not a programmatic engine load) marks the score as user-owned
            if !isLoadingEngineScore {
                let hasScore = !abcScoreText.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
                abcScoreIsUserEdited = hasScore
                if hasScore, cotMode == .off, engineSpec?.control("abc") != nil {
                    cotMode = scoreFollowingMode
                }
            }
        }
    }
    public var abcScoreIsUserEdited: Bool = false
    var isLoadingEngineScore: Bool = false
    @Published public var coverLanguage: String = "auto"
    @Published public var transcribeStatus: String? = nil
    @Published public var isComposingScore: Bool = false
    // Lyrics Library (FR-006)
    @Published public var availableLyricSets: [LyricSet] = []


    // MARK: - Parameters
    @Published public var duration: Double = 180.0 {
        didSet { if duration != oldValue { updatePreClickEta() } }
    }
    @Published var timeWishSeconds: Double = 0
    @Published public var steps: Int = 30 {
        didSet { if steps != oldValue { updatePreClickEta() } }
    }
    @Published public var guidance: Double = 1.7
    @Published public var cotMode: CoTMode = .full {
        didSet { if cotMode != oldValue { updatePreClickEta() } }
    }
    /// Whether the selected engine supports symbolic ABC scores (shown on Create tab).
    public var showsAbcEditor: Bool { engineSpec?.control("abc") != nil }
    /// The ABC score is consumed only by engines that list it (YuE2's symbolic planning).
    public var usesAbcScore: Bool { engineSpec?.control("abc") != nil && cotMode != .off }
    // Seed configuration (FR-010)
    @Published public var isSeedLocked: Bool = false
    @Published public var lockedSeedString: String = ""
    @Published public var outputFormat: AudioFormat = .mp3
    @Published public var batchCount: Int = 1

    // Heights for resizable editors (persisted in UserDefaults)
    @Published public var templateLibraryHeight: CGFloat = 220 {
        didSet { UserDefaults.standard.set(Double(templateLibraryHeight), forKey: "layoutTemplateLibraryHeight") }
    }
    @Published public var isTemplateLibraryCollapsed: Bool = false {
        didSet { UserDefaults.standard.set(isTemplateLibraryCollapsed, forKey: "layoutTemplateLibraryCollapsed") }
    }
    @Published public var promptEditorHeight: CGFloat = 180 {
        didSet { UserDefaults.standard.set(Double(promptEditorHeight), forKey: "layoutPromptEditorHeight") }
    }
    @Published public var lyricsEditorHeight: CGFloat = 140 {
        didSet { UserDefaults.standard.set(Double(lyricsEditorHeight), forKey: "layoutLyricsEditorHeight") }
    }
    @Published public var abcEditorHeight: CGFloat = 60 {
        didSet { UserDefaults.standard.set(Double(abcEditorHeight), forKey: "layoutAbcEditorHeight") }
    }
    // MARK: - Progress & Status
    @Published public var isGenerating: Bool = false
    /// Processing state is persisted so a deliberately-paused queue does not auto-run on relaunch.
    @Published public var isQueuePaused: Bool = UserDefaults.standard.bool(forKey: "queueProcessingPaused")
    @Published public var statusText: String = "Ready"
    @Published public var liveStage: String = ""
    @Published public var liveEtaString: String = ""
    @Published public var preClickEtaString: String = ""
    /// Estimated wall-clock seconds for a single song at current params (calibrated or formula).
    @Published public var estimatedSongSeconds: Double = 0
    /// "when the currently-running/next song will finish" — human string.
    @Published public var nextFinishEtaString: String = ""
    /// Total estimated remaining processing time for the active/paused queue.
    @Published public var queueRemainingSeconds: Double = 0
    /// "when everything in the queue will finish" — human string.
    @Published public var queueFinishEtaString: String = ""
    /// Live remaining seconds for the currently-running song (estimate minus elapsed).
    @Published public var liveRemainingSeconds: Double = 0
    /// Wall-clock start of the currently-running song, for live remaining computation.
    var generationStartTime: Date?
    /// 0..1 completion of the currently-running song, driven by the active stage
    /// (AR frames / NAR steps / Flow chunks). Used for the running-row progress bar.
    @Published public var liveProgressFraction: Double = 0
    /// True when wall-clock runtime has exceeded the historical estimate. At that point
    /// an exact countdown would be dishonest; UI shows “Finishing…” until completion.
    @Published public var isEtaOverrun: Bool = false
    /// Repeating 1s timer that keeps the countdown/clock ETAs live between engine events.
    private var etaTicker: Timer?
    /// In-flight SongBench work by generation id, shown on that track's Eval pill:
    /// "Waiting", "Loading", "Scoring 40%", "Saving".
    @Published public var evalProgress: [Int: String] = [:]
    public var isEvaluationRunning: Bool { evaluationToken != nil }

    // MiniMax Progress metrics
    @Published public var currentArFrame: Int = 0
    @Published public var totalArFrames: Int = 0
    @Published public var currentArFps: Double = 0.0
    @Published public var currentFlowChunk: Int = 0

    // YuE2 Progress metrics
    @Published public var currentNarStep: Int = 0
    @Published public var totalNarSteps: Int = 32

    // Console logs (FR-001)
    @Published public var logEntries: [LogEntry] = []
    @Published public var logs: [String] = []
    @Published public var showConsole: Bool = false
    // MARK: - Navigation Tabs (FR-002)
    public enum MainTab: String, CaseIterable, Identifiable {
        case create = "create"
        case studio = "studio"
        public var id: String { rawValue }
    }

    @Published public var selectedTab: MainTab = {
        let saved = UserDefaults.standard.string(forKey: "selectedMainTab") ?? "create"
        return MainTab(rawValue: saved) ?? .create
    }() {
        didSet {
            UserDefaults.standard.set(selectedTab.rawValue, forKey: "selectedMainTab")
            if selectedTab == .studio {
                hasUnviewedGenerations = false
            }
            appendLog(component: .ui, level: .info, message: "Switched main tab to \(selectedTab.rawValue.capitalized)", detail: "tab=\(selectedTab.rawValue)")
        }
    }

    @Published public var hasUnviewedGenerations: Bool = false
    @Published public var selectedLogComponents: Set<LogComponent> = Set(LogComponent.allCases)
    @Published public var selectedLogLevel: LogLevel = .trace
    // MARK: - Prompt Token Safety (FR-007)
    public var totalPromptTokens: Int {
        let textLen = caption.count + lyrics.count
        return Int(ceil(Double(textLen) / 3.5)) + 24
    }

    public var tokenColor: Color {
        if totalPromptTokens > 5000 {
            return Theme.red
        } else if totalPromptTokens > 4500 {
            return Theme.orange
        } else if totalPromptTokens > 3800 {
            return Theme.yellow
        } else {
            return Theme.comment
        }
    }

    @Published public var logSearchText: String = ""

    public var filteredLogEntries: [LogEntry] {
        logEntries.filter { entry in
            guard entry.level >= selectedLogLevel else { return false }
            guard selectedLogComponents.contains(entry.component) else { return false }
            if !logSearchText.isEmpty {
                return entry.plain.localizedCaseInsensitiveContains(logSearchText)
            }
            return true
        }
    }

    public func appendLog(component: LogComponent, level: LogLevel = .info, message: String, detail: String = "") {
        let entry = LogEntry(component: component, level: level, message: message, detail: detail)
        logEntries.append(entry)
        logs.append(entry.plain)
        if logEntries.count > 5000 {
            logEntries.removeFirst(1000)
            logs.removeFirst(1000)
        }
    }

    public func appendLog(_ rawText: String, component: LogComponent = .app, level: LogLevel = .info) {
        var comp = component
        var lvl = level
        var msg = rawText
        let det = ""

        if rawText.hasPrefix("["), let closingIdx = rawText.firstIndex(of: "]") {
            let tag = String(rawText[rawText.index(after: rawText.startIndex)..<closingIdx]).lowercased()
            let remainder = String(rawText[rawText.index(after: closingIdx)...]).trimmingCharacters(in: .whitespaces)
            msg = remainder
            switch tag {
            case "queue": comp = .queue
            case "worker": comp = .worker
            case "model": comp = .model
            case "power": comp = .power
            case "setup": comp = .setup
            case "hf": comp = .hf
            case "autoregressive", "ar": comp = .ar; lvl = .debug
            case "flowmatching", "flow", "dit": comp = .flow; lvl = .debug
            case "nar": comp = .nar; lvl = .debug
            case "vae": comp = .vae
            case "plan", "cot": comp = .cot
            case "convert": comp = .convert
            case "loudness": comp = .loudness
            case "tags": comp = .tags
            case "db": comp = .db
            case "search": comp = .search
            case "embed": comp = .embed
            case "timing": comp = .model; lvl = .debug
            case "error": comp = .worker; lvl = .error
            default: break
            }
        }

        appendLog(component: comp, level: lvl, message: msg, detail: det)
    }

    public func clearLogs() {
        logEntries.removeAll()
        logs.removeAll()
    }
    // History & Queue
    @Published public var history: [GenerationHistoryItem] = []
    @Published public var historySortOrder = [KeyPathComparator(\GenerationHistoryItem.timestamp, order: .reverse)] {
        didSet { history.sort(using: historySortOrder) }
    }
    /// Serializes engine schema work and user-score writes off the main thread.
    private let engineQueue = DispatchQueue(label: "studio.engine.serial")

    /// Environment for every engine process; extras are merged per call site.
    var engineEnvironment: [String: String] {
        Self.makeEngineEnvironment(home: homeDirectory.path, db: dbPath)
    }

    private static func makeEngineEnvironment(home: String, db: String) -> [String: String] {
        EngineProcess.environment(
            home: home, db: db,
            outputDir: UserDefaults.standard.string(forKey: "outputDirectory") ?? SetupManager.defaultOutputDirectory.path,
            modelsDir: ModelCatalog.modelsDirectory.path)
    }
    @Published public var queueJobs: [QueueJobItem] = []
    @Published public var queuePending: Int = 0
    /// Queued job currently loaded into the Create editor for live parameter editing.
    @Published public var editingQueueJobId: Int? = nil
    @Published public var editingQueueJobModified: Bool = false
    var editingQueueJobOriginal: QueueJobRecord? = nil
    var editingQueueJobLastAbcText: String = ""
    var editingQueueJobLastAbcPath: String? = nil
    var editingQueueJobSeed: Int = 0
    var isLoadingQueueJob: Bool = false
    var hasPendingQueueJobEdit: Bool = false
    var queueEditSaveWorkItem: DispatchWorkItem? = nil
    var queueEditCancellables = Set<AnyCancellable>()
    @Published public var songwriterSongs: [SongwriterSongSummary] = [] {
        didSet { songwriterListVersion &+= 1 }
    }
    /// Which Songwriter takes this library has rendered or queued.
    @Published public private(set) var songwriterLocalState = SongwriterLocalState()
    /// Bumped whenever the song list or local state changes, so views rebuild derived data once.
    @Published public private(set) var songwriterListVersion = 0
    /// Takes whose jobs are being created right now (detail fetches are still in flight).
    private var songwriterQueuing: Set<String> = []
    @Published public var isLoadingSongwriter: Bool = false
    @Published public var songwriterError: String? = nil
    @Published public var showSongwriterPopover: Bool = false
    @Published public var selectedSongwriterId: String? = nil
    @Published public var selectedSongwriterRevision: Int? = nil
    @Published public var selectedSongwriterTitle: String? = nil
    @Published public var selectedSongwriterGenre: String? = nil
    @Published public var selectedSongwriterSubgenre: String? = nil
    @Published public var songwriterLastConnectedAt: Date? = nil

    // Presets & Templates
    public struct TemplateMetadataFacet: Identifiable, Equatable {
        public let id: String
        public let label: String
        public let count: Int
    }

    @Published public var templates: [PromptTemplate] = []
    @Published public var filteredTemplates: [PromptTemplate] = []
    @Published public var selectedTemplate: PromptTemplate? = nil
    @Published var lastAppliedAdaptation: AdaptedTemplateResult? = nil
    @Published public var templateLoadNote: String = ""
    @Published public var showTemplateBrowser: Bool = false
    /// "all", "universal", or a model family rawValue derived from template metadata.
    @Published public var templateModelFilter: String = "all" {
        didSet {
            guard !isUpdatingTemplateFilters else { return }
            recomputeTemplateFacets()
            filterTemplates()
        }
    }
    /// True when filtering to templates starred (`is_favorite`) in metadata.
    @Published public var favoritesOnlyFilter: Bool = false {
        didSet {
            guard !isUpdatingTemplateFilters else { return }
            recomputeTemplateFacets()
            filterTemplates()
        }
    }
    @Published public var selectedGenreFilter: String = "All" {
        didSet {
            guard !isUpdatingTemplateFilters else { return }
            filterTemplates()
        }
    }
    /// Dynamic model pills computed strictly from templates' `model_family` metadata (only count > 0).
    @Published public private(set) var availableModelFacets: [TemplateMetadataFacet] = []
    /// Dynamic genre pills computed strictly from templates' `genre` metadata (only count > 0).
    @Published public private(set) var availableGenres: [TemplateMetadataFacet] = []
    /// Live count of templates with `is_favorite == true` in metadata.
    @Published public private(set) var favoriteTemplateCount: Int = 0
    /// Dynamic advanced-filter options computed strictly from existing template metadata.
    @Published public private(set) var availableKeys: [String] = []
    @Published public private(set) var availableScales: [String] = []
    @Published public private(set) var availableVocals: [String] = []
    @Published public private(set) var availableTimeSignatures: [String] = []
    @Published public private(set) var availableVocalRegisters: [String] = []
    @Published public private(set) var availableLanguages: [String] = []
    private var isUpdatingTemplateFilters = false
    @Published public var searchQuery: String = "" {
        didSet {
            let wasEmpty = oldValue.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
            if wasEmpty && isSearching {
                sortColumn = "match"
                sortAscending = true
            } else if !isSearching && sortColumn == "match" {
                sortColumn = "created"
                sortAscending = false
            }
            scheduleTemplateSearch()
        }
    }
    public var isSearching: Bool { !searchQuery.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty }
    /// Templates listed because their mood/genre synonyms match the query, after exact word matches.
    @Published public private(set) var relatedTemplateIDs: Set<String> = []
    @Published public private(set) var isFindingRelated = false
    private var presetIndex = PresetSearchIndex()
    private var searchWorkItem: DispatchWorkItem?
    /// "created" (newest first) by default; "match" when searching.
    @Published public var sortColumn: String = "created"
    @Published public var sortAscending: Bool = false
    @Published public var activeKeywords: [String] = []
    @Published public var allKeywords: [Keyword] = []
    @Published public var selectedKey: String = "All"
    @Published public var selectedScale: String = "All"
    @Published public var selectedVocal: String = "All"
    @Published public var selectedTimeSignature: String = "All"
    @Published public var selectedVocalRegister: String = "All"
    @Published public var selectedLanguage: String = "All"
    // Audio Playback
    @Published public var isPlayingAudio: Bool = false
    @Published public var currentPlayingFile: String? = nil
    @Published public var audioProgress: Double = 0.0
    @Published public var audioDuration: Double = 0.0
    @Published var playbackError: String?

    // MARK: - Studio Tab (inspector + spectrogram)
    /// Track selected in the Studio library, driving the metadata inspector + spectrogram.
    @Published public var selectedTrack: GenerationHistoryItem? = nil
    /// Cached spectrogram PNG path keyed by audio file; nil value = render in flight.
    @Published public var spectrogramPaths: [String: String] = [:]
    private var spectrogramInFlight: Set<String> = []

    // MARK: - Studio Tab (VST/AU plugin)
    /// Currently loaded external effect plugin + its parameters (nil = none loaded).
    @Published public var loadedPlugin: VSTPlugin? = nil
    /// Editable parameter list, kept separate so SwiftUI can bind each row.
    @Published public var pluginParameters: [VSTParameter] = []
    /// True while loading a plugin's parameters or rendering through it.
    @Published public var pluginBusy: Bool = false
    /// Last plugin error/status message for the inspector.
    @Published public var pluginStatus: String = ""
    /// Path of the file produced by the last plugin render, for playback.
    @Published public var pluginOutputFile: String? = nil
    /// How the loaded plugin runs: real-time AU node, or offline re-render (VST3, or an AU
    /// that couldn't be hosted live).
    public enum PluginEngineMode: String { case realtimeAU, offline, none }
    @Published public var pluginEngineMode: PluginEngineMode = .none
    /// True once a live AU node is active in the playback graph.
    @Published public var pluginLiveActive: Bool = false
    /// Live plugin bypass state, mirrored from the engine for the player UI toggle.
    @Published public var effectBypassed: Bool = false
    /// Debounce handle for VST3 near-real-time re-render.
    private var vstRerenderWork: DispatchWorkItem?
    private let auWindow = AudioUnitWindowController()
    /// Description of the active live AU, reused for offline "Save Audio" renders.
    private var liveAUDescription: AudioComponentDescription?
    /// Temp WAV currently used for VST3 preview playback; replaced on each re-render.
    private var vstPreviewFile: URL?

    // MARK: - Unified Settings
    public enum SettingsTab: String, CaseIterable, Identifiable {
        case api = "api"
        case models = "models"
        case defaults = "defaults"
        case layout = "layout"
        case storage = "storage"
        case plugins = "plugins"

        public var id: String { rawValue }

        public var title: String {
            switch self {
            case .api: return "API & Endpoint"
            case .models: return "Models & Weights"
            case .defaults: return "Generation Defaults"
            case .layout: return "Layout & Interface"
            case .storage: return "Storage & System"
            case .plugins: return "Plugins"
            }
        }

        public var icon: String {
            switch self {
            case .api: return "network"
            case .models: return "cpu"
            case .defaults: return "slider.horizontal.3"
            case .layout: return "uiwindow.split.2x1"
            case .storage: return "internaldrive"
            case .plugins: return "puzzlepiece.extension"
            }
        }
    }

    @Published public var settingsTab: SettingsTab = .api
    @Published public var isSongwriterEnabled: Bool = SongwriterAPI.isEnabled {
        didSet {
            SongwriterAPI.isEnabled = isSongwriterEnabled
            if !isSongwriterEnabled {
                songwriterSongs = []
                songwriterError = nil
            }
        }
    }

    // Layout Preferences
    @Published public var showEtaHeader: Bool = true {
        didSet { UserDefaults.standard.set(showEtaHeader, forKey: "layoutShowEtaHeader") }
    }
    @Published public var showSongwriterInHeader: Bool = true {
        didSet { UserDefaults.standard.set(showSongwriterInHeader, forKey: "layoutShowSongwriterInHeader") }
    }
    /// Songwriter popover view mode: false = latest take per song, true = every take.
    /// Persisted so the choice survives popover reopen and app restart.
    @Published public var songwriterShowAllTakes: Bool = false {
        didSet { UserDefaults.standard.set(songwriterShowAllTakes, forKey: "songwriterShowAllTakes") }
    }
    @Published public var showConsoleOnLaunch: Bool = false {
        didSet { UserDefaults.standard.set(showConsoleOnLaunch, forKey: "layoutShowConsoleOnLaunch") }
    }
    @Published public var consoleHeight: CGFloat = 180 {
        didSet { UserDefaults.standard.set(Double(consoleHeight), forKey: "layoutConsoleHeight") }
    }
    @Published public var defaultLaunchTab: MainTab = .create {
        didSet { UserDefaults.standard.set(defaultLaunchTab.rawValue, forKey: "defaultLaunchTab") }
    }

    // Generation Defaults Preferences
    @Published public var defaultModelId: String = "" {
        didSet { UserDefaults.standard.set(defaultModelId, forKey: "defaultModelId") }
    }
    @Published public var defaultDuration: Double = 180.0 {
        didSet { UserDefaults.standard.set(defaultDuration, forKey: "defaultDuration") }
    }
    @Published public var defaultOutputFormat: AudioFormat = .mp3 {
        didSet { UserDefaults.standard.set(defaultOutputFormat.rawValue, forKey: "defaultOutputFormat") }
    }
    @Published public var defaultBatchCount: Int = 1 {
        didSet { UserDefaults.standard.set(defaultBatchCount, forKey: "defaultBatchCount") }
    }
    @Published public var defaultInstrumental: Bool = false {
        didSet { UserDefaults.standard.set(defaultInstrumental, forKey: "defaultInstrumental") }
    }

    // Sheets
    @Published public var showSettingsSheet: Bool = false
    @Published public var showQueuePopover: Bool = false
    private let audioEngine = AudioEngine()
    /// Network audio output (casting). Lazily started on first discovery/select.
    public let netAudio: NetAudioController
    /// Optional features in their own processes: SongBench now, cover art next (docs/PLUGINS.md).
    let plugins: PluginHost
    private var playbackTimer: Timer?
    private var sleepAssertionId: IOPMAssertionID = 0
    private var lastWorkerError: String?
    @Published public private(set) var directGeneration: (title: String, model: String)?
    private var externalChangeTimer: Timer?
    private var observedDatabaseVersion: Int?
    private var workerProcess: Process?
    /// The worker's stdin, for replies to its post_process requests.
    var workerInput: FileHandle?
    /// The Eval button's SongBench job, from queued until its result is recorded.
    @Published var evaluationToken: UUID?
    /// Active SongTranscribe cover transcription job.
    @Published var transcribeToken: UUID?
    /// Active `studio.py plan` process for score-only composition.
    var planProcess: Process?
    /// The SongBench job for the song the worker is waiting on.
    var postProcessToken: UUID?
    /// The "SongBench is not installed" warning was shown during this worker run.
    var songBenchMissingWarned = false
    private var isSeeking = false
    private var netAudioCancellables = Set<AnyCancellable>()

    private var engineServicesStarted = false

    /// Starts what runs in the Python environment: the network audio sidecar, the schema
    /// migration and the queue resume. Called once setup reports the environment ready, so a
    /// one-time rebuild of the environment never races a process using it.
    public func startEngineServices() {
        guard !engineServicesStarted else { return }
        engineServicesStarted = true
        refreshMusicLoRAs()
        self.netAudio.autoStart()
        let python = pythonBin, script = studioScript, path = dbPath, env = engineEnvironment
        engineQueue.async { [weak self] in
            let result = EngineProcess.run(python: python, arguments: [script, "--db", path, "schema", "--migrate"],
                                           environment: env)
            DispatchQueue.main.async {
                guard let self else { return }
                if result.status != 0 {
                    let tail = result.output.split(separator: "\n").suffix(8).joined(separator: "\n")
                    self.appendLog(component: .db, level: .error, message: "Database migration failed", detail: tail)
                }
                self.loadTemplates()
                self.loadHistory()
                // A prior process cannot still own a live job during a new app launch. Return any
                // orphaned running row to the front of the queue before deciding whether to resume.
                DB.shared.requeueRunningJobs()
                self.refreshQueueDepth()
                self.updatePreClickEta()
                if self.queuePending > 0 {
                    self.appendLog(component: .queue, level: .info, message: "\(self.queuePending) job(s) pending in database", detail: "pending=\(self.queuePending) paused=\(self.isQueuePaused)")
                    if !self.isQueuePaused { self.startWorkerIfNeeded() }
                }
            }
        }
    }

    public init() {
        self.homeDirectory = SetupManager.defaultHomeDirectory
        self.dbPath = DB.defaultDatabasePath

        self.pythonBin = SetupManager.pythonBinURL.path

        let bundleResourceURL = Bundle.main.resourceURL ?? URL(fileURLWithPath: "Resources")
        self.studioScript = bundleResourceURL.appendingPathComponent("studio.py").path

        // Network audio sidecar (Resources/netaudio.py), sharing the engine venv.
        let netScript = bundleResourceURL.appendingPathComponent("netaudio.py").path
        self.netAudio = NetAudioController(
            pythonBin: SetupManager.pythonBinURL.path,
            scriptPath: netScript,
            environment: Self.makeEngineEnvironment(home: self.homeDirectory.path, db: self.dbPath))
        self.plugins = PluginHost(bundleRoot: bundleResourceURL.appendingPathComponent("plugins", isDirectory: true),
                                  uv: bundleResourceURL.appendingPathComponent("bin/uv").path)

        // Hook DB logging
        DB.logger = { [weak self] comp, lvl, msg, det in
            DispatchQueue.main.async {
                self?.appendLog(component: comp, level: lvl, message: msg, detail: det)
            }
        }

        // Initialize DB shared instance if needed
        if DB.shared == nil {
            DB.shared = DB(path: self.dbPath)
        }

        self.appendLog(component: .app, level: .info, message: "MusicStudio initialized", detail: "home=\(homeDirectory.path) db=\(dbPath)")

        // Route network audio sidecar logs into the console, and react to state changes
        // so the audio tap follows the casting session.
        self.netAudio.setLogHandler { [weak self] comp, lvl, msg, det in
            DispatchQueue.main.async {
                self?.appendLog(component: comp, level: lvl, message: msg, detail: det)
            }
        }
        self.observeNetAudioState()
        startExternalChangePolling()
        // startEngineServices(), once the Python environment is ready.

        self.plugins.onLog = { [weak self] isError, message in
            self?.appendLog(component: .plugin, level: isError ? .error : .info, message: message)
        }
        // A queue start held back by a running evaluation goes as soon as it finishes.
        self.plugins.onIdle = { [weak self] in self?.startWorkerIfNeeded() }
        // Plugin state (installs, enable switches) redraws views that read it through the model.
        self.plugins.objectWillChange
            .sink { [weak self] _ in self?.objectWillChange.send() }
            .store(in: &netAudioCancellables)

        self.loadTemplates()
        self.refreshLyrics()

        // Start the Python services once setup reports the environment ready: at launch when
        // nothing needs rebuilding, or as soon as a first-time setup or rebuild finishes.
        SetupManager.shared.$state
            .filter { $0 == .ready }
            .first()
            .sink { [weak self] _ in self?.startEngineServices() }
            .store(in: &netAudioCancellables)
        // Load Layout Preferences
        let savedLibHeight = UserDefaults.standard.double(forKey: "layoutTemplateLibraryHeight")
        if savedLibHeight >= 110 { self.templateLibraryHeight = CGFloat(savedLibHeight) }
        self.isTemplateLibraryCollapsed = UserDefaults.standard.bool(forKey: "layoutTemplateLibraryCollapsed")

        let savedPromptHeight = UserDefaults.standard.double(forKey: "layoutPromptEditorHeight")
        if savedPromptHeight >= 80 { self.promptEditorHeight = CGFloat(savedPromptHeight) }

        let savedLyricsHeight = UserDefaults.standard.double(forKey: "layoutLyricsEditorHeight")
        if savedLyricsHeight >= 60 { self.lyricsEditorHeight = CGFloat(savedLyricsHeight) }

        let savedAbcHeight = UserDefaults.standard.double(forKey: "layoutAbcEditorHeight")
        if savedAbcHeight >= 30 { self.abcEditorHeight = CGFloat(savedAbcHeight) }

        let savedConsoleHeight = UserDefaults.standard.double(forKey: "layoutConsoleHeight")
        if savedConsoleHeight >= 80 { self.consoleHeight = CGFloat(savedConsoleHeight) }

        if UserDefaults.standard.object(forKey: "layoutShowEtaHeader") != nil {
            self.showEtaHeader = UserDefaults.standard.bool(forKey: "layoutShowEtaHeader")
        }
        if UserDefaults.standard.object(forKey: "layoutShowSongwriterInHeader") != nil {
            self.showSongwriterInHeader = UserDefaults.standard.bool(forKey: "layoutShowSongwriterInHeader")
        }
        self.songwriterShowAllTakes = UserDefaults.standard.bool(forKey: "songwriterShowAllTakes")
        self.showConsoleOnLaunch = UserDefaults.standard.bool(forKey: "layoutShowConsoleOnLaunch")
        self.showConsole = self.showConsoleOnLaunch

        if let savedLaunchTab = UserDefaults.standard.string(forKey: "defaultLaunchTab"),
           let tab = MainTab(rawValue: savedLaunchTab) {
            self.defaultLaunchTab = tab
            self.selectedTab = tab
        }

        selectedModel = UserDefaults.standard.string(forKey: "lastSelectedModel") ?? ""
        defaultModelId = UserDefaults.standard.string(forKey: "defaultModelId") ?? ""
        refreshModels()
        let savedDuration = UserDefaults.standard.double(forKey: "defaultDuration")
        if savedDuration > 0 {
            self.defaultDuration = savedDuration
            self.duration = savedDuration
        }
        if let savedFmt = UserDefaults.standard.string(forKey: "defaultOutputFormat"),
           let fmt = AudioFormat(rawValue: savedFmt) {
            self.defaultOutputFormat = fmt
            self.outputFormat = fmt
        }
        let savedBatch = UserDefaults.standard.integer(forKey: "defaultBatchCount")
        if savedBatch > 0 {
            self.defaultBatchCount = savedBatch
            self.batchCount = savedBatch
        }
        if UserDefaults.standard.object(forKey: "defaultInstrumental") != nil {
            let savedInst = UserDefaults.standard.bool(forKey: "defaultInstrumental")
            self.defaultInstrumental = savedInst
            self.isInstrumental = savedInst
        }
        // Start from the selected engine's Default preset (docs/ENGINE_PLUGINS.md).
        if let spec = engineSpec { applySettings(spec.settings(forPreset: "default")) }
    }

    public func loadSongwriterSongs(allRevisions: Bool = false) {
        guard isSongwriterEnabled else {
            songwriterSongs = []
            songwriterError = nil
            isLoadingSongwriter = false
            return
        }
        guard !isLoadingSongwriter else { return }
        isLoadingSongwriter = true
        songwriterError = nil
        Task {
            do {
                songwriterSongs = try await SongwriterAPI.shared.songs(allRevisions: allRevisions)
                songwriterError = nil
                songwriterLastConnectedAt = Date()
            } catch let error as URLError {
                songwriterError = error.code == .cannotConnectToHost
                    ? "Cannot connect to Songwriter at \(SongwriterAPI.configuredBaseURL). Check that Songwriter is running or open Settings."
                    : error.localizedDescription
            } catch {
                songwriterError = error.localizedDescription
            }
            isLoadingSongwriter = false
        }
    }

    func deleteSongwriterSong(id: String) async throws {
        guard !isLoadingSongwriter else { return }
        isLoadingSongwriter = true
        do {
            try await SongwriterAPI.shared.deleteSong(id: id)
        } catch {
            isLoadingSongwriter = false
            throw error
        }
        songwriterSongs.removeAll { $0.id == id }
        if selectedSongwriterId == id { clearSongwriterSelection() }
        isLoadingSongwriter = false
        loadSongwriterSongs(allRevisions: true)
    }

    public func importSongwriterSong(_ summary: SongwriterSongSummary, revision: Int? = nil) {
        guard !isLoadingSongwriter else { return }
        if editingQueueJobId != nil { finishEditingQueueJob() }
        isLoadingSongwriter = true
        songwriterError = nil
        let targetRevision = revision ?? summary.revision
        Task {
            do {
                let song = try await SongwriterAPI.shared.song(id: summary.id, revision: targetRevision)
                caption = song.resolvedPrompt(for: engineSpec)
                lyrics = song.resolvedLyrics(for: engineSpec)
                isInstrumental = song.resolvedInstrumental
                timeWishSeconds = engineSpec?.timeWish(song.resolvedDurationSec) ?? 0
                if engineSupportsDuration, let suggestedDuration = song.resolvedDurationSec, suggestedDuration > 0 {
                    duration = suggestedDuration
                }
                if engineSpec?.control("abc") != nil {
                    isLoadingEngineScore = true
                    abcScoreText = song.resolvedAbcScore
                    isLoadingEngineScore = false
                }
                selectedSongwriterId = song.resolvedId
                selectedSongwriterRevision = song.revision
                selectedSongwriterTitle = song.resolvedTitle
                songTitle = song.resolvedTitle
                selectedSongwriterGenre = song.resolvedGenre
                selectedSongwriterSubgenre = song.resolvedSubgenre
                statusText = "Imported from Songwriter: \(song.resolvedTitle) (Take \(song.revision))"
                appendLog(component: .ui, level: .info, message: "Imported Songwriter song", detail: "id=\(song.resolvedId) revision=\(song.revision)")
            } catch {
                songwriterError = error.localizedDescription
            }
            isLoadingSongwriter = false
        }
    }

    public func clearSongwriterSelection() {
        selectedSongwriterId = nil
        selectedSongwriterRevision = nil
        selectedSongwriterTitle = nil
        selectedSongwriterGenre = nil
        selectedSongwriterSubgenre = nil
        statusText = "Songwriter association cleared"
    }

    /// Queue every take of a Songwriter song as one job each, under a shared batch.
    /// A Songwriter batch gets each instrumental take's own wish, not the editor's.
    /// Each take is fetched individually so its own caption/lyrics/ABC are used.
    /// Honors the current model, duration, steps, guidance and output format.
    /// `takes` is the full revision list for the song id (already grouped by the caller).
    public func queueAllTakes(songId: String, title: String, takes: [Int]) {
        guard !takes.isEmpty else { return }
        guard requireDownloadedModel(selectedModel) else { return }
        guard let adapters = adapterSnapshot() else { return }

        let runModel = selectedModel
        let family = selectedModelFamily
        let spec = engineSpec
        let runDuration = queuedDuration(for: family)
        let runSteps = steps
        let runGuidance = guidance
        let runFormat = outputFormat.rawValue
        let runCot = cotMode.rawValue
        let runOptions = extraOptions
        let usesAbc = usesAbcScore
        let batchId = UUID().uuidString
        let shouldStart = !isGenerating
        if isQueuePaused { setQueuePaused(false) }

        statusText = "Queuing \(takes.count) take\(takes.count == 1 ? "" : "s") of \(title)…"
        appendLog(component: .queue, level: .info, message: "Queue all takes requested",
                  detail: "id=\(songId) takes=\(takes.count)")

        Task {
            var queued = 0
            var position = DB.shared?.nextQueuedPosition() ?? 1
            for take in takes {
                do {
                    let song = try await SongwriterAPI.shared.song(id: songId, revision: take)
                    let takeCaption = song.resolvedPrompt(for: spec)
                    let takeLyrics = song.resolvedInstrumental
                        ? (spec?.instrumentalTag ?? "[instrumental]") : song.resolvedLyrics(for: spec)
                    let timeWish = Self.instrumentalTimeWish(spec: spec, lyrics: takeLyrics, seconds: song.resolvedDurationSec)
                    let options = Self.queuedOptions(runOptions, timeWish: timeWish)

                    var paramsObj: [String: Any] = [
                        "duration": timeWish ?? runDuration,
                        "steps": runSteps,
                        "guidance": runGuidance,
                        "format": runFormat,
                        "cot": runCot,
                        "options": options,
                        "songwriter_id": song.resolvedId,
                        "songwriter_revision": song.revision,
                        "songwriter_title": song.resolvedTitle,
                        "genre": song.resolvedGenre,
                        "subgenre": song.resolvedSubgenre
                    ]
                    paramsObj.merge(adapters) { _, snapshot in snapshot }

                    // Engines with an ABC control only: snapshot the take's own ABC score durably.
                    if usesAbc,
                       !song.resolvedAbcScore.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty {
                        let abcDir = homeDirectory.appendingPathComponent("queue-abc", isDirectory: true)
                        let queuedAbc = abcDir.appendingPathComponent("score_\(UUID().uuidString).abc")
                        try FileManager.default.createDirectory(at: abcDir, withIntermediateDirectories: true)
                        try song.resolvedAbcScore.write(to: queuedAbc, atomically: true, encoding: .utf8)
                        paramsObj["abc_file"] = queuedAbc.path
                    }

                    guard let paramsJson = try String(data: JSONSerialization.data(withJSONObject: paramsObj), encoding: .utf8) else {
                        throw NSError(domain: "MusicStudio", code: 1, userInfo: [NSLocalizedDescriptionKey: "Could not encode queued settings"])
                    }
                    let jobSeed = Int.random(in: 100_000...999_999_999)
                    let jobId = DB.shared?.enqueueJob(
                        batchId: batchId,
                        modelId: runModel,
                        caption: takeCaption,
                        lyrics: takeLyrics,
                        seed: jobSeed,
                        params: paramsJson,
                        position: position
                    ) ?? -1
                    position += 1
                    if jobId > 0 { queued += 1 }
                    appendLog(component: .queue, level: jobId > 0 ? .info : .error,
                              message: "Queued Take \(take) of \(title)",
                              detail: "seed=\(jobSeed) id=\(jobId)")
                } catch {
                    appendLog(component: .queue, level: .error,
                              message: "Failed to queue Take \(take)", detail: "error=\(error)")
                }
            }

            self.refreshQueueDepth()
            self.statusText = "Queued \(queued) of \(takes.count) take\(takes.count == 1 ? "" : "s") of \(title)"
            if shouldStart { self.startWorkerIfNeeded() }
        }
    }

    /// Queue an arbitrary set of songs/takes identified by (song id, revision). Unlike
    /// `queueAllTakes` (one song id, many revisions), this handles the real Songwriter
    /// shape where each take is its own song record: "queue all songs in the list" and
    /// "queue all same-titled takes" both pass their distinct ids here.
    public func queueSongs(_ items: [(id: String, revision: Int, title: String)], label: String) {
        guard !items.isEmpty else { return }
        guard requireDownloadedModel(selectedModel) else { return }
        guard let adapters = adapterSnapshot() else { return }
        // Mark them queued immediately so a second click cannot queue them twice.
        let keys = Set(items.map { "\($0.id):\($0.revision)" })
        songwriterQueuing.formUnion(keys)
        refreshSongwriterLocalState()

        let runModel = selectedModel
        let family = selectedModelFamily
        let spec = engineSpec
        let runDuration = queuedDuration(for: family)
        let runSteps = steps
        let runGuidance = guidance
        let runFormat = outputFormat.rawValue
        let runCot = cotMode.rawValue
        let runOptions = extraOptions
        let usesAbc = usesAbcScore
        let batchId = UUID().uuidString
        let shouldStart = !isGenerating
        if isQueuePaused { setQueuePaused(false) }

        statusText = "Queuing \(items.count) song\(items.count == 1 ? "" : "s") (\(label))…"
        appendLog(component: .queue, level: .info, message: "Queue songs requested",
                  detail: "count=\(items.count) label=\(label)")

        Task {
            var queued = 0
            var position = DB.shared?.nextQueuedPosition() ?? 1
            for item in items {
                do {
                    let song = try await SongwriterAPI.shared.song(id: item.id, revision: item.revision)
                    let takeCaption = song.resolvedPrompt(for: spec)
                    let takeLyrics = song.resolvedInstrumental
                        ? (spec?.instrumentalTag ?? "[instrumental]") : song.resolvedLyrics(for: spec)
                    let timeWish = Self.instrumentalTimeWish(spec: spec, lyrics: takeLyrics, seconds: song.resolvedDurationSec)
                    let options = Self.queuedOptions(runOptions, timeWish: timeWish)

                    var paramsObj: [String: Any] = [
                        "duration": timeWish ?? runDuration,
                        "steps": runSteps,
                        "guidance": runGuidance,
                        "format": runFormat,
                        "cot": runCot,
                        "options": options,
                        "songwriter_id": song.resolvedId,
                        "songwriter_revision": song.revision,
                        "songwriter_title": song.resolvedTitle,
                        "genre": song.resolvedGenre,
                        "subgenre": song.resolvedSubgenre
                    ]
                    paramsObj.merge(adapters) { _, snapshot in snapshot }

                    if usesAbc,
                       !song.resolvedAbcScore.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty {
                        let abcDir = homeDirectory.appendingPathComponent("queue-abc", isDirectory: true)
                        let queuedAbc = abcDir.appendingPathComponent("score_\(UUID().uuidString).abc")
                        try FileManager.default.createDirectory(at: abcDir, withIntermediateDirectories: true)
                        try song.resolvedAbcScore.write(to: queuedAbc, atomically: true, encoding: .utf8)
                        paramsObj["abc_file"] = queuedAbc.path
                    }

                    guard let paramsJson = try String(data: JSONSerialization.data(withJSONObject: paramsObj), encoding: .utf8) else {
                        throw NSError(domain: "MusicStudio", code: 1, userInfo: [NSLocalizedDescriptionKey: "Could not encode queued settings"])
                    }
                    let jobSeed = Int.random(in: 100_000...999_999_999)
                    let jobId = DB.shared?.enqueueJob(
                        batchId: batchId,
                        modelId: runModel,
                        caption: takeCaption,
                        lyrics: takeLyrics,
                        seed: jobSeed,
                        params: paramsJson,
                        position: position
                    ) ?? -1
                    position += 1
                    if jobId > 0 { queued += 1 }
                    appendLog(component: .queue, level: jobId > 0 ? .info : .error,
                              message: "Queued \(item.title) (rev \(item.revision))",
                              detail: "seed=\(jobSeed) id=\(jobId)")
                } catch {
                    appendLog(component: .queue, level: .error,
                              message: "Failed to queue \(item.title) (rev \(item.revision))", detail: "error=\(error)")
                }
            }

            self.songwriterQueuing.subtract(keys)
            self.refreshQueueDepth()
            self.statusText = "Queued \(queued) of \(items.count) song\(items.count == 1 ? "" : "s") (\(label))"
            if shouldStart { self.startWorkerIfNeeded() }
        }
    }

    // MARK: - Defaults & Layout Actions
    public func applyGenerationDefaultsToCurrentSession() {
        if availableModels.contains(defaultModelId) {
            selectModel(id: defaultModelId)
        }
        self.duration = defaultDuration
        self.timeWishSeconds = 0
        // Steps, guidance and planning come from the engine's Default preset.
        applyModelDefaults(for: selectedModelFamily)
        self.outputFormat = defaultOutputFormat
        self.batchCount = defaultBatchCount
        self.isInstrumental = defaultInstrumental
        self.updatePreClickEta()
        self.appendLog(component: .ui, level: .info, message: "Applied generation defaults to active session")
    }

    public func resetGenerationDefaultsToFactory() {
        self.defaultModelId = availableModels.first ?? ""
        self.defaultDuration = 180.0
        self.defaultOutputFormat = .mp3
        self.defaultBatchCount = 1
        self.defaultInstrumental = false
        UserDefaults.standard.removeObject(forKey: "defaultModelId")
        UserDefaults.standard.removeObject(forKey: "defaultDuration")
        UserDefaults.standard.removeObject(forKey: "defaultOutputFormat")
        UserDefaults.standard.removeObject(forKey: "defaultBatchCount")
        UserDefaults.standard.removeObject(forKey: "defaultInstrumental")
        self.appendLog(component: .ui, level: .info, message: "Reset generation defaults to factory")
    }

    public func resetLayoutDefaultsToFactory() {
        self.templateLibraryHeight = 220
        self.isTemplateLibraryCollapsed = false
        self.promptEditorHeight = 180
        self.lyricsEditorHeight = 140
        self.abcEditorHeight = 60
        self.consoleHeight = 180
        self.showEtaHeader = true
        self.showSongwriterInHeader = true
        self.showConsoleOnLaunch = false
        self.defaultLaunchTab = .create
        UserDefaults.standard.removeObject(forKey: "layoutTemplateLibraryHeight")
        UserDefaults.standard.removeObject(forKey: "layoutTemplateLibraryCollapsed")
        UserDefaults.standard.removeObject(forKey: "layoutPromptEditorHeight")
        UserDefaults.standard.removeObject(forKey: "layoutLyricsEditorHeight")
        UserDefaults.standard.removeObject(forKey: "layoutAbcEditorHeight")
        UserDefaults.standard.removeObject(forKey: "layoutConsoleHeight")
        UserDefaults.standard.removeObject(forKey: "layoutShowEtaHeader")
        UserDefaults.standard.removeObject(forKey: "layoutShowSongwriterInHeader")
        UserDefaults.standard.removeObject(forKey: "layoutShowConsoleOnLaunch")
        UserDefaults.standard.removeObject(forKey: "defaultLaunchTab")
        self.appendLog(component: .ui, level: .info, message: "Reset layout preferences to factory")
    }

    public func resetAllSettingsToFactory() {
        resetGenerationDefaultsToFactory()
        resetLayoutDefaultsToFactory()
        UserDefaults.standard.removeObject(forKey: "outputDirectory")
        UserDefaults.standard.removeObject(forKey: "modelsDirectory")
        refreshModels()
        UserDefaults.standard.removeObject(forKey: "hfToken")
        UserDefaults.standard.removeObject(forKey: "songwriterAPIBaseURL")
        UserDefaults.standard.removeObject(forKey: "songwriterAPIToken")
        UserDefaults.standard.removeObject(forKey: "songwriterAPIEnabled")
        self.isSongwriterEnabled = true
        self.appendLog(component: .ui, level: .warn, message: "Reset all application settings to factory")
    }

    deinit {
        if sleepAssertionId != 0 {
            IOPMAssertionRelease(sleepAssertionId)
        }
        playbackTimer?.invalidate()
    }

    // MARK: - Model Configuration
    public func selectModel(id: String) {
        guard requireDownloadedModel(id) else { return }
        self.selectedModel = id
        UserDefaults.standard.set(id, forKey: "lastSelectedModel")
        if let family = ModelFamily.of(modelId: id) {
            self.selectedModelFamily = family
        }
        applyModelDefaults(for: selectedModelFamily)
        self.rerenderCaptionForModelChange()
        self.updatePreClickEta()
        self.appendLog(component: .model, level: .info, message: "Selected active model: \(modelNames[id] ?? id)")
    }

    /// When the model family changes, re-adapt the currently selected template's prompt
    /// and model-specific metadata for the newly selected engine.
    public func rerenderCaptionForModelChange() {
        if let pt = selectedTemplate {
            applyAdaptedTemplate(pt, updateTitle: false)
        } else if engineSpec?.usesTagline == true {
            self.caption = TemplateAdapter.collapseToTagline(caption)
        }
        if templateModelFilter == "compatible" {
            filterTemplates()
        }
    }

    /// The selected model's engine manifest (Resources/engines/<id>/plugin.json).
    var engineSpec: EngineSpec? { EngineCatalog.spec(for: selectedModelFamily) }

    /// Values for the engine's own controls that have no dedicated field (an ACE-Step
    /// scheduler, say). Filled from presets and sent with each job as `options`.
    @Published var extraOptions: [String: EngineValue] = [:]

    /// False for engines that end the song themselves rather than taking a hard limit.
    var engineSupportsDuration: Bool { engineSpec?.engine.supports.duration ?? true }

    /// The planning mode that renders a supplied score: Melody where the engine offers it, else Full.
    var scoreFollowingMode: CoTMode {
        engineSpec?.control("cot")?.values?.contains(CoTMode.melody.rawValue) == true ? .melody : .full
    }

    /// `mode` if the current engine offers it, else the mode that follows a score.
    func supportedPlanMode(_ mode: CoTMode) -> CoTMode {
        engineSpec?.control("cot")?.values?.contains(mode.rawValue) == true ? mode : scoreFollowingMode
    }

    /// Starts a family from its engine's Default preset, with Duration kept in the engine's range.
    public func applyModelDefaults(for family: ModelFamily) {
        if let spec = EngineCatalog.spec(for: family) {
            applySettings(spec.settings(forPreset: "default"))
            self.duration = min(max(self.duration, spec.engine.min_duration_sec ?? 10), spec.engine.max_duration_sec)
        }
        updatePreClickEta()
    }

    /// Draft, Default or Quality, as the engine's manifest defines it.
    public func applyPreset(_ name: String) {
        guard let spec = engineSpec else { return }
        applySettings(spec.settings(forPreset: name))
        updatePreClickEta()
    }

    /// The preset the current settings match, if any.
    var activePreset: String? {
        guard let spec = engineSpec else { return nil }
        return spec.presetNames.first { name in
            spec.settings(forPreset: name).allSatisfy { key, value in settingMatches(key, value) }
        }
    }

    private func applySettings(_ settings: [String: EngineValue]) {
        if let value = settings["steps"]?.number { steps = Int(value) }
        if let value = settings["guidance"]?.number { guidance = value }
        if let value = settings["cot"]?.text, let mode = CoTMode(rawValue: value) {
            let hasActiveUserScore = abcScoreIsUserEdited && !abcScoreText.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
            if mode == .off && hasActiveUserScore && engineSpec?.control("abc") != nil {
                if cotMode == .off { cotMode = scoreFollowingMode }
                appendLog(component: .abc, level: .info,
                          message: "Kept Planning (\(cotMode.displayName)) so your active ABC score is not discarded",
                          detail: "cot=\(cotMode.rawValue)")
            } else {
                cotMode = mode
            }
        }
        extraOptions = settings.filter { !EngineSpec.dedicatedControls.contains($0.key) }
    }

    private func settingMatches(_ key: String, _ value: EngineValue) -> Bool {
        switch key {
        case "steps": return value.number.map { Int($0) == steps } ?? false
        case "guidance": return value.number.map { abs($0 - guidance) < 0.001 } ?? false
        case "cot": return value.text == cotMode.rawValue
        case "precision", "abc": return true  // fixed by the variant, or free text
        default: return extraOptions[key] == value
        }
    }

    /// The base length a job records without a time wish. Engines that pick their own
    /// length record their cap, because Songwriter requires a requested duration.
    func queuedDuration(for family: ModelFamily) -> Double {
        guard let spec = EngineCatalog.spec(for: family), !spec.engine.supports.duration else { return duration }
        return spec.engine.max_duration_sec
    }

    static func instrumentalTimeWish(spec: EngineSpec?, lyrics: String, seconds: Double?) -> Double? {
        guard let spec, spec.isInstrumentalLyrics(lyrics) else { return nil }
        return spec.timeWish(seconds)
    }

    static func queuedOptions(_ options: [String: EngineValue], timeWish: Double?) -> [String: Any] {
        var result = options.mapValues(\.jsonValue)
        result["time_wish_sec"] = timeWish
        return result
    }

    /// The step count if the engine's Steps control allows it, else the engine's default.
    static func validSteps(_ steps: Int, for family: ModelFamily) -> Int {
        guard let control = EngineCatalog.spec(for: family)?.control("steps"),
              let lo = control.min, let hi = control.max else { return steps }
        let increment = max(Int(control.step ?? 1), 1)
        let fits = steps >= Int(lo) && steps <= Int(hi) && (steps - Int(lo)) % increment == 0
        return fits ? steps : Int(control.default?.number ?? lo)
    }

    /// True when the model's engine ends songs itself, so a job's Duration is not its length.
    static func setsOwnLength(_ modelId: String) -> Bool {
        guard let spec = ModelFamily.of(modelId: modelId)?.spec else { return false }
        return !spec.engine.supports.duration
    }

    public func refreshModels() {
        let bundled = ModelCatalog.bundledModels
        availableModels = bundled.filter(\.isAvailableLocally).map(\.id)
        modelNames = Dictionary(uniqueKeysWithValues: bundled.map { ($0.id, $0.name) })
        let fallback = availableModels.first ?? ""
        if !availableModels.contains(defaultModelId) { defaultModelId = fallback }
        if !availableModels.contains(selectedModel) {
            if defaultModelId.isEmpty {
                selectedModel = ""
                selectedModelFamily = .primary
            } else {
                selectModel(id: defaultModelId)
            }
        } else if let family = ModelFamily.of(modelId: selectedModel) {
            selectedModelFamily = family
        }
        updatePreClickEta()
    }

    func requireDownloadedModel(_ id: String) -> Bool {
        guard ModelCatalog.model(withId: id)?.isAvailableLocally == true else {
            statusText = "Download the model in Settings → Models & Weights first."
            return false
        }
        return true
    }

    /// Estimate from the engine manifest's measured rate, used before this Mac has history.
    private func formulaSongSeconds() -> Double {
        engineSpec?.estimatedSeconds(audioDuration: duration) ?? duration
    }

    /// Estimate wall-clock seconds for one song at the current model + params.
    /// Prefers calibrated history (median sec-of-compute per sec-of-audio, scaled by duration);
    /// blends in the formula's fixed load/step overhead; falls back to pure formula.
    public func estimateSongSeconds() -> Double {
        let formula = formulaSongSeconds()
        if !engineSupportsDuration {
            // YuE2 picks its own length, so use how long recent YuE2 songs took.
            return DB.shared.medianElapsedSeconds(modelId: selectedModel) ?? formula
        }
        if let ratio = DB.shared.calibratedSecondsPerAudioSecond(modelId: selectedModel), ratio > 0 {
            // Calibrated model runs mostly scale with audio duration; use recorded ratio.
            let calibrated = ratio * duration
            // Guard against a single anomalous sample by clamping to a sane band around the formula.
            let lo = formula * 0.35
            let hi = formula * 4.0
            return min(max(calibrated, lo), hi)
        }
        return formula
    }

    public func updatePreClickEta() {
        let per = estimateSongSeconds()
        self.estimatedSongSeconds = per
        self.preClickEtaString = Self.humanDuration(per)
        recomputeQueueEta()
    }

    /// Compute next-song and full-queue ETA from each queued item's actual model/duration.
    public func recomputeQueueEta() {
        let activeJobs = queueJobs.filter { $0.status != "error" }
        guard !activeJobs.isEmpty else {
            self.nextFinishEtaString = ""
            self.queueFinishEtaString = ""
            self.queueRemainingSeconds = 0
            return
        }

        var estimates = activeJobs.map { job in
            estimateSongSeconds(modelId: job.modelId, audioDuration: job.duration)
        }
        if let runningIndex = activeJobs.firstIndex(where: { $0.status == "running" }) {
            estimates[runningIndex] = isEtaOverrun ? 0 : liveRemainingSeconds
        }

        let nextRemaining = estimates[0]
        let allRemaining = estimates.reduce(0, +)
        self.queueRemainingSeconds = allRemaining
        if isQueuePaused && !isGenerating {
            self.nextFinishEtaString = "Paused • ~\(Self.humanDuration(nextRemaining)) remaining"
            self.queueFinishEtaString = "Paused • ~\(Self.humanDuration(allRemaining)) remaining"
            return
        }

        let now = Date()
        let df = DateFormatter()
        df.dateFormat = "h:mm a"
        self.nextFinishEtaString = "\(df.string(from: now.addingTimeInterval(nextRemaining))) (\(Self.humanDuration(nextRemaining)))"
        self.queueFinishEtaString = "\(df.string(from: now.addingTimeInterval(allRemaining))) (\(Self.humanDuration(allRemaining)))"
    }

    static func humanDuration(_ total: Double) -> String {
        let t = max(0, Int(total.rounded()))
        let mins = t / 60
        let secs = t % 60
        if mins >= 60 {
            let h = mins / 60
            let m = mins % 60
            return "\(h)h \(m)m"
        }
        return mins > 0 ? "\(mins)m \(secs)s" : "\(secs)s"
    }

    /// Per-song wall-clock estimate for an arbitrary model + audio duration, using the
    /// same DB-history calibration as the live song. Used for queued-row and total ETAs
    /// so each row reflects its own model/duration rather than the create-tab defaults.
    public func estimateSongSeconds(modelId: String, audioDuration: Double) -> Double {
        let ownLength = Self.setsOwnLength(modelId)
        if ownLength, let median = DB.shared?.medianElapsedSeconds(modelId: modelId) {
            return median   // the engine picks its own length: use how long recent songs took
        }
        if !ownLength, let ratio = DB.shared?.calibratedSecondsPerAudioSecond(modelId: modelId), ratio > 0 {
            return ratio * audioDuration
        }
        // No history for this model yet: the manifest's measured rate.
        return ModelFamily.of(modelId: modelId)?.spec?.estimatedSeconds(audioDuration: audioDuration) ?? audioDuration
    }

    /// One monotonic clock owns both remaining time and percentage. The runtime estimate is
    /// captured once when the job starts and never rewritten by stage/frame events.
    func startEtaTicker() {
        etaTicker?.invalidate()
        etaTicker = Timer.scheduledTimer(withTimeInterval: 1.0, repeats: true) { [weak self] _ in
            guard let self = self else { return }
            Task { @MainActor in
                guard self.isGenerating, let start = self.generationStartTime else { return }
                let estimate = max(self.estimatedSongSeconds, 1)
                let elapsed = max(Date().timeIntervalSince(start), 0)
                self.isEtaOverrun = elapsed >= estimate
                self.liveRemainingSeconds = max(estimate - elapsed, 0)
                self.liveProgressFraction = min(elapsed / estimate, 0.99)
                self.recomputeQueueEta()
            }
        }
    }

    func stopEtaTicker() {
        etaTicker?.invalidate()
        etaTicker = nil
    }

    // MARK: - Template & Style Library
    public func loadTemplates() {
        templateLoadNote = "Loading templates..."
        DispatchQueue.global(qos: .userInitiated).async { [weak self] in
            let items = DB.shared.fetchTemplates()
            let kws = DB.shared.fetchKeywords()
            let index = PresetSearchIndex(presets: items)

            DispatchQueue.main.async {
                guard let self = self else { return }
                self.templates = items
                self.presetIndex = index
                self.allKeywords = kws
                if let selId = self.selectedTemplate?.id {
                    self.selectedTemplate = items.first { $0.id == selId }
                }
                self.templateLoadNote = ""
                self.recomputeTemplateFacets()
                self.filterTemplates()
            }
        }
    }

    public func hasAvailableModel(for family: ModelFamily) -> Bool {
        resolvedAvailableModelId(for: family, preferredModelId: nil) != nil
    }

    public func resolvedAvailableModelId(for family: ModelFamily, preferredModelId: String? = nil) -> String? {
        if let preferred = preferredModelId,
           !preferred.isEmpty,
           availableModels.contains(preferred),
           ModelFamily.of(modelId: preferred) == family {
            return preferred
        }
        let candidates = ModelCatalog.models(for: family).filter { availableModels.contains($0.id) }
        return (candidates.first(where: \.recommended) ?? candidates.first)?.id
    }

    public func switchToModelFamily(_ family: ModelFamily, preferredModelId: String? = nil) {
        guard let targetId = resolvedAvailableModelId(for: family, preferredModelId: preferredModelId) else { return }
        selectModel(id: targetId)
    }

    private static func normalizedGenreBucket(_ raw: String) -> String? {
        var text = raw.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !text.isEmpty else { return nil }
        if let slash = text.range(of: " / ") {
            text = String(text[..<slash.lowerBound]).trimmingCharacters(in: .whitespaces)
        }
        if let withRange = text.range(of: " with ", options: .caseInsensitive) {
            text = String(text[..<withRange.lowerBound]).trimmingCharacters(in: .whitespaces)
        }
        guard !text.isEmpty, text.count <= 24 else { return nil }
        let upper = Set(["edm", "r&b", "uk"])
        if text == text.lowercased() {
            text = text.split(separator: " ").map { word -> String in
                let w = String(word)
                return upper.contains(w) ? w.uppercased() : w.capitalized
            }.joined(separator: " ")
        }
        return text
    }

    private func recomputeTemplateFacets() {
        // 1. Dynamic model facets derived strictly from templates' `model_family` metadata.
        var modelCounts: [String: (label: String, count: Int)] = [:]
        var favCount = 0
        var keySet = Set<String>()
        var scaleSet = Set<String>()
        var vocalSet = Set<String>()
        var meterSet = Set<String>()
        var registerSet = Set<String>()
        var langSet = Set<String>()

        for t in templates {
            let modelKey = t.normalizedModelFamily ?? "universal"
            let modelLabel = t.shortModelBadge
            let existingModel = modelCounts[modelKey]
            modelCounts[modelKey] = (label: existingModel?.label ?? modelLabel, count: (existingModel?.count ?? 0) + 1)

            if t.is_favorite { favCount += 1 }
            if let k = t.key?.trimmingCharacters(in: .whitespacesAndNewlines), !k.isEmpty { keySet.insert(k) }
            if let s = t.scale?.trimmingCharacters(in: .whitespacesAndNewlines).lowercased(), !s.isEmpty { scaleSet.insert(s) }
            let v = t.isInstrumentalTemplate ? "instrumental" : t.vocal.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
            if !v.isEmpty && v != "unknown" { vocalSet.insert(v) }
            let ts = t.time_signature.trimmingCharacters(in: .whitespacesAndNewlines)
            if !ts.isEmpty { meterSet.insert(ts) }
            if let reg = t.vocal_register?.trimmingCharacters(in: .whitespacesAndNewlines).lowercased(), !reg.isEmpty && reg != "none" {
                registerSet.insert(reg)
            }
            let lang = t.language.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
            if !lang.isEmpty && lang != "unknown" { langSet.insert(lang) }
        }

        availableModelFacets = modelCounts
            .filter { $0.value.count > 0 }
            .map { TemplateMetadataFacet(id: $0.key, label: $0.value.label, count: $0.value.count) }
            .sorted { a, b in
                if a.count != b.count { return a.count > b.count }
                return a.label.localizedStandardCompare(b.label) == .orderedAscending
            }
        favoriteTemplateCount = favCount
        availableKeys = keySet.sorted()
        availableScales = scaleSet.sorted()
        availableVocals = vocalSet.sorted()
        availableTimeSignatures = meterSet.sorted()
        availableVocalRegisters = registerSet.sorted()
        availableLanguages = langSet.sorted()

        // Auto-clear active model/favorite filters if their metadata bucket no longer exists (e.g. after delete).
        isUpdatingTemplateFilters = true
        if templateModelFilter != "all" && !availableModelFacets.contains(where: { $0.id == templateModelFilter }) {
            templateModelFilter = "all"
        }
        if favoritesOnlyFilter && favCount == 0 {
            favoritesOnlyFilter = false
        }
        isUpdatingTemplateFilters = false

        // 2. Dynamic genre facets derived strictly from `genre` metadata of templates matching
        // the active model & favorites filters, so genre pills and counts are always live & exact.
        var genreCounts: [String: (label: String, count: Int)] = [:]
        for t in templates {
            if favoritesOnlyFilter && !t.is_favorite { continue }
            if templateModelFilter != "all" {
                let modelKey = t.normalizedModelFamily ?? "universal"
                if modelKey != templateModelFilter { continue }
            }
            if let bucket = Self.normalizedGenreBucket(t.genre) {
                let key = bucket.lowercased()
                let existing = genreCounts[key]
                genreCounts[key] = (label: existing?.label ?? bucket, count: (existing?.count ?? 0) + 1)
            }
        }

        availableGenres = genreCounts
            .filter { $0.value.count > 0 }
            .map { TemplateMetadataFacet(id: $0.value.label, label: $0.value.label, count: $0.value.count) }
            .sorted { $0.count != $1.count ? $0.count > $1.count : $0.label < $1.label }

        // Auto-clear selected genre if no templates remain for it.
        if selectedGenreFilter != "All" && !availableGenres.contains(where: { $0.label.caseInsensitiveCompare(selectedGenreFilter) == .orderedSame }) {
            isUpdatingTemplateFilters = true
            selectedGenreFilter = "All"
            isUpdatingTemplateFilters = false
        }
    }

    public func selectTemplate(_ pt: PromptTemplate) {
        self.selectedTemplate = pt

        // Model-specific template: switch directly to its model family when installed locally.
        // Note: selecting a template NEVER overwrites the user's song title — a template
        // defines the vibe, style, prompt, lyric segments, model, and parameters.
        if let targetFamily = pt.modelFamily, targetFamily != selectedModelFamily,
           let targetModelId = resolvedAvailableModelId(for: targetFamily, preferredModelId: pt.model_id) {
            selectModel(id: targetModelId)
            self.statusText = "Switched to \(selectedModelFamily.displayName) · \(pt.title)"
            return
        }

        // Reset engine controls to clean defaults before applying the template's metadata so
        // values from a previous template do not bleed into this one.
        applyModelDefaults(for: selectedModelFamily)
        applyAdaptedTemplate(pt, updateTitle: false)
        self.statusText = "Applied template: \(pt.title) (\(selectedModelFamily.displayName))"
    }

    /// True when the lyrics editor contains actual user-written lines (not empty, not the
    /// initial sample, and not an unfilled `[Section]` skeleton).
    public var hasCustomLyrics: Bool {
        let trimmed = lyrics.trimmingCharacters(in: .whitespacesAndNewlines)
        if trimmed.isEmpty { return false }
        if trimmed == Self.defaultSampleLyrics.trimmingCharacters(in: .whitespacesAndNewlines) { return false }
        if !lastAppliedTemplateLyrics.isEmpty && trimmed == lastAppliedTemplateLyrics.trimmingCharacters(in: .whitespacesAndNewlines) {
            return false
        }
        // If every non-empty line is just a `[Section]` tag, treat it as an unfilled blueprint.
        let nonEmpty = trimmed.components(separatedBy: .newlines).map { $0.trimmingCharacters(in: .whitespaces) }.filter { !$0.isEmpty }
        let onlyTags = !nonEmpty.isEmpty && nonEmpty.allSatisfy { $0.hasPrefix("[") && $0.hasSuffix("]") }
        return !onlyTags
    }

    /// Applies the selected template's lyric segments into the Lyrics editor on demand.
    public func applySelectedTemplateLyricStructure() {
        guard let adapted = lastAppliedAdaptation, !adapted.lyricStructure.isEmpty else { return }
        if isInstrumental { isInstrumental = false }
        self.lyrics = adapted.lyricStructure
        self.lastAppliedTemplateLyrics = adapted.lyricStructure
        self.hasPendingTemplateLyricStructure = false
        self.statusText = "Loaded lyric segments from template"
    }

    /// Suggests a genre/vibe name (never a song title) when saving a new template from the editor.
    public func suggestedNewTemplateName() -> String {
        if let sel = selectedTemplate, !sel.title.isEmpty {
            return sel.title
        }
        if let swGenre = selectedSongwriterGenre, !swGenre.isEmpty {
            if let swSub = selectedSongwriterSubgenre, !swSub.isEmpty, swSub.caseInsensitiveCompare(swGenre) != .orderedSame {
                return "\(swGenre) \(swSub)"
            }
            return swGenre
        }
        return ""
    }

    /// Generates and applies model-specific prompt text, lyric segments, and controls for `pt`.
    public func applyAdaptedTemplate(_ pt: PromptTemplate, updateTitle: Bool = false) {
        let adapted = TemplateAdapter.adapt(pt, for: selectedModelFamily, spec: engineSpec)
        self.caption = adapted.caption
        self.isInstrumental = adapted.isInstrumental

        if !adapted.lyricStructure.isEmpty && !adapted.isInstrumental {
            if !hasCustomLyrics {
                self.lyrics = adapted.lyricStructure
                self.lastAppliedTemplateLyrics = adapted.lyricStructure
                self.hasPendingTemplateLyricStructure = false
            } else {
                self.hasPendingTemplateLyricStructure = true
            }
        } else {
            self.hasPendingTemplateLyricStructure = false
        }

        if let dur = adapted.duration {
            self.duration = dur
        }
        if let tw = adapted.timeWishSeconds {
            self.timeWishSeconds = tw
        } else if !engineSupportsDuration && !adapted.isInstrumental {
            self.timeWishSeconds = 0
        }
        if let st = adapted.steps {
            self.steps = st
        }
        if let g = adapted.guidance {
            self.guidance = g
        }
        if let cot = adapted.cotMode {
            let hasActiveUserScore = abcScoreIsUserEdited && !abcScoreText.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
            if !(cot == .off && hasActiveUserScore && engineSpec?.control("abc") != nil) {
                self.cotMode = cot
            }
        }
        // Merge generated/restored engine controls (e.g. ACE Music bpm, keyscale, timesignature, sampler)
        if !adapted.extraOptions.isEmpty {
            var merged = self.extraOptions
            for (k, v) in adapted.extraOptions {
                merged[k] = v
            }
            self.extraOptions = merged
        }
        self.lastAppliedAdaptation = adapted
        self.updatePreClickEta()
    }

    /// Serializes the active model's current parameters for saving alongside a model-specific template.
    public func currentModelParamsJSON() -> String? {
        var obj: [String: Any] = [:]
        if engineSpec?.control("steps") != nil { obj["steps"] = steps }
        if engineSpec?.control("guidance") != nil { obj["guidance"] = guidance }
        if engineSpec?.control("cot") != nil { obj["cot"] = cotMode.rawValue }
        for (k, v) in extraOptions {
            if case .text(let s) = v, s == "auto" { continue }
            obj[k] = v.jsonValue
        }
        guard !obj.isEmpty,
              let data = try? JSONSerialization.data(withJSONObject: obj, options: [.sortedKeys]),
              let str = String(data: data, encoding: .utf8) else { return nil }
        return str
    }

    public func createTemplate(
        title: String,
        genre: String,
        subgenre: String = "",
        bpm: Int? = nil,
        key: String? = nil,
        scale: String? = nil,
        vocal: String = "unknown",
        time_signature: String = "4/4",
        vocal_register: String? = nil,
        language: String = "english",
        pro_tip: String = "",
        caption: String = "",
        moods: [String] = [],
        instruments: [String] = [],
        tags: [String] = [],
        model_family: String? = nil,
        duration: Double? = nil,
        model_params: String? = nil,
        instrumental: Bool = false,
        lyric_structure: String = ""
    ) -> PromptTemplate? {
        let now = Date().timeIntervalSince1970
        let newId = DB.shared.saveTemplate(
            title: title,
            genre: genre,
            subgenre: subgenre,
            bpm: bpm,
            key: key,
            scale: scale,
            vocal: vocal,
            time_signature: time_signature,
            vocal_register: vocal_register,
            language: language,
            pro_tip: pro_tip,
            caption: caption,
            moods: moods,
            instruments: instruments,
            tags: tags,
            model_family: model_family,
            model_id: model_family == selectedModelFamily.rawValue ? selectedModel : nil,
            duration: duration,
            model_params: model_params,
            instrumental: instrumental,
            lyric_structure: lyric_structure
        )
        guard newId > 0 else {
            statusText = "Failed to create template '\(title)'"
            return nil
        }

        let newTemplate = PromptTemplate(
            id: String(newId),
            title: title,
            genre: genre,
            subgenre: subgenre,
            source: "User",
            format: model_family == nil ? "universal" : "adapted",
            bpm: bpm,
            key: key,
            scale: scale,
            vocal: instrumental ? "instrumental" : vocal,
            time_signature: time_signature,
            vocal_register: vocal_register,
            language: instrumental ? "instrumental" : language,
            moods: moods,
            instruments: instruments,
            tags: tags,
            caption: caption,
            caption_flat: caption,
            pro_tip: pro_tip,
            is_user: true,
            is_favorite: false,
            created_at: now,
            updated_at: now,
            model_family: model_family,
            model_id: model_family == selectedModelFamily.rawValue ? selectedModel : nil,
            duration: duration,
            model_params: model_params,
            instrumental: instrumental,
            lyric_structure: lyric_structure
        )
        self.templates.insert(newTemplate, at: 0)
        self.presetIndex = PresetSearchIndex(presets: self.templates)
        self.selectedTemplate = newTemplate
        self.recomputeTemplateFacets()
        self.filterTemplates()
        self.statusText = "Saved template '\(title)'"
        appendLog(component: .template, level: .info, message: "Created template '\(title)' #\(newId)", detail: "genre=\(genre) model=\(model_family ?? "universal")")
        loadTemplates()
        return newTemplate
    }

    public func updateTemplate(
        id: String,
        title: String,
        genre: String,
        subgenre: String = "",
        bpm: Int? = nil,
        key: String? = nil,
        scale: String? = nil,
        vocal: String = "unknown",
        time_signature: String = "4/4",
        vocal_register: String? = nil,
        language: String = "english",
        pro_tip: String = "",
        caption: String = "",
        moods: [String] = [],
        instruments: [String] = [],
        tags: [String] = [],
        model_family: String? = nil,
        duration: Double? = nil,
        model_params: String? = nil,
        instrumental: Bool = false,
        lyric_structure: String = ""
    ) {
        guard let intId = Int(id) else { return }
        let ok = DB.shared.updateTemplate(
            id: intId,
            title: title,
            genre: genre,
            subgenre: subgenre,
            bpm: bpm,
            key: key,
            scale: scale,
            vocal: vocal,
            time_signature: time_signature,
            vocal_register: vocal_register,
            language: language,
            pro_tip: pro_tip,
            caption: caption,
            moods: moods,
            instruments: instruments,
            tags: tags,
            model_family: model_family,
            duration: duration,
            model_params: model_params,
            instrumental: instrumental,
            lyric_structure: lyric_structure
        )
        if ok {
            statusText = "Updated template '\(title)'"
            appendLog(component: .template, level: .info, message: "Updated template '\(title)' #\(id)")
            loadTemplates()
        }
    }

    public func duplicateTemplate(_ pt: PromptTemplate) {
        _ = createTemplate(
            title: "\(pt.title) Copy",
            genre: pt.genre,
            subgenre: pt.subgenre,
            bpm: pt.bpm,
            key: pt.key,
            scale: pt.scale,
            vocal: pt.vocal,
            time_signature: pt.time_signature,
            vocal_register: pt.vocal_register,
            language: pt.language,
            pro_tip: pt.pro_tip,
            caption: pt.caption,
            moods: pt.moods,
            instruments: pt.instruments,
            tags: pt.tags,
            model_family: pt.normalizedModelFamily,
            duration: pt.duration,
            model_params: pt.model_params,
            instrumental: pt.isInstrumentalTemplate,
            lyric_structure: pt.lyric_structure
        )
    }

    public func toggleFavoriteTemplate(_ pt: PromptTemplate) {
        guard let intId = Int(pt.id) else { return }
        let next = !pt.is_favorite
        DB.shared.setTemplateFavorite(id: intId, isFavorite: next)
        if let idx = templates.firstIndex(where: { $0.id == pt.id }) {
            templates[idx].is_favorite = next
        }
        if selectedTemplate?.id == pt.id {
            selectedTemplate?.is_favorite = next
        }
        recomputeTemplateFacets()
        filterTemplates()
    }

    public func deleteTemplate(id: String) {
        guard let intId = Int(id) else { return }
        let title = templates.first(where: { $0.id == id })?.title ?? id
        let deleted = DB.shared.deleteTemplate(id: intId)
        guard deleted else {
            appendLog(component: .template, level: .error, message: "Failed to delete template '\(title)' #\(id)")
            self.statusText = "Could not delete template '\(title)'"
            return
        }
        appendLog(component: .template, level: .info, message: "Deleted template '\(title)' #\(id)", detail: "id=\(id)")
        // Update in-memory list, search index, dynamic pill counts, and filtered results synchronously
        // so every pill count and row reflects the deletion immediately with zero lag.
        self.templates.removeAll { $0.id == id }
        self.presetIndex = PresetSearchIndex(presets: self.templates)
        if selectedTemplate?.id == id {
            selectedTemplate = nil
            lastAppliedAdaptation = nil
        }
        self.recomputeTemplateFacets()
        self.filterTemplates()
        self.statusText = "Deleted template '\(title)'"
        loadTemplates()
    }

    public func buildYuE2Tagline(from pt: PromptTemplate) -> String {
        TemplateAdapter.buildTagline(from: pt)
    }

    public func renderStyleTagline(from raw: String) -> String {
        TemplateAdapter.collapseToTagline(raw)
    }

    public func scheduleTemplateSearch() {
        searchWorkItem?.cancel()
        let work = DispatchWorkItem { [weak self] in self?.filterTemplates() }
        searchWorkItem = work
        DispatchQueue.main.asyncAfter(deadline: .now() + 0.08, execute: work)
    }

    public func resetTemplateFilters() {
        isUpdatingTemplateFilters = true
        searchQuery = ""
        templateModelFilter = "all"
        favoritesOnlyFilter = false
        selectedGenreFilter = "All"
        activeKeywords.removeAll()
        selectedKey = "All"
        selectedScale = "All"
        selectedVocal = "All"
        selectedTimeSignature = "All"
        selectedVocalRegister = "All"
        selectedLanguage = "All"
        isUpdatingTemplateFilters = false
        recomputeTemplateFacets()
        filterTemplates()
    }

    public var hasActiveTemplateFilters: Bool {
        templateModelFilter != "all"
            || favoritesOnlyFilter
            || selectedGenreFilter != "All"
            || !activeKeywords.isEmpty
            || selectedKey != "All"
            || selectedScale != "All"
            || selectedVocal != "All"
            || selectedTimeSignature != "All"
            || selectedVocalRegister != "All"
            || selectedLanguage != "All"
    }

    public func filterTemplates() {
        let query = searchQuery.trimmingCharacters(in: .whitespacesAndNewlines)
        let terms = PresetSearchIndex.terms(query)
        let chipTerms = activeKeywords.map(PresetSearchIndex.terms).filter { !$0.isEmpty }

        let passes: (PromptTemplate) -> Bool = { [self] t in
            if favoritesOnlyFilter && !t.is_favorite { return false }

            if templateModelFilter != "all" {
                let modelKey = t.normalizedModelFamily ?? "universal"
                if modelKey != templateModelFilter { return false }
            }

            if selectedGenreFilter != "All" {
                let bucket = Self.normalizedGenreBucket(t.genre) ?? t.genre
                let matchesGenre = bucket.caseInsensitiveCompare(selectedGenreFilter) == .orderedSame
                    || t.genre.localizedCaseInsensitiveContains(selectedGenreFilter)
                    || t.subgenre.localizedCaseInsensitiveContains(selectedGenreFilter)
                if !matchesGenre { return false }
            }
            if selectedKey != "All" && t.key != selectedKey { return false }
            if selectedScale != "All" && t.scale?.lowercased() != selectedScale.lowercased() { return false }
            if selectedVocal != "All" {
                let v = t.isInstrumentalTemplate ? "instrumental" : t.vocal.lowercased()
                if v != selectedVocal.lowercased() { return false }
            }
            if selectedTimeSignature != "All" && t.time_signature != selectedTimeSignature { return false }
            if selectedVocalRegister != "All" && (t.vocal_register ?? "").lowercased() != selectedVocalRegister.lowercased() { return false }
            if selectedLanguage != "All" && t.language.lowercased() != selectedLanguage.lowercased() { return false }
            for chip in chipTerms where presetIndex.score(id: t.id, terms: chip) == nil { return false }
            return true
        }

        var matches: [(template: PromptTemplate, score: Double)] = []
        var related: [(template: PromptTemplate, score: Double)] = []
        if terms.isEmpty {
            matches = templates.filter(passes).map { ($0, 0) }
        } else {
            for t in templates where passes(t) {
                if let score = presetIndex.score(id: t.id, terms: terms) {
                    matches.append((t, score))
                } else if let relScore = presetIndex.relatedScore(id: t.id, terms: terms) {
                    related.append((t, relScore))
                }
            }
        }

        let orderedMatches: [PromptTemplate]
        if sortColumn == "match" && !terms.isEmpty {
            orderedMatches = matches.sorted { a, b in
                a.score != b.score ? a.score > b.score : columnOrder(a.template, b.template)
            }.map(\.template)
        } else {
            orderedMatches = matches.map(\.template).sorted(by: columnOrder)
        }

        let orderedRelated: [PromptTemplate]
        if sortColumn == "match" && !terms.isEmpty {
            orderedRelated = related.sorted { a, b in
                a.score != b.score ? a.score > b.score : columnOrder(a.template, b.template)
            }.prefix(20).map(\.template)
        } else {
            orderedRelated = related.map(\.template).sorted(by: columnOrder).prefix(20).map { $0 }
        }

        relatedTemplateIDs = Set(orderedRelated.map(\.id))
        filteredTemplates = orderedMatches + orderedRelated
    }

    private func columnOrder(_ a: PromptTemplate, _ b: PromptTemplate) -> Bool {
        let order: ComparisonResult
        switch sortColumn {
        case "created", "match":
            let leftTs = a.isCurated ? 0.0 : a.created_at
            let rightTs = b.isCurated ? 0.0 : b.created_at
            order = leftTs == rightTs ? .orderedSame : (leftTs < rightTs ? .orderedAscending : .orderedDescending)
        case "genre":
            order = a.genre.localizedStandardCompare(b.genre)
        case "bpm":
            let left = a.bpm ?? 0, right = b.bpm ?? 0
            order = left == right ? .orderedSame : (left < right ? .orderedAscending : .orderedDescending)
        case "model":
            order = a.shortModelBadge.localizedStandardCompare(b.shortModelBadge)
        default:
            order = a.title.localizedStandardCompare(b.title)
        }
        if order == .orderedSame {
            let byTitle = a.title.localizedStandardCompare(b.title)
            return byTitle == .orderedSame ? a.id < b.id : byTitle == .orderedAscending
        }
        return sortAscending ? order == .orderedAscending : order == .orderedDescending
    }

    public func toggleKeyword(_ term: String) {
        let clean = term.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !clean.isEmpty else { return }
        if let idx = activeKeywords.firstIndex(where: { $0.caseInsensitiveCompare(clean) == .orderedSame }) {
            activeKeywords.remove(at: idx)
        } else {
            activeKeywords.append(clean)
        }
        filterTemplates()
    }

    public func removeKeyword(_ term: String) {
        activeKeywords.removeAll { $0 == term }
        filterTemplates()
    }
    /// Instrumental is a flag: it never edits the lyrics or the caption. The lyrics stay in the
    /// editor (hidden while it is on) and come back when it is turned off; a queued take sends
    /// the engine's instrumental tag instead of them.
    public func toggleInstrumental() {
        isInstrumental.toggle()
        // A reloaded instrumental take has only the tag as its lyrics; clear it so the editor starts empty.
        if !isInstrumental, lyrics.trimmingCharacters(in: .whitespacesAndNewlines).lowercased() == "[instrumental]" {
            lyrics = ""
        }
    }

    /// The lyrics the selected engine gets for an instrumental take.
    var instrumentalLyrics: String {
        engineSpec?.instrumentalTag ?? "[instrumental]"
    }

    public func refreshLyrics() {
        let sets = DB.shared.fetchLyrics(forPromptId: selectedTemplate?.id)
        self.availableLyricSets = sets
    }

    public func insertLyricsTag(_ tag: String) {
        // A tag means the user is writing lyrics: switch Instrumental off and keep the text.
        if isInstrumental {
            isInstrumental = false
        }
        if lyrics.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty {
            lyrics = tag + "\n"
        } else {
            lyrics += "\n\n" + tag + "\n"
        }
    }

    // MARK: - Queue & Generation Execution
    private func setQueuePaused(_ paused: Bool) {
        self.isQueuePaused = paused
        UserDefaults.standard.set(paused, forKey: "queueProcessingPaused")
        recomputeQueueEta()
    }

    /// Resume the preserved queue without adding another item.
    public func resumeQueue() {
        guard queuePending > 0 else { return }
        setQueuePaused(false)
        statusText = "Resuming queue..."
        startWorkerIfNeeded()
    }

    /// Every request enters the managed queue. Green means go: when idle or paused this
    /// resumes processing after enqueue; while active it appends behind the running item.
    public func addToQueue() {
        guard requireDownloadedModel(selectedModel) else { return }
        if editingQueueJobId != nil { finishEditingQueueJob() }
        let shouldStart = !isGenerating
        if isQueuePaused { setQueuePaused(false) }
        enqueueCurrentParams(startWorker: shouldStart)
    }

    private func enqueueCurrentParams(startWorker: Bool) {
        guard let adapters = adapterSnapshot() else { return }
        let runCaption = caption
        let runLyrics = isInstrumental ? instrumentalLyrics : lyrics
        let timeWish = Self.instrumentalTimeWish(spec: engineSpec, lyrics: runLyrics, seconds: timeWishSeconds)
        let runDuration = timeWish ?? queuedDuration(for: selectedModelFamily)
        let runSteps = steps
        let runGuidance = guidance
        let runFormat = outputFormat.rawValue
        let runModel = selectedModel
        // If the user has an active custom/transcribed ABC score while Planning was set to Off,
        // switch to the engine's score-following mode so the score is rendered, not dropped.
        let trimmedAbc = abcScoreText.trimmingCharacters(in: .whitespacesAndNewlines)
        if engineSpec?.control("abc") != nil, abcScoreIsUserEdited, !trimmedAbc.isEmpty, cotMode == .off {
            cotMode = scoreFollowingMode
            appendLog(component: .abc, level: .info,
                      message: "Switched Planning from Off to \(cotMode.displayName) to render your ABC score",
                      detail: "cot=\(cotMode.rawValue)")
        }
        let runAbc = (!usesAbcScore || trimmedAbc.isEmpty) ? nil : abcScoreText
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
        let typedTitle = songTitle.trimmingCharacters(in: .whitespacesAndNewlines)
        if !typedTitle.isEmpty {
            paramsObj["title"] = typedTitle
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
            // The imported song's genre wins over a preset that happens to be selected.
            let swGenre = selectedSongwriterGenre ?? "", swSubgenre = selectedSongwriterSubgenre ?? ""
            if !(swGenre.isEmpty && swSubgenre.isEmpty) {
                paramsObj["genre"] = swGenre
                paramsObj["subgenre"] = swSubgenre
            }
        }
        if let abc = runAbc {
            // Durable per-job snapshot: paused queues may survive app relaunch or reboot,
            // so do not use NSTemporaryDirectory (macOS may purge it before Resume).
            let abcDir = homeDirectory.appendingPathComponent("queue-abc", isDirectory: true)
            let queuedAbc = abcDir.appendingPathComponent("score_\(UUID().uuidString).abc")
            do {
                try FileManager.default.createDirectory(at: abcDir, withIntermediateDirectories: true)
                try abc.write(to: queuedAbc, atomically: true, encoding: .utf8)
            } catch {
                statusText = "Could not queue ABC score: \(error.localizedDescription)"
                appendLog(component: .abc, level: .error, message: "ABC snapshot failed; item not queued", detail: "error=\(error)")
                return
            }
            paramsObj["abc_file"] = queuedAbc.path
        }

        guard let data = try? JSONSerialization.data(withJSONObject: paramsObj),
              let paramsJson = String(data: data, encoding: .utf8) else {
            statusText = "Could not encode queued settings"
            return
        }
        let batchId = UUID().uuidString

        let count = self.batchCount
        let isLocked = self.isSeedLocked
        let lockedVal = Int(self.lockedSeedString.trimmingCharacters(in: .whitespaces))
        let linkedPromptId = self.selectedTemplate.flatMap { Int($0.id) }

        DispatchQueue.global(qos: .userInitiated).async { [weak self] in
            var position = DB.shared?.nextQueuedPosition() ?? 1
            for i in 0..<count {
                let jobSeed: Int
                let seedMode: String
                if isLocked, let locked = lockedVal {
                    jobSeed = (i == 0) ? locked : ((locked + i * 7919) % 1_000_000_000)
                    seedMode = "locked"
                } else {
                    jobSeed = Int.random(in: 100_000...999_999_999)
                    seedMode = "random"
                }

                let jobId = DB.shared?.enqueueJob(
                    batchId: batchId,
                    modelId: runModel,
                    caption: runCaption,
                    lyrics: runLyrics,
                    seed: jobSeed,
                    params: paramsJson,
                    position: position,
                    promptId: linkedPromptId
                ) ?? -1
                position += 1

                DispatchQueue.main.async {
                    self?.appendLog(component: .queue, level: jobId > 0 ? .info : .error,
                                    message: "Queued job #\(i+1)/\(count)",
                                    detail: "mode=\(seedMode) seed=\(jobSeed) id=\(jobId)")
                }
            }
            DispatchQueue.main.async {
                self?.refreshQueueDepth()
                if startWorker { self?.startWorkerIfNeeded() }
            }
        }
    }


    public func startWorkerIfNeeded() {
        guard !isGenerating, !isQueuePaused, queuePending > 0 else { return }
        // One heavyweight model at a time: a running evaluation finishes first (onIdle retries).
        guard !plugins.isRunningJob else {
            statusText = "Waiting for SongBench to finish…"
            return
        }

        self.lastWorkerError = nil
        self.isGenerating = true
        self.statusText = "Worker active..."
        self.appendLog(component: .worker, level: .info, message: "Launching backend worker", detail: "python=\(pythonBin)")
        self.preventSleep(reason: "MusicStudio generating audio tracks")

        let outDir = UserDefaults.standard.string(forKey: "outputDirectory") ?? SetupManager.defaultOutputDirectory.path

        let task = Process()
        task.executableURL = URL(fileURLWithPath: pythonBin)
        // --post-process: after each song the worker waits for the plugin results on stdin.
        task.arguments = [studioScript, "--db", dbPath, "--output-dir", outDir, "worker", "--post-process"]
        task.environment = engineEnvironment.merging([
            "SONGWRITER_API_URL": SongwriterAPI.configuredBaseURL,
            "SONGWRITER_API_TOKEN": SongwriterAPI.configuredToken,
        ]) { $1 }

        // Separate pipes: stdout carries JSON events, stderr is library output. Both are read
        // whole-line, so an event split across pipe reads is never dropped or corrupted.
        let outPipe = Pipe(), errPipe = Pipe()
        task.standardOutput = outPipe
        task.standardError = errPipe
        let inPipe = Pipe()
        task.standardInput = inPipe
        // A reply after the worker exits must fail with EPIPE, not kill the app with SIGPIPE.
        _ = fcntl(inPipe.fileHandleForWriting.fileDescriptor, F_SETNOSIGPIPE, 1)
        self.workerInput = inPipe.fileHandleForWriting
        LineReader.attach(to: outPipe) { [weak self] lines in self?.parseWorkerLines(lines) }
        LineReader.attach(to: errPipe) { [weak self] lines in self?.logProcessOutput(lines, component: .worker) }

        task.terminationHandler = { [weak self] _ in
            DispatchQueue.main.async {
                guard let self = self else { return }
                self.workerProcess = nil
                self.isGenerating = false
                self.allowSleep()
                DB.shared.requeueRunningJobs()
                self.loadHistory()
                self.refreshQueueDepth()
                self.liveStage = ""
                self.liveEtaString = ""
                self.liveProgressFraction = 0
                self.liveRemainingSeconds = 0
                self.generationStartTime = nil
                self.stopEtaTicker()
                self.workerInput = nil
                self.plugins.generationActive = false
                if let token = self.postProcessToken { self.plugins.cancel(token) }

                if self.queuePending > 0 {
                    if self.isQueuePaused {
                        self.statusText = "Queue paused"
                        self.appendLog(component: .queue, level: .info, message: "Queue paused", detail: "pending=\(self.queuePending)")
                    } else {
                        self.appendLog(component: .queue, level: .info, message: "\(self.queuePending) job(s) pending — restarting worker", detail: "pending=\(self.queuePending)")
                        self.startWorkerIfNeeded()
                    }
                } else if self.lastWorkerError != nil || self.queueJobs.contains(where: { $0.status == "error" }) {
                    self.statusText = "Queue finished with errors — open Queue for details"
                } else {
                    self.setQueuePaused(false)
                    self.statusText = "Ready"
                }
                self.recomputeQueueEta()
            }
        }

        self.workerProcess = task
        self.songBenchMissingWarned = false
        self.plugins.generationActive = true
        do {
            try task.run()
        } catch {
            self.workerProcess = nil
            self.workerInput = nil
            self.plugins.generationActive = false
            self.isGenerating = false
            self.setQueuePaused(true)
            self.refreshQueueDepth()
            self.statusText = "Worker failed to launch — queue paused: \(error.localizedDescription)"
            self.appendLog(component: .worker, level: .error, message: "Worker spawn failed; queue preserved", detail: "error=\(error)")
            self.allowSleep()
        }
    }

    /// stderr lines from an engine process: console text, never parsed as events.
    func logProcessOutput(_ lines: [String], component: LogComponent) {
        for line in lines where !line.trimmingCharacters(in: .whitespaces).isEmpty {
            appendLog(line, component: component, level: .info)
        }
    }

    func parseWorkerLines(_ lines: [String]) {
        for l in lines where !l.trimmingCharacters(in: .whitespaces).isEmpty {
            if let data = l.data(using: .utf8),
               let msg = try? JSONDecoder().decode(EventMessage.self, from: data) {

                let comp = msg.component.flatMap { LogComponent.fromString($0) } ?? .worker
                let lvl = msg.level.flatMap { LogLevel.fromString($0) } ?? .info

                if msg.event == "log", let txt = msg.message {
                    self.appendLog(component: comp, level: lvl, message: txt)
                    if !txt.starts(with: "[AutoRegressive]") && !txt.starts(with: "[FlowMatching]") && !txt.starts(with: "[nar]") {
                        statusText = txt
                    }
                } else if msg.event == "start" {
                    plugins.generationActive = true
                    liveStage = "Initializing"
                    currentArFrame = 0
                    currentFlowChunk = 0
                    currentNarStep = 0
                    let runningDuration = msg.duration ?? duration
                    let runningModel = msg.model ?? selectedModel
                    totalArFrames = Int(runningDuration * 25.0)
                    self.generationStartTime = Date()
                    self.estimatedSongSeconds = self.estimateSongSeconds(modelId: runningModel, audioDuration: runningDuration)
                    self.isEtaOverrun = false
                    self.liveProgressFraction = 0
                    self.liveRemainingSeconds = self.estimatedSongSeconds
                    self.refreshQueueDepth()
                    self.startEtaTicker()
                    self.recomputeQueueEta()
                    self.appendLog(component: .worker, level: .info, message: "Started generation for song \(msg.index ?? 1)/\(msg.total ?? 1)", detail: "steps=\(msg.steps ?? steps) seed=\(msg.seed ?? 0) model=\(runningModel)")
                } else if msg.event == "progress" {
                    if msg.stage == "ar" {
                        liveStage = "AR"
                        currentArFrame = msg.frame ?? currentArFrame
                        totalArFrames = msg.max_frames ?? totalArFrames
                        currentArFps = msg.fps ?? currentArFps
                        liveEtaString = String(format: "%.1f f/s", currentArFps)
                        // Stage telemetry is informational; the monotonic ticker owns ETA/progress.
                        let detailStr = "\(currentArFrame)/\(totalArFrames) frames · \(String(format: "%.1f", currentArFps)) f/s"
                        self.appendLog(component: .ar, level: .debug, message: "Autoregressive synthesis frame \(currentArFrame)/\(totalArFrames)", detail: detailStr)
                    } else if msg.stage == "dit" || msg.stage == "flow" {
                        liveStage = "Flow"
                        currentFlowChunk = msg.chunk ?? currentFlowChunk
                        let flowStep = msg.step ?? 0
                        let flowSteps = msg.steps ?? 30
                        liveEtaString = "Chunk \(currentFlowChunk)"
                        // Stage telemetry is informational; the monotonic ticker owns ETA/progress.
                        self.appendLog(component: .flow, level: .debug, message: "Flow matching chunk \(currentFlowChunk)", detail: "step=\(flowStep)/\(flowSteps)")
                    } else if msg.stage == "plan" {
                        liveStage = "Plan"
                        statusText = "Composing symbolic ABC score..."
                        self.appendLog(component: .cot, level: .info, message: msg.message ?? "Generating symbolic ABC plan", detail: "")
                    } else if msg.stage == "semantic" {
                        liveStage = "Semantic"
                        statusText = "Generating acoustic tokens..."
                        self.appendLog(component: .ar, level: .debug, message: msg.message ?? "Generating acoustic semantic tokens", detail: "")
                    } else if msg.stage == "nar" {
                        liveStage = "NAR"
                        currentNarStep = msg.step ?? currentNarStep
                        totalNarSteps = msg.total_steps ?? totalNarSteps
                        liveEtaString = "Step \(currentNarStep)/\(totalNarSteps)"
                        let solver = (extraOptions["ode_method"]?.text ?? "midpoint").capitalized
                        // Stage telemetry is informational; the monotonic ticker owns ETA/progress.
                        self.appendLog(component: .nar, level: .debug, message: msg.message ?? "\(solver) ODE flow step \(currentNarStep)/\(totalNarSteps)", detail: "step=\(currentNarStep)/\(totalNarSteps)")
                    } else if msg.stage == "vae" {
                        liveStage = "VAE"
                        statusText = "Decoding waveform audio..."
                        self.appendLog(component: .vae, level: .info, message: msg.message ?? "Decoding latents to final waveform", detail: "")
                    }
                } else if msg.event == "plan_complete", let score = msg.abc {
                    self.abcScoreText = score
                    if let plannedSeed = msg.seed {
                        self.lockedSeedString = String(plannedSeed)
                        self.isSeedLocked = true
                    }
                    if let rawCot = msg.cot, let mode = CoTMode(rawValue: rawCot), mode != .off {
                        self.cotMode = self.supportedPlanMode(mode)
                    }
                    let elapsed = msg.elapsed_sec ?? 0
                    self.statusText = String(format: "Composed ABC score in %.1fs — edit if desired, then Add to Queue", elapsed)
                    self.appendLog(component: .cot, level: .info,
                                   message: "Composed symbolic ABC score (\(score.count) chars)",
                                   detail: "seed=\(msg.seed ?? 0) elapsed=\(String(format: "%.1f", elapsed))s")
                } else if msg.event == "post_process" {
                    handlePostProcess(msg)
                } else if msg.event == "eval_complete" {
                    self.loadHistory()
                    statusText = "SongBench evaluation complete"
                    self.appendLog(component: .eval, level: .info, message: "SongBench evaluation completed", detail: "generation=\(msg.generation_id ?? 0)")
                } else if msg.event == "eval_failed" {
                    self.loadHistory()
                    let warning = msg.error ?? msg.message ?? "SongBench evaluation failed"
                    statusText = "Evaluation failed — track preserved"
                    self.appendLog(component: .eval, level: .warn, message: warning, detail: "generation=\(msg.generation_id ?? 0)")
                } else if msg.event == "complete", let item = msg.item {
                    DB.shared.invalidateCalibrationCache()
                    self.loadHistory()
                    self.loadTemplates()
                    self.refreshQueueDepth()
                    self.generationStartTime = nil
                    self.liveRemainingSeconds = 0
                    self.liveProgressFraction = 0
                    self.isEtaOverrun = false
                    self.stopEtaTicker()
                    self.recomputeQueueEta()
                    self.appendLog(component: .worker, level: .info, message: "Generation completed: \(URL(fileURLWithPath: item.output_file).lastPathComponent)", detail: "size=\(String(format: "%.2f", item.size_mb))MB elapsed=\(String(format: "%.1f", item.elapsed_sec))s")
                    self.statusText = "Finished: \(URL(fileURLWithPath: item.output_file).lastPathComponent)"
                    if self.selectedTab != .studio {
                        self.hasUnviewedGenerations = true
                    }

                    // Load generated ABC sidecar ONLY if the user has not supplied their own score
                    if let sidecar = item.sidecar_file, FileManager.default.fileExists(atPath: sidecar),
                       let abcContent = try? String(contentsOfFile: sidecar, encoding: .utf8) {
                        if self.abcScoreIsUserEdited {
                            self.appendLog(component: .abc, level: .info, message: "Kept your edited ABC score (engine used it as the plan)", detail: "user_score_preserved")
                        } else {
                            self.isLoadingEngineScore = true
                            self.abcScoreText = abcContent
                            self.isLoadingEngineScore = false
                            self.appendLog(component: .abc, level: .info, message: "Loaded generated ABC score into score editor", detail: "\(abcContent.count) chars")
                        }
                    }

                    // Autoplay if single job finished
                    if self.queuePending == 0 {
                        self.playAudio(path: item.output_file)
                    }
                } else if msg.event == "error", let err = msg.message {
                    self.lastWorkerError = err
                    self.appendLog(component: .worker, level: .error, message: err, detail: "")
                    self.statusText = "Error: \(err)"
                    self.refreshQueueDepth()
                }
            } else {
                self.appendLog(l, component: .worker, level: .info)
            }
        }
    }
    /// Pause processing without losing work. The running song is interrupted and returned
    /// to the front of the queue by the worker termination handler, then Resume restarts it.
    public func pauseQueue() {
        setQueuePaused(true)
        statusText = "Pausing queue..."
        if let proc = workerProcess, proc.isRunning {
            proc.terminate()
        } else {
            DB.shared.requeueRunningJobs()
            refreshQueueDepth()
            statusText = "Queue paused"
        }
    }

    /// Explicit destructive operation: stop processing and remove every pending item.
    public func clearQueue() {
        DB.shared.clearQueue()
        setQueuePaused(false)
        if let proc = workerProcess, proc.isRunning { proc.terminate() }
        refreshQueueDepth()
        statusText = "Queue cleared"
    }

    /// Remove only this item. Removing the running item kills its worker; remaining queued
    /// items continue automatically. Removing a queued item does not affect processing.
    public func stopJob(id: Int, isRunning: Bool) {
        DB.shared.cancelJob(id: id)
        if isRunning {
            setQueuePaused(false)
            if let proc = workerProcess, proc.isRunning { proc.terminate() }
            liveStage = ""
            liveEtaString = ""
            liveProgressFraction = 0
            liveRemainingSeconds = 0
            generationStartTime = nil
            stopEtaTicker()
        }
        refreshQueueDepth()
    }

    public func dismissFailedJobs() {
        DB.shared.dismissFailedJobs()
        lastWorkerError = nil
        refreshQueueDepth()
        if queuePending == 0 { statusText = "Ready" }
    }

    public func refreshQueueDepth() {
        self.queuePending = DB.shared.pendingJobCount()
        self.queueJobs = DB.shared.fetchQueueJobs()
        self.reconcileEditingQueueJob()
        self.recomputeQueueEta()
        refreshSongwriterLocalState()
    }

    public func refreshSongwriterLocalState() {
        var state = DB.shared.songwriterLocalState()
        state.queued.formUnion(songwriterQueuing)
        guard state != songwriterLocalState else { return }
        songwriterLocalState = state
        songwriterListVersion &+= 1
    }
    /// Observe another `studio.py` process without taking ownership of its work.
    private func startExternalChangePolling() {
        guard externalChangeTimer == nil else { return }
        observedDatabaseVersion = DB.shared.dataVersion()
        refreshDirectGenerationStatus()
        externalChangeTimer = Timer.scheduledTimer(withTimeInterval: 2, repeats: true) { [weak self] _ in
            Task { @MainActor in self?.pollExternalChanges() }
        }
    }

    private func pollExternalChanges() {
        let version = DB.shared.dataVersion()
        refreshDirectGenerationStatus()
        guard version != observedDatabaseVersion else { return }
        observedDatabaseVersion = version
        loadHistory()
        loadTemplates()
        refreshQueueDepth()
    }

    private func refreshDirectGenerationStatus() {
        let path = "\(dbPath).direct-generation.json"
        guard let data = try? Data(contentsOf: URL(fileURLWithPath: path)),
              let status = try? JSONSerialization.jsonObject(with: data) as? [String: Any],
              let pid = status["pid"] as? Int, pid > 0,
              kill(pid_t(pid), 0) == 0 || errno == EPERM else {
            directGeneration = nil
            return
        }
        directGeneration = (status["title"] as? String ?? "Untitled",
                            status["model"] as? String ?? "Direct CLI")
    }

    public func loadHistory() {
        self.history = DB.shared.fetchGenerations().sorted(using: historySortOrder)
        if let id = selectedTrack?.id {
            selectedTrack = history.first { $0.id == id }
        }
        refreshSongwriterLocalState()
    }

    /// Sets or clears the listener's 0.0-10.0 rating. `studio.py rate` writes it into an MP3
    /// as an ID3 POPM frame, then into the database. The plugin host keeps cover and SongBench
    /// jobs off the file meanwhile, so two writers never replace it at the same time.
    public func setUserRating(_ rating: Double?, for item: GenerationHistoryItem) {
        if let rating, !UserRating.isValid(rating) {
            statusText = "Score must be from 0.0 to 10.0 with at most one decimal"
            return
        }
        guard let generationId = Int(item.id) else { return }
        var arguments = [studioScript, "--db", dbPath, "rate", "--generation-id", String(generationId)]
        arguments += rating.map { ["--rating", String(format: "%.1f", $0)] } ?? ["--clear"]
        let python = pythonBin, env = engineEnvironment
        plugins.withFile(item.output_file) { [weak self] done in
            self?.engineQueue.async {
                let result = EngineProcess.run(python: python, arguments: arguments, environment: env)
                DispatchQueue.main.async {
                    done()
                    guard let self else { return }
                    if result.status != 0 {
                        let reason = Self.ratingError(result.output)
                        self.statusText = "Could not save the rating: \(reason)"
                        self.appendLog(component: .db, level: .error, message: "Rating was not saved", detail: reason)
                    }
                    self.loadHistory()
                }
            }
        }
    }

    /// The `error` from `studio.py rate`'s JSON reply, else its last output line.
    private static func ratingError(_ output: String) -> String {
        let last = output.split(separator: "\n").last.map(String.init) ?? ""
        if let data = last.data(using: .utf8),
           let reply = try? JSONSerialization.jsonObject(with: data) as? [String: Any],
           let error = reply["error"] as? String {
            return error
        }
        return last.isEmpty ? "studio.py rate failed" : last
    }



    /// Repopulate the entire Create tab from a rendered track's stored metadata + sidecar files.
    /// Selecting a song in the media player restores its caption, lyrics, seed, model, params, and ABC score.
    public func loadFromHistory(_ item: GenerationHistoryItem) {
        guard requireDownloadedModel(item.model) else { return }
        if editingQueueJobId != nil { finishEditingQueueJob() }
        selectModel(id: item.model)

        // Caption + lyrics from the recorded generation
        if !item.caption.isEmpty { self.caption = item.caption }
        self.lyrics = item.lyrics
        self.isInstrumental = item.lyrics.trimmingCharacters(in: .whitespacesAndNewlines).lowercased() == "[instrumental]"
            || item.lyrics.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty

        // Params
        if engineSupportsDuration { self.duration = item.duration }
        self.timeWishSeconds = engineSpec?.timeWish(item.timeWishSeconds) ?? 0
        self.steps = Self.validSteps(item.steps, for: selectedModelFamily)
        self.guidance = item.guidance

        // Songwriter link: a reloaded Songwriter take queues as that song again, with its
        // title and genre. Any other render clears an earlier import, so its link is not reused.
        if let link = DB.shared.songwriterLink(generationId: item.id) {
            selectedSongwriterId = link.id
            selectedSongwriterRevision = link.revision
            selectedSongwriterTitle = link.title ?? item.title
            selectedSongwriterGenre = link.genre
            selectedSongwriterSubgenre = link.subgenre
        } else {
            selectedSongwriterId = nil
            selectedSongwriterRevision = nil
            selectedSongwriterTitle = nil
            selectedSongwriterGenre = nil
            selectedSongwriterSubgenre = nil
        }
        let reloadedTitle = item.title ?? selectedSongwriterTitle ?? ""
        songTitle = reloadedTitle == "Untitled" ? "" : reloadedTitle

        // Seed (lock to reproduce)
        self.lockedSeedString = String(item.seed)
        self.isSeedLocked = true

        // Output format
        if let fmt = AudioFormat(rawValue: item.format) { self.outputFormat = fmt }

        // ABC sidecar score (YuE2)
        if let sidecar = item.sidecar_file, FileManager.default.fileExists(atPath: sidecar),
           let score = try? String(contentsOfFile: sidecar, encoding: .utf8) {
            self.isLoadingEngineScore = true
            self.abcScoreText = score
            self.isLoadingEngineScore = false
        }

        self.selectedTab = .create
        self.appendLog(component: .ui, level: .info, message: "Loaded settings from \(URL(fileURLWithPath: item.output_file).lastPathComponent)", detail: "seed=\(item.seed) model=\(item.model)")
    }

    public func deleteGeneration(_ item: GenerationHistoryItem) {
        if currentPlayingFile == item.output_file {
            stopAudio()
        }
        DB.shared.deleteGeneration(id: item.id)
        if FileManager.default.fileExists(atPath: item.output_file) {
            try? FileManager.default.removeItem(atPath: item.output_file)
        }
        if let sidecar = item.sidecar_file, FileManager.default.fileExists(atPath: sidecar) {
            try? FileManager.default.removeItem(atPath: sidecar)
        }
        loadHistory()
    }

    // MARK: - Audio Playback
    /// Load a file into the single playback engine. Output routing (Mac speakers or a
    /// receiver) is independent of this call: while casting, the network sink follows
    /// the engine through the post-effect tap, so track changes, plugins and seeks
    /// reach the receiver without any file being handed to it.
    public func playAudio(path: String) {
        let filename = URL(fileURLWithPath: path).lastPathComponent
        guard FileManager.default.fileExists(atPath: path) else {
            playbackError = "Audio file missing: \(filename)"
            return
        }
        playbackError = nil
        stopAudio()
        do {
            try audioEngine.load(path: path)
            self.isPlayingAudio = true
            self.currentPlayingFile = path
            self.audioDuration = audioEngine.durationSeconds
            startPlaybackTimer()
            if isCasting {
                netAudio.setTitle(URL(fileURLWithPath: path).lastPathComponent)
                // The receiver may have dropped its session while nothing played;
                // resume makes the sidecar verify audio reaches it and restart if not.
                netAudio.transport("resume")
            }
        } catch {
            playbackError = "Could not play \(filename): \(error.localizedDescription)"
        }
    }

    public func togglePlayPause() {
        // The engine owns the playhead whether output is local or a receiver. Pausing
        // the engine stops the tapped PCM (so the receiver goes quiet) without tearing
        // down the session; resuming continues from the same position.
        guard currentPlayingFile != nil || audioEngine.isPlaying else {
            if let first = history.first { playAudio(path: first.output_file) }
            return
        }
        if audioEngine.isPlaying {
            audioEngine.pause()
            isPlayingAudio = false
            if isCasting { netAudio.transport("pause") }
        } else {
            audioEngine.resume()
            isPlayingAudio = true
            if isCasting { netAudio.transport("resume") }
        }
    }

    /// Toggle the live plugin bypass. Flips AU processing without touching the graph or
    /// playhead; while casting, the streamed audio changes and the session stays up.
    public func toggleEffectBypass() {
        audioEngine.setEffectBypassed(!audioEngine.effectBypassed)
        effectBypassed = audioEngine.effectBypassed
    }

    /// Advance to the next / previous track in the queue (history list). Works
    /// identically for local and receiver output: it moves the engine to the new file;
    /// while casting, the live tap follows automatically.
    public func nextTrack() { stepTrack(by: +1) }
    public func previousTrack() { stepTrack(by: -1) }

    private func stepTrack(by delta: Int) {
        guard !history.isEmpty else { return }
        let cur = currentPlayingFile
        let idx = history.firstIndex { $0.output_file == cur } ?? 0
        let next = idx + delta
        guard next >= 0 && next < history.count else { return }
        let item = history[next]
        selectedTrack = item
        playAudio(path: item.output_file)   // receiver session stays up; tap follows
    }

    public func stopAudio() {
        audioEngine.stop()
        self.isPlayingAudio = false
        self.currentPlayingFile = nil
        self.audioProgress = 0.0
        playbackTimer?.invalidate()
        playbackTimer = nil
    }

    // MARK: - Network Audio (Casting)
    //
    // File-based casting: when a renderer is selected, local playback stops and the
    // selected track file is served to the receiver at full rate (the live-tap model
    // left receivers silent and also played locally). The player bar's transport then
    // controls the remote session.

    private func observeNetAudioState() {
        netAudio.$state
            .removeDuplicates()
            .sink { [weak self] state in
                guard let self else { return }
                switch state {
                case .streaming:
                    // Receiver accepted the stream: now (and only now) silence the
                    // local speaker. Report measured session startup time.
                    if self.networkTapActive, !self.audioEngine.localMuted {
                        self.audioEngine.setLocalMuted(true)
                        if let t0 = self.castStartTime {
                            let ms = Int(Date().timeIntervalSince(t0) * 1000)
                            self.appendLog(component: .netaudio, level: .info,
                                message: "Receiver accepted stream; local output muted",
                                detail: "session startup \(ms) ms (sidecar-accept to mute; " +
                                        "not measured to speaker output)")
                            self.castStartTime = nil
                        }
                    }
                    self.isPlayingAudio = self.audioEngine.isPlaying
                case .error:
                    // Setup failed: keep local audible, surface the error.
                    self.teardownNetworkTap(restoreLocal: true)
                    if let e = self.netAudio.lastError {
                        self.statusText = "Network output error: \(e)"
                    }
                case .idle, .stopped:
                    self.teardownNetworkTap(restoreLocal: true)
                default:
                    break
                }
            }
            .store(in: &netAudioCancellables)
    }

    private var networkTapActive = false
    private var castStartTime: Date?

    private func startNetworkTapIfNeeded() {
        guard !networkTapActive else { return }
        let fmt = audioEngine.tapFormat
        netAudio.configureFeed(sampleRate: fmt.sampleRate, channels: fmt.channels)
        let net = netAudio   // feedPCM is nonisolated; avoid hopping through self
        audioEngine.startNetworkTap { data in net.feedPCM(data) }
        networkTapActive = true
        appendLog(component: .netaudio, level: .info,
                  message: "Streaming live post-effect PCM to receiver",
                  detail: "sr=\(fmt.sampleRate) ch=\(fmt.channels)")
    }

    private func teardownNetworkTap(restoreLocal: Bool) {
        guard networkTapActive else {
            if restoreLocal { audioEngine.setLocalMuted(false) }
            return
        }
        audioEngine.stopNetworkTap()   // also restores local volume
        networkTapActive = false
        appendLog(component: .netaudio, level: .info,
                  message: "Stopped network stream; local output restored", detail: "")
    }

    /// Begin discovery (starts the sidecar on first call).
    public func discoverReceivers() {
        netAudio.discover()
    }

    /// Select a receiver for LIVE processed-PCM streaming. The engine keeps rendering
    /// at its current playhead with the plugin chain intact; we start the tap, tell the
    /// sidecar to open a live stream, and mute local output only once the receiver
    /// accepts (handled in observeNetAudioState). On setup failure local stays audible.
    public func castTo(_ receiver: NetReceiver) {
        castStartTime = Date()
        // Ensure something is playing so the tap has audio; keep position + plugin.
        // Preserve the playhead: only load a track if none is loaded yet.
        if currentPlayingFile == nil, let path = currentCastableTrackPath {
            playAudio(path: path)
        }
        startNetworkTapIfNeeded()
        // Live stream: no file path, so the sidecar serves the continuous tap buffer.
        netAudio.selectLive(receiver, title: currentTrackTitle)
    }

    /// Stop the receiver session and restore local output at the engine's current
    /// playhead (the graph never stopped, so this is seamless).
    public func stopCasting() {
        netAudio.stop()
        teardownNetworkTap(restoreLocal: true)
        isPlayingAudio = audioEngine.isPlaying
    }

    private var currentTrackTitle: String {
        currentCastableTrackPath.map { URL(fileURLWithPath: $0).lastPathComponent } ?? ""
    }

    /// The file we would cast: whatever is loaded in the player, else the selected
    /// track, else the most recent history item.
    private var currentCastableTrackPath: String? {
        if let f = currentPlayingFile { return f }
        if let t = selectedTrack { return t.output_file }
        return history.first?.output_file
    }

    /// Is audio currently going to a network receiver? Requires an actually-active
    /// receiver, not just a lingering state, so local operations (plugin previews,
    /// live AU) are never accidentally redirected after a casting session ends.
    public var isCasting: Bool {
        guard netAudio.activeReceiverID != nil else { return false }
        switch netAudio.state {
        case .streaming, .connecting, .reconnecting, .paused: return true
        default: return false
        }
    }

    // MARK: - Studio Inspector
    /// Select a track for the Studio inspector and kick off its spectrogram render.
    public func selectTrack(_ item: GenerationHistoryItem) {
        self.selectedTrack = item
        requestSpectrogram(for: item.output_file)
        // With a live AU loaded, preview the track you selected so what you hear
        // is exactly what "Save Audio…" writes. The AU node stays in the graph.
        if pluginLiveActive, currentPlayingFile != item.output_file {
            playAudio(path: item.output_file)
        }
    }

    /// Lazily render + cache a mel-spectrogram PNG for a file via the Python engine.
    /// Idempotent: skips if cached or already in flight.
    public func requestSpectrogram(for path: String) {
        guard !path.isEmpty, FileManager.default.fileExists(atPath: path) else { return }
        if spectrogramPaths[path] != nil || spectrogramInFlight.contains(path) { return }
        spectrogramInFlight.insert(path)
        let py = pythonBin
        let script = studioScript
        let env = engineEnvironment
        DispatchQueue.global(qos: .userInitiated).async { [weak self] in
            let output = EngineProcess.run(python: py, arguments: [script, "spectrogram", path], environment: env).output
            // Output merges engine logs with the result; the result is the last JSON object with a path.
            let pngPath = output.split(separator: "\n").reversed().lazy.compactMap { line -> String? in
                guard let d = line.data(using: .utf8),
                      let obj = try? JSONSerialization.jsonObject(with: d) as? [String: Any] else { return nil }
                return obj["path"] as? String
            }.first
            DispatchQueue.main.async {
                guard let self else { return }
                self.spectrogramInFlight.remove(path)
                if let pngPath { self.spectrogramPaths[path] = pngPath }
            }
        }
    }

    // MARK: - VST / AU Plugin
    /// Open a file picker, let the user choose a .vst3/.component, and load its parameters.
    public func chooseAndLoadPlugin() {
        let panel = NSOpenPanel()
        panel.title = "Choose a VST3 or Audio Unit plugin"
        panel.canChooseFiles = true
        panel.canChooseDirectories = true   // .vst3/.component are bundle directories
        panel.allowsMultipleSelection = false
        panel.directoryURL = URL(fileURLWithPath: "/Library/Audio/Plug-Ins/VST3")
        panel.allowedContentTypes = []
        guard panel.runModal() == .OK, let url = panel.url else { return }
        loadPlugin(path: url.path)
    }

    /// Load a plugin. For an Audio Unit, labels/units come from its VST3 build when one is
    /// installed (the AU itself only reports raw 0..1 values); audio still runs live via the AU.
    public func loadPlugin(path: String) {
        clearPlugin()
        pluginBusy = true
        pluginStatus = "Loading \(URL(fileURLWithPath: path).lastPathComponent)…"
        let isAU = AudioUnitHost.isAudioUnit(path: path)
        let renderPath = isAU ? (AudioUnitHost.sibling(of: path, ext: "vst3") ?? path) : path
        // Live hosting is what puts the effect into the engine graph, and therefore into
        // the post-effect tap that feeds a receiver. Prefer the AU build whenever one is
        // installed, even if the user picked the .vst3.
        let liveAUPath = isAU ? path : AudioUnitHost.sibling(of: path, ext: "component")
        let py = pythonBin, script = studioScript, env = engineEnvironment
        // --list-params requires an input arg; use the selected track or any placeholder.
        let inputArg = selectedTrack?.output_file ?? "/dev/null"
        DispatchQueue.global(qos: .userInitiated).async { [weak self] in
            let output = EngineProcess.run(python: py, arguments: [script, "effect", inputArg, "--plugin", renderPath, "--list-params"],
                                           environment: env).output
            var plugin: VSTPlugin? = nil
            var errMsg: String? = nil
            // Output merges engine logs with the result; parse the last JSON line.
            let lastJSON = output.split(separator: "\n").last { $0.hasPrefix("{") }.map { Data($0.utf8) } ?? Data(output.utf8)
            if let p = VSTPlugin.parse(lastJSON, path: path, renderPath: renderPath) {
                plugin = p
            } else if let obj = try? JSONSerialization.jsonObject(with: lastJSON) as? [String: Any],
                      let e = obj["error"] as? String {
                errMsg = e
            } else {
                errMsg = "Could not read plugin parameters."
            }
            DispatchQueue.main.async {
                guard let self else { return }
                self.pluginBusy = false
                guard let plugin else {
                    self.pluginStatus = errMsg ?? "Failed to load plugin."
                    return
                }
                self.loadedPlugin = plugin
                self.pluginParameters = plugin.parameters
                if !plugin.isEffect {
                    self.pluginEngineMode = .none
                    self.pluginStatus = "\(plugin.name) is an instrument, not an effect."
                } else if let auPath = liveAUPath {
                    self.pluginEngineMode = .realtimeAU
                    self.activateLiveAU(path: auPath, name: plugin.name)
                } else {
                    // VST3 with no AU build: AVAudioEngine can't host VST3 in real time,
                    // so this falls back to offline preview renders.
                    self.pluginEngineMode = .offline
                    self.pluginStatus = "Loaded \(plugin.name). Preview updates shortly after you change a value."
                }
            }
        }
    }

    /// VST3 preview: render to a temp WAV and play it (no files left in the output folder).
    public func applyPluginToSelectedTrack() {
        guard let plugin = loadedPlugin else { return }
        let resumeAt = audioProgress
        let tmp = FileManager.default.temporaryDirectory
            .appendingPathComponent("musicstudio_preview_\(UUID().uuidString).wav")
        pluginStatus = "Updating preview through \(plugin.name)…"
        renderVST(to: tmp) { [weak self] result in
            guard let self else { return }
            switch result {
            case .success(let url):
                if let old = self.vstPreviewFile, old != url { try? FileManager.default.removeItem(at: old) }
                self.vstPreviewFile = url
                self.playAudio(path: url.path)
                if resumeAt > 0 { self.audioEngine.seek(to: resumeAt) }
                self.pluginStatus = "Previewing \(plugin.name). Change a value to update."
            case .failure(let err):
                self.pluginStatus = err.localizedDescription
            }
        }
    }

    /// VST3 save: ask for name + format, render, then encode with the source track's tags.
    public func saveVSTToFile() {
        guard let track = selectedTrack, let plugin = loadedPlugin else { return }
        let src = URL(fileURLWithPath: track.output_file)
        let baseName = src.deletingPathExtension().lastPathComponent
            + "_" + plugin.name.replacingOccurrences(of: " ", with: "")
        let initial = AudioFormat(rawValue: src.pathExtension.lowercased()) ?? outputFormat
        let panel = NSSavePanel()
        panel.title = "Save audio with \(plugin.name) applied"
        panel.directoryURL = src.deletingLastPathComponent()
        let picker = SaveFormatPicker(panel: panel, baseName: baseName, initial: initial)
        panel.accessoryView = picker.view
        guard panel.runModal() == .OK, let chosen = panel.url else { return }
        let format = picker.selected
        let out = chosen.deletingPathExtension().appendingPathExtension(format.rawValue)
        let tmp = FileManager.default.temporaryDirectory
            .appendingPathComponent("musicstudio_fx_\(UUID().uuidString).wav")
        pluginStatus = "Saving \(out.lastPathComponent)…"
        renderVST(to: tmp) { [weak self] result in
            guard let self else { return }
            switch result {
            case .success(let url):
                self.pluginBusy = true
                self.encodeRender(tmpWav: url, to: out, format: format, tagsFrom: src)
            case .failure(let err):
                self.pluginStatus = "Save failed: \(err.localizedDescription)"
            }
        }
    }

    /// Render the selected track through the loaded VST3 (pedalboard) at the current values.
    private func renderVST(to outURL: URL, completion: @escaping (Result<URL, Error>) -> Void) {
        guard let plugin = loadedPlugin, let track = selectedTrack else { return }
        pluginBusy = true
        let py = pythonBin, env = engineEnvironment
        var args = [studioScript, "effect", track.output_file, "--plugin", plugin.renderPath, "--output", outURL.path]
        // Send every control the user moved, as normalized positions (same scale as the AU).
        let defaults = Dictionary(uniqueKeysWithValues: plugin.parameters.map { ($0.name, $0.raw) })
        for p in pluginParameters where abs(p.raw - (defaults[p.name] ?? -1)) > 1e-6 {
            args += ["--raw", "\(p.name)=\(p.raw)"]
        }
        DispatchQueue.global(qos: .userInitiated).async { [weak self] in
            let output = EngineProcess.run(python: py, arguments: args, environment: env).output
            var ok = false; var errMsg: String? = nil
            // Engine prints log lines then a final JSON object; take the last JSON line.
            for line in output.split(separator: "\n").reversed() {
                if let d = line.data(using: .utf8),
                   let obj = try? JSONSerialization.jsonObject(with: d) as? [String: Any] {
                    if obj["status"] as? String == "ok" { ok = true; break }
                    if let e = obj["error"] as? String { errMsg = e; break }
                }
            }
            DispatchQueue.main.async {
                guard let self else { return }
                self.pluginBusy = false
                if ok {
                    completion(.success(outURL))
                } else {
                    completion(.failure(NSError(domain: "VST3", code: -1, userInfo: [
                        NSLocalizedDescriptionKey: errMsg ?? "Processing failed."])))
                }
            }
        }
    }

    // MARK: - Live AU hosting / parameter changes

    /// Insert a .component Audio Unit as a live node on the playback graph and start
    /// playing the selected track through it (real-time preview).
    private func activateLiveAU(path: String, name: String) {
        guard let desc = AudioUnitHost.description(forPath: path) else {
            fallBackToOffline(name: name, reason: "couldn't read its Audio Unit info")
            return
        }
        liveAUDescription = desc
        // Ensure the track is playing so the inserted node is immediately audible.
        if let track = selectedTrack, currentPlayingFile != track.output_file {
            playAudio(path: track.output_file)
        }
        pluginStatus = "Starting live preview through \(name)…"
        audioEngine.insertAudioUnit(description: desc) { [weak self] result in
            guard let self else { return }
            switch result {
            case .success:
                self.pluginLiveActive = true
                self.effectBypassed = false
                self.bindLiveAUParameters()
                self.audioEngine.observeEffectParameters { [weak self] address, value in
                    self?.liveParameterDidChange(address: address, value: value)
                }
                // Open the plugin's own interface; its knobs drive this same live node, so
                // the audio still runs through the app and Save captures the result.
                if let au = self.audioEngine.currentEffect {
                    self.auWindow.show(for: au, title: name, alertIfNoEditor: false)
                }
                self.pluginStatus = "Live: \(name). Use its window or the controls here; changes are heard instantly."
            case .failure(let err):
                self.liveAUDescription = nil
                self.fallBackToOffline(name: name, reason: err.localizedDescription)
            }
        }
    }

    /// Attach each control row to the live AU parameter it drives. Rows are matched by name
    /// to the plugin's VST3 descriptions; AU-only parameters get raw rows.
    private func bindLiveAUParameters() {
        let au = audioEngine.effectParameters()
        guard !au.isEmpty else { return }
        var used = Set<UInt64>()
        var match: [Int: Int] = [:]   // row index -> AU index
        let rowKeys = pluginParameters.map { VSTParameter.matchKey($0.name) }
        let auKeys = au.map { (VSTParameter.matchKey($0.name), VSTParameter.matchKey($0.identifier)) }
        // Pass 1: exact name ("delay_ms" ~ "Delay_Ms"). Pass 2: AU name starts the VST3 name
        // ("amount_wider" ~ "Amount", "lowbypass_frequency" ~ "LowBypass").
        for exact in [true, false] {
            for (i, key) in rowKeys.enumerated() where match[i] == nil {
                if let j = au.indices.first(where: { j in
                    guard !used.contains(au[j].address) else { return false }
                    let (n, id) = auKeys[j]
                    if exact { return n == key || id == key }
                    return n.count >= 3 && key.hasPrefix(n)
                }) {
                    match[i] = j
                    used.insert(au[j].address)
                }
            }
        }
        var rows: [VSTParameter] = []
        for (i, var row) in pluginParameters.enumerated() {
            guard let j = match[i] else { continue }   // VST3-only control (e.g. host bypass)
            let ap = au[j]
            row.auAddress = ap.address
            row.auMin = ap.min; row.auMax = ap.max
            row.label = VSTParameter.prettyName(ap.name)   // "LowCut" -> "Low Cut"
            row.raw = row.normalized(fromAU: ap.value)
            rows.append(row)
        }
        for ap in au where !used.contains(ap.address) {
            var row = VSTParameter(name: ap.name, label: VSTParameter.prettyName(ap.name), raw: 0,
                                   isHidden: VSTParameter.looksHidden(ap.name), auAddress: ap.address,
                                   auMin: ap.min, auMax: ap.max)
            row.raw = row.normalized(fromAU: ap.value)
            rows.append(row)
        }
        pluginParameters = rows
    }

    /// A parameter changed inside the plugin (its own window); mirror it in our controls.
    private func liveParameterDidChange(address: UInt64, value: Double) {
        guard let i = pluginParameters.firstIndex(where: { $0.auAddress == address }) else { return }
        let norm = pluginParameters[i].normalized(fromAU: value)
        if abs(pluginParameters[i].raw - norm) > 1e-6 { pluginParameters[i].raw = norm }
    }

    /// Live hosting isn't possible; keep the plugin usable through offline re-render
    /// (pedalboard can load the same plugin) so preview and Save still work.
    private func fallBackToOffline(name: String, reason: String) {
        pluginLiveActive = false
        pluginEngineMode = .offline
        pluginStatus = "Couldn't run \(name) live (\(reason)). Using offline preview instead."
    }

    /// A control in the inspector changed. Live AU: set that parameter now. Offline: re-render.
    public func pluginParameterChanged(_ name: String) {
        switch pluginEngineMode {
        case .realtimeAU:
            guard let p = pluginParameters.first(where: { $0.name == name }),
                  let addr = p.auAddress else { return }
            audioEngine.setEffectParameter(address: addr, value: p.auValue)
        case .offline:
            scheduleVSTRerender()
        case .none:
            break
        }
    }

    /// Open (or bring forward) the AU's own interface.
    public func showPluginWindow() {
        guard let au = audioEngine.currentEffect, let plugin = loadedPlugin else { return }
        auWindow.show(for: au, title: plugin.name, alertIfNoEditor: true)
    }

    /// Debounced background re-render for VST3 (near-real-time preview).
    private func scheduleVSTRerender() {
        vstRerenderWork?.cancel()
        let work = DispatchWorkItem { [weak self] in
            self?.applyPluginToSelectedTrack()
        }
        vstRerenderWork = work
        DispatchQueue.main.asyncAfter(deadline: .now() + 0.6, execute: work)
    }

    /// Tear down any loaded plugin and return to dry playback.
    public func clearPlugin() {
        vstRerenderWork?.cancel()
        audioEngine.removeEffect()
        auWindow.close()
        loadedPlugin = nil
        pluginParameters = []
        pluginEngineMode = .none
        pluginLiveActive = false
        liveAUDescription = nil
        if let tmp = vstPreviewFile { try? FileManager.default.removeItem(at: tmp) }
        vstPreviewFile = nil
        pluginStatus = ""
    }

    /// Save the selected track processed through the live AU at the current control values.
    /// The save dialog offers WAV/MP3/M4A/FLAC; non-WAV formats are encoded by the engine's
    /// converter, which also carries over the original track's tags.
    public func saveAUToFile() {
        guard let desc = liveAUDescription, let track = selectedTrack,
              let plugin = loadedPlugin else { return }
        let src = URL(fileURLWithPath: track.output_file)
        let baseName = src.deletingPathExtension().lastPathComponent
            + "_" + plugin.name.replacingOccurrences(of: " ", with: "")

        // Default to the source track's format so a saved MP3 stays an MP3.
        let initial = AudioFormat(rawValue: src.pathExtension.lowercased()) ?? outputFormat
        let panel = NSSavePanel()
        panel.title = "Save audio with \(plugin.name) applied"
        panel.directoryURL = src.deletingLastPathComponent()
        let picker = SaveFormatPicker(panel: panel, baseName: baseName, initial: initial)
        panel.accessoryView = picker.view
        guard panel.runModal() == .OK, let chosen = panel.url else { return }
        let format = picker.selected
        let out = chosen.deletingPathExtension().appendingPathExtension(format.rawValue)

        // Read from the live node so edits made in the plugin's own window are captured too.
        var params: [UInt64: Double] = [:]
        for ap in audioEngine.effectParameters() {
            params[ap.address] = ap.value
        }
        let tmpWav = FileManager.default.temporaryDirectory
            .appendingPathComponent("musicstudio_fx_\(UUID().uuidString).wav")
        pluginBusy = true
        pluginStatus = "Saving \(out.lastPathComponent)…"
        AudioEngine.renderOffline(inputPath: src.path, outputPath: tmpWav.path,
                                  description: desc, parameters: params) { [weak self] result in
            guard let self else { return }
            switch result {
            case .failure(let err):
                self.pluginBusy = false
                self.pluginStatus = "Save failed: \(err.localizedDescription)"
                try? FileManager.default.removeItem(at: tmpWav)
            case .success:
                self.encodeRender(tmpWav: tmpWav, to: out, format: format, tagsFrom: src)
            }
        }
    }

    /// Encode a rendered temp WAV into the chosen format (tags copied from the source),
    /// then reveal the file. Runs the engine's `convert` off the main thread.
    private func encodeRender(tmpWav: URL, to out: URL, format: AudioFormat, tagsFrom src: URL) {
        let py = pythonBin, script = studioScript, env = engineEnvironment
        DispatchQueue.global(qos: .userInitiated).async { [weak self] in
            let result = EngineProcess.run(python: py, arguments: [script, "convert", tmpWav.path, format.rawValue,
                                                                   "--output", out.path, "--tags-from", src.path],
                                           environment: env)
            var errMsg: String? = nil
            for line in result.output.split(separator: "\n").reversed() {
                if let d = line.data(using: .utf8),
                   let obj = try? JSONSerialization.jsonObject(with: d) as? [String: Any],
                   obj["event"] == nil {
                    errMsg = obj["error"] as? String
                    break
                }
            }
            if result.status == -1 { errMsg = result.output }
            if result.status != 0 && errMsg == nil { errMsg = "Encoding failed." }
            try? FileManager.default.removeItem(at: tmpWav)
            DispatchQueue.main.async {
                guard let self else { return }
                self.pluginBusy = false
                if let errMsg {
                    self.pluginStatus = "Save failed: \(errMsg)"
                } else {
                    self.pluginOutputFile = out.path
                    self.pluginStatus = "Saved \(out.lastPathComponent)"
                    NSWorkspace.shared.activateFileViewerSelecting([out])
                }
            }
        }
    }

    public func beginSeek() {
        isSeeking = true
    }

    /// Commit one seek on slider release. The engine owns the playhead, so seeking the
    /// local graph moves the tapped PCM too. While casting we also flush the receiver's
    /// queued audio and restart its session so it doesn't keep playing stale buffered
    /// samples from the old position. Latest-request-wins via a monotonically bumped
    /// token so a second seek during a restart supersedes the first.
    public func endSeek(to time: Double) {
        isSeeking = false
        audioEngine.seek(to: time)
        audioProgress = time
        guard isCasting else { return }
        seekToken &+= 1
        let token = seekToken
        let t0 = Date()
        netAudio.seek(to: time) { [weak self] in
            guard let self, token == self.seekToken else { return }  // superseded
            let ms = Int(Date().timeIntervalSince(t0) * 1000)
            self.appendLog(component: .netaudio, level: .info,
                message: "Seek committed; receiver stream flushed/restarted",
                detail: "restart \(ms) ms (command round-trip; not measured to speaker output)")
        }
    }

    private var seekToken: Int = 0

    private func startPlaybackTimer() {
        playbackTimer?.invalidate()
        playbackTimer = Timer.scheduledTimer(withTimeInterval: 0.1, repeats: true) { [weak self] _ in
            DispatchQueue.main.async {
                guard let self = self, self.currentPlayingFile != nil else { return }
                if !self.isSeeking {
                    self.audioProgress = self.audioEngine.currentTime
                    if !self.audioEngine.isPlaying
                        && self.audioEngine.currentTime >= self.audioEngine.durationSeconds - 0.2 {
                        self.isPlayingAudio = false
                    }
                }
            }
        }
    }

    // MARK: - Sleep Management (IOKit Power Management)
    private func preventSleep(reason: String) {
        if sleepAssertionId == 0 {
            let res = IOPMAssertionCreateWithName(
                kIOPMAssertionTypePreventUserIdleSystemSleep as CFString,
                IOPMAssertionLevel(kIOPMAssertionLevelOn),
                reason as CFString,
                &sleepAssertionId
            )
            if res == kIOReturnSuccess {
                appendLog(component: .power, level: .info, message: "System sleep prevented while generating", detail: "assertion_id=\(sleepAssertionId) reason='\(reason)'")
            }
        }
    }

    private func allowSleep() {
        if sleepAssertionId != 0 {
            IOPMAssertionRelease(sleepAssertionId)
            appendLog(component: .power, level: .info, message: "System sleep re-enabled", detail: "released_assertion_id=\(sleepAssertionId)")
            sleepAssertionId = 0
        }
    }
}
