import Foundation

// MARK: - User rating: 0.0-10.0 in steps of 0.1 (SQL CHECK from migration v16; MP3: ID3 POPM)
public enum UserRating {
    public static let range: ClosedRange<Double> = 0...10
    public static func isValid(_ v: Double) -> Bool {
        v.isFinite && range.contains(v) && abs(v * 10 - (v * 10).rounded()) < 1e-6
    }
}

// MARK: - CoT Mode for YuE2
public enum CoTMode: String, CaseIterable, Identifiable, Codable, Sendable {
    case full = "full"
    case melody = "melody"
    case off = "off"

    public var id: String { rawValue }

    public var displayName: String {
        switch self {
        case .full:
            return "Full (Chords + Melody)"
        case .melody:
            return "Melody Only"
        case .off:
            return "Off (Direct Codec)"
        }
    }

    public var description: String {
        switch self {
        case .full:
            return "Generates complete symbolic ABC musical score with chord progressions."
        case .melody:
            return "Outlines primary melodic line without harmonic chord annotations."
        case .off:
            return "Skips symbolic planning stage and directly generates acoustic codec frames."
        }
    }
}

// MARK: - Audio Formats
public enum AudioFormat: String, CaseIterable, Identifiable, Codable, Sendable {
    case wav = "wav"
    case mp3 = "mp3"
    case m4a = "m4a"
    case flac = "flac"

    public var id: String { rawValue }

    public var displayName: String {
        switch self {
        case .wav: return "WAV (Uncompressed)"
        case .mp3: return "MP3 (320 kbps)"
        case .m4a: return "M4A (AAC 256 kbps)"
        case .flac: return "FLAC (Lossless)"
        }
    }
}

// MARK: - Structured Logging Models (FR-001)
public enum LogComponent: String, CaseIterable, Codable, Sendable {
    // Orchestration
    case app, ui, queue, worker, power, setup, hf
    // Generation pipeline
    case model, tokenizer, ar, nar, flow, vae, cot
    // Post-processing
    case loudness, convert, tags, stems, sfx, eq, eval
    // Data
    case db, search, embed, template, lyrics, abc, fs
    // Network audio output / casting
    case netaudio
    // Plugins (SongBench, cover art)
    case plugin

    public var displayName: String {
        rawValue.uppercased()
    }

    public static func fromString(_ str: String) -> LogComponent {
        let lower = str.lowercased().trimmingCharacters(in: .whitespacesAndNewlines)
        return LogComponent(rawValue: lower) ?? .app
    }
}

public enum LogLevel: Int, Comparable, Codable, Sendable {
    case trace = 0, debug, info, warn, error

    public static func < (lhs: LogLevel, rhs: LogLevel) -> Bool {
        lhs.rawValue < rhs.rawValue
    }

    public var displayName: String {
        switch self {
        case .trace: return "trace"
        case .debug: return "debug"
        case .info: return "info"
        case .warn: return "warn"
        case .error: return "error"
        }
    }

    public static func fromString(_ str: String) -> LogLevel {
        switch str.lowercased().trimmingCharacters(in: .whitespacesAndNewlines) {
        case "trace": return .trace
        case "debug": return .debug
        case "warn", "warning": return .warn
        case "error", "err": return .error
        default: return .info
        }
    }
}

public struct LogEntry: Identifiable, Sendable {
    public let id: UUID
    public let at: Date
    public let component: LogComponent
    public let level: LogLevel
    public let message: String
    public let detail: String

    public init(id: UUID = UUID(), at: Date = Date(), component: LogComponent, level: LogLevel = .info, message: String, detail: String = "") {
        self.id = id
        self.at = at
        self.component = component
        self.level = level
        self.message = message
        self.detail = detail
    }

    private static let timeFormatter: DateFormatter = {
        let f = DateFormatter()
        f.dateFormat = "HH:mm:ss.SSS"
        return f
    }()

    public var formattedTimestamp: String {
        Self.timeFormatter.string(from: at)
    }

    public var plain: String {
        let compPadded = component.displayName.padding(toLength: 9, withPad: " ", startingAt: 0)
        let lvlPadded = level.displayName.padding(toLength: 5, withPad: " ", startingAt: 0)
        if detail.isEmpty {
            return "\(formattedTimestamp)  \(compPadded)  \(lvlPadded)  \(message)"
        } else {
            return "\(formattedTimestamp)  \(compPadded)  \(lvlPadded)  \(message)          \(detail)"
        }
    }
}

// MARK: - Prompt & Style Catalog
public struct PromptTemplate: Identifiable, Codable, Hashable, Sendable {
    public var id: String
    public var title: String
    public var genre: String
    public var subgenre: String
    public var source: String
    public var format: String
    public var bpm: Int?
    public var key: String?
    public var scale: String?
    public var vocal: String
    public var time_signature: String = "4/4"
    public var vocal_register: String? = nil
    public var mood_arc: String? = nil
    public var core_palette: String? = nil
    public var language: String = "english"
    public var moods: [String]
    public var instruments: [String]
    public var tags: [String]
    public var caption: String
    public var caption_flat: String
    public var key_elements: [String]
    public var variations: [String]
    public var pro_tip: String
    public var is_user: Bool = false
    public var is_favorite: Bool = false
    public var created_at: Double = 0
    public var updated_at: Double = 0
    public var model_family: String? = nil
    public var model_id: String? = nil
    public var generation_id: Int? = nil
    public var duration: Double? = nil
    public var model_params: String? = nil
    public var instrumental: Bool = false
    public var lyric_structure: String = ""

    public init(
        id: String,
        title: String,
        genre: String = "",
        subgenre: String = "",
        source: String = "",
        format: String = "structured",
        bpm: Int? = nil,
        key: String? = nil,
        scale: String? = nil,
        vocal: String = "",
        time_signature: String = "4/4",
        vocal_register: String? = nil,
        mood_arc: String? = nil,
        core_palette: String? = nil,
        language: String = "english",
        moods: [String] = [],
        instruments: [String] = [],
        tags: [String] = [],
        caption: String = "",
        caption_flat: String = "",
        key_elements: [String] = [],
        variations: [String] = [],
        pro_tip: String = "",
        is_user: Bool = false,
        is_favorite: Bool = false,
        created_at: Double = 0,
        updated_at: Double = 0,
        model_family: String? = nil,
        model_id: String? = nil,
        generation_id: Int? = nil,
        duration: Double? = nil,
        model_params: String? = nil,
        instrumental: Bool = false,
        lyric_structure: String = ""
    ) {
        self.id = id
        self.title = title
        self.genre = genre
        self.subgenre = subgenre
        self.source = source
        self.format = format
        self.bpm = bpm
        self.key = key
        self.scale = scale
        self.vocal = vocal
        self.time_signature = time_signature
        self.vocal_register = vocal_register
        self.mood_arc = mood_arc
        self.core_palette = core_palette
        self.language = language
        self.moods = moods
        self.instruments = instruments
        self.tags = tags
        self.caption = caption
        self.caption_flat = caption_flat
        self.key_elements = key_elements
        self.variations = variations
        self.pro_tip = pro_tip
        self.is_user = is_user
        self.is_favorite = is_favorite
        self.created_at = created_at
        self.updated_at = updated_at
        self.model_family = model_family
        self.model_id = model_id
        self.generation_id = generation_id
        self.duration = duration
        self.model_params = model_params
        self.instrumental = instrumental
        self.lyric_structure = lyric_structure
    }

    /// Individual lyric segment tags (e.g. `["[Intro]", "[Verse 1]", "[Chorus]", ...]`).
    public var lyricSegments: [String] {
        lyric_structure
            .components(separatedBy: .newlines)
            .map { $0.trimmingCharacters(in: .whitespaces) }
            .filter { $0.hasPrefix("[") && $0.hasSuffix("]") }
    }

    /// Short section names without brackets or cues, e.g. `["Intro", "Verse 1", "Chorus", "Outro"]`.
    public var lyricSegmentShortNames: [String] {
        lyricSegments.map { raw in
            let inner = String(raw.dropFirst().dropLast()).trimmingCharacters(in: .whitespaces)
            if let dash = inner.range(of: " - ") {
                return String(inner[..<dash.lowerBound]).trimmingCharacters(in: .whitespaces)
            }
            return inner
        }
    }

    public var isGenerated: Bool {
        source.caseInsensitiveCompare("Generated") == .orderedSame || generation_id != nil
    }

    public var isCurated: Bool {
        !is_user && !isGenerated
    }

    public var normalizedModelFamily: String? {
        let trimmed = (model_family ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
        return trimmed.isEmpty ? nil : trimmed
    }

    public var isUniversal: Bool { normalizedModelFamily == nil }

    public var isInstrumentalTemplate: Bool {
        instrumental || vocal.trimmingCharacters(in: .whitespacesAndNewlines).lowercased() == "instrumental"
    }

    public var modelFamily: ModelFamily? {
        normalizedModelFamily.map(ModelFamily.init(rawValue:))
    }

    public var shortModelBadge: String {
        guard let fam = normalizedModelFamily else { return "Universal" }
        switch fam {
        case "acemusic": return "ACE Flash"
        case "minimax_music3": return "MiniMax 3"
        case "yue2": return "YuE2"
        default: return ModelFamily(rawValue: fam).displayName
        }
    }

    public var keyScaleDisplay: String? {
        guard let k = key?.trimmingCharacters(in: .whitespaces), !k.isEmpty else { return nil }
        if let s = scale?.trimmingCharacters(in: .whitespaces), !s.isEmpty {
            return "\(k) \(s)"
        }
        return k
    }

    public var createdDate: Date? {
        created_at > 0 ? Date(timeIntervalSince1970: created_at) : nil
    }

    public var parsedModelParams: [String: Any] {
        guard let raw = model_params, !raw.isEmpty,
              let data = raw.data(using: .utf8),
              let obj = try? JSONSerialization.jsonObject(with: data) as? [String: Any]
        else { return [:] }
        return obj
    }

    private static let exactDateFormatter: DateFormatter = {
        let f = DateFormatter()
        f.dateFormat = "yyyy-MM-dd HH:mm"
        return f
    }()

    private static let sameYearDateFormatter: DateFormatter = {
        let f = DateFormatter()
        f.dateFormat = "MMM d"
        return f
    }()

    private static let otherYearDateFormatter: DateFormatter = {
        let f = DateFormatter()
        f.dateFormat = "MMM d, yyyy"
        return f
    }()

    public var exactCreatedText: String {
        if isCurated && created_at <= 0 { return "Built-in starter template" }
        guard let date = createdDate else { return isCurated ? "Built-in starter template" : "—" }
        return Self.exactDateFormatter.string(from: date)
    }

    public var compactCreatedText: String {
        if isCurated && created_at <= 0 { return "Built-in" }
        guard let date = createdDate else { return isCurated ? "Built-in" : "—" }
        let now = Date()
        let delta = now.timeIntervalSince(date)
        if delta >= 0 && delta < 60 { return "Just now" }
        if delta >= 0 && delta < 3600 { return "\(Int(delta / 60))m ago" }
        if delta >= 0 && delta < 86400 { return "\(Int(delta / 3600))h ago" }
        let cal = Calendar.current
        if cal.isDateInYesterday(date) { return "Yesterday" }
        if cal.component(.year, from: date) == cal.component(.year, from: now) {
            return Self.sameYearDateFormatter.string(from: date)
        }
        return Self.otherYearDateFormatter.string(from: date)
    }
}

public struct Keyword: Codable, Hashable, Identifiable {
    public var term: String
    public var count: Int
    public var kind: String
    public var id: String { term }

    public init(term: String, count: Int, kind: String) {
        self.term = term
        self.count = count
        self.kind = kind
    }
}

// MARK: - Lyrics Library Model (FR-006)
public struct LyricSet: Identifiable, Codable, Hashable, Sendable {
    public var id: Int
    public var title: String
    public var structure: String
    public var body: String
    public var language: String
    public var genre_affinity: String
    public var is_user: Bool

    public init(id: Int, title: String, structure: String, body: String, language: String = "english", genre_affinity: String = "", is_user: Bool = false) {
        self.id = id
        self.title = title
        self.structure = structure
        self.body = body
        self.language = language
        self.genre_affinity = genre_affinity
        self.is_user = is_user
    }
}

public struct SongwriterSongSummary: Codable, Identifiable, Hashable {
    public let id: String
    public let revision: Int
    public let title: String
    public let summary: String
    public let genre: String
    public let subgenre: String
    public let language: String
    public let instrumental: Bool
    public let duration_hint_sec: Double?
    public let bpm: Int?
    public let key: String?
    public let scale: String?
    public let time_signature: String?
    public let has_abc: Bool?
    public var created_at: String?
    public let updated_at: String
    public var take_id: String?
    public var take_group: String?
    public var take_number: Int?
    public var take_count: Int?
    public var moods: [String]?
    public var instruments: [String]?
    public var vocal: String?

    public var uniqueId: String {
        take_id ?? "\(id):\(revision)"
    }

    public var takeGroup: String { take_group ?? id }
    public var takeCount: Int { max(1, take_count ?? 1) }
    public var takeNumber: Int { max(1, take_number ?? 1) }

    enum CodingKeys: String, CodingKey {
        case id, song_id, revision, title, summary, brief, genre, subgenre
        case language, instrumental, duration_hint_sec, bpm, key, scale
        case time_signature, has_abc, created_at, updated_at
        case take_id, take_group, take_number, take_count, moods, instruments, vocal
    }

    public init(from decoder: Decoder) throws {
        let container = try decoder.container(keyedBy: CodingKeys.self)
        self.id = (try? container.decode(String.self, forKey: .song_id))
            ?? (try? container.decode(String.self, forKey: .id))
            ?? ""
        self.revision = (try? container.decode(Int.self, forKey: .revision)) ?? 1
        self.title = (try? container.decode(String.self, forKey: .title)) ?? "Untitled Song"
        self.summary = (try? container.decode(String.self, forKey: .brief))
            ?? (try? container.decode(String.self, forKey: .summary))
            ?? ""
        self.genre = (try? container.decode(String.self, forKey: .genre)) ?? ""
        self.subgenre = (try? container.decode(String.self, forKey: .subgenre)) ?? ""
        self.language = (try? container.decode(String.self, forKey: .language)) ?? "English"
        self.instrumental = (try? container.decode(Bool.self, forKey: .instrumental)) ?? false
        self.duration_hint_sec = try? container.decode(Double.self, forKey: .duration_hint_sec)
        self.bpm = try? container.decode(Int.self, forKey: .bpm)
        self.key = try? container.decode(String.self, forKey: .key)
        self.scale = try? container.decode(String.self, forKey: .scale)
        self.time_signature = (try? container.decode(String.self, forKey: .time_signature)) ?? "4/4"
        self.has_abc = try? container.decode(Bool.self, forKey: .has_abc)
        self.created_at = try? container.decode(String.self, forKey: .created_at)
        self.updated_at = (try? container.decode(String.self, forKey: .updated_at)) ?? ""
        self.take_id = try? container.decode(String.self, forKey: .take_id)
        self.take_group = try? container.decode(String.self, forKey: .take_group)
        self.take_number = try? container.decode(Int.self, forKey: .take_number)
        self.take_count = try? container.decode(Int.self, forKey: .take_count)
        self.moods = try? container.decode([String].self, forKey: .moods)
        self.instruments = try? container.decode([String].self, forKey: .instruments)
        self.vocal = try? container.decode(String.self, forKey: .vocal)
    }

    public func encode(to encoder: Encoder) throws {
        var container = encoder.container(keyedBy: CodingKeys.self)
        try container.encode(id, forKey: .id)
        try container.encode(revision, forKey: .revision)
        try container.encode(title, forKey: .title)
        try container.encode(summary, forKey: .summary)
        try container.encode(genre, forKey: .genre)
        try container.encode(subgenre, forKey: .subgenre)
        try container.encode(language, forKey: .language)
        try container.encode(instrumental, forKey: .instrumental)
        try container.encodeIfPresent(duration_hint_sec, forKey: .duration_hint_sec)
        try container.encodeIfPresent(bpm, forKey: .bpm)
        try container.encodeIfPresent(key, forKey: .key)
        try container.encodeIfPresent(scale, forKey: .scale)
        try container.encode(time_signature, forKey: .time_signature)
        try container.encodeIfPresent(has_abc, forKey: .has_abc)
        try container.encodeIfPresent(created_at, forKey: .created_at)
        try container.encode(updated_at, forKey: .updated_at)
        try container.encodeIfPresent(take_id, forKey: .take_id)
        try container.encodeIfPresent(take_group, forKey: .take_group)
        try container.encodeIfPresent(take_number, forKey: .take_number)
        try container.encodeIfPresent(take_count, forKey: .take_count)
        try container.encodeIfPresent(moods, forKey: .moods)
        try container.encodeIfPresent(instruments, forKey: .instruments)
        try container.encodeIfPresent(vocal, forKey: .vocal)
    }
}
public struct SongwriterSongList: Codable {
    public let songs: [SongwriterSongSummary]
    public let next_cursor: String?
}

/// Where a Songwriter take stands in this MusicStudio library.
public enum SongwriterTakeStatus: Hashable, Sendable {
    /// No local render of this take exists.
    case notGenerated
    /// Rendered at an earlier revision; the current revision has not been rendered.
    case changed
    /// A queued or running job will render it.
    case queued
    /// The current revision has a local render.
    case generated
}

/// Songwriter takes this library has rendered or queued, read from the local database.
public struct SongwriterLocalState: Equatable, Sendable {
    /// Song id -> revisions with a local render (-1 when the revision was not recorded).
    public var generated: [String: Set<Int>] = [:]
    /// "songId:revision" keys of queued or running jobs.
    public var queued: Set<String> = []

    public init() {}

    public func status(of songId: String, revision: Int) -> SongwriterTakeStatus {
        if queued.contains("\(songId):\(revision)") { return .queued }
        guard let revisions = generated[songId] else { return .notGenerated }
        return revisions.contains(revision) || revisions.contains(-1) ? .generated : .changed
    }
}

public struct SongwriterCreative: Codable, Hashable {
    public let caption: String
    public let lyrics: String
    public let instrumental: Bool
    public let language: String?
    public let genre: String?
    public let subgenre: String?
    public let moods: [String]?
    public let instruments: [String]?
    public let bpm: Int?
    public let key: String?
    public let scale: String?
    public let time_signature: String?
    public let vocal_style: String?
    public let duration_hint_sec: Double?
}

public struct SongwriterModelInput: Codable, Hashable {
    public let caption: String?
    public let style: String?
    public let lyrics: String?
    public let abc_score: String?
}

public struct SongwriterSongDetail: Codable, Hashable {
    public let id: String
    public let revision: Int
    public let title: String
    public let summary: String
    public let status: String
    public let creative: SongwriterCreative?
    public let model_inputs: [String: SongwriterModelInput]?
    public let created_at: String?
    public let updated_at: String
    // v6 flat fields
    public let lyrics: String?
    public let abc_score: String?
    public let engine_prompts: [String: String]?
    public let instrumental: Bool?
    public let duration_hint_sec: Double?
    public let bpm: Int?
    public let key: String?
    public let scale: String?
    public let genre: String?
    public let subgenre: String?
    public let moods: [String]?
    public let instruments: [String]?
    public let vocal: String?

    public var resolvedId: String { id }
    public var resolvedTitle: String { title }
    /// This engine's prompt: its `engine_prompts` entry (then any fallback key the engine names),
    /// else its legacy `model_inputs` entry (a style line for tagline engines, a caption otherwise),
    /// else the song's caption.
    func resolvedPrompt(for spec: EngineSpec?) -> String {
        let keys = spec?.songwriterKeys ?? [""]
        if let prompt = keys.lazy.compactMap({ self.engine_prompts?[$0] }).first(where: { !$0.isEmpty }) {
            return prompt
        }
        let key = spec?.songwriterKey ?? ""
        let input = model_inputs?[key]
        let legacy = spec?.usesTagline == true ? (input?.style ?? input?.caption) : (input?.caption ?? input?.style)
        return legacy ?? creative?.caption ?? ""
    }
    /// Legacy per-engine inputs in key order, so results never depend on dictionary order.
    private var legacyInputs: [SongwriterModelInput] {
        (model_inputs ?? [:]).sorted { $0.key < $1.key }.map(\.value)
    }
    /// The song's lyrics: the flat field, else this engine's legacy entry, else any entry.
    func resolvedLyrics(for spec: EngineSpec?) -> String {
        lyrics ?? model_inputs?[spec?.songwriterKey ?? ""]?.lyrics
            ?? legacyInputs.compactMap(\.lyrics).first ?? creative?.lyrics ?? ""
    }
    public var resolvedAbcScore: String {
        abc_score ?? legacyInputs.compactMap(\.abc_score).first ?? ""
    }
    public var resolvedInstrumental: Bool {
        instrumental ?? creative?.instrumental ?? false
    }
    /// Genre and subgenre as Songwriter sent them (v6 flat fields, else legacy `creative`).
    public var resolvedGenre: String { Self.firstText(genre, creative?.genre) }
    public var resolvedSubgenre: String { Self.firstText(subgenre, creative?.subgenre) }
    private static func firstText(_ values: String?...) -> String {
        values.compactMap { $0?.trimmingCharacters(in: .whitespaces) }.first { !$0.isEmpty } ?? ""
    }
    public var resolvedDurationSec: Double? {
        duration_hint_sec ?? creative?.duration_hint_sec
    }

    enum CodingKeys: String, CodingKey {
        case id, song_id, revision, title, summary, brief, status
        case creative, model_inputs, created_at, updated_at
        case lyrics, abc_score, engine_prompts, instrumental, duration_hint_sec
        case bpm, key, scale, genre, subgenre, moods, instruments, vocal
    }

    public init(from decoder: Decoder) throws {
        let container = try decoder.container(keyedBy: CodingKeys.self)
        self.id = (try? container.decode(String.self, forKey: .song_id))
            ?? (try? container.decode(String.self, forKey: .id))
            ?? ""
        self.revision = (try? container.decode(Int.self, forKey: .revision)) ?? 1
        self.title = (try? container.decode(String.self, forKey: .title)) ?? "Untitled Song"
        self.summary = (try? container.decode(String.self, forKey: .brief))
            ?? (try? container.decode(String.self, forKey: .summary))
            ?? ""
        self.status = (try? container.decode(String.self, forKey: .status)) ?? "ready"
        self.creative = try? container.decode(SongwriterCreative.self, forKey: .creative)
        self.model_inputs = try? container.decode([String: SongwriterModelInput].self, forKey: .model_inputs)
        self.created_at = try? container.decode(String.self, forKey: .created_at)
        self.updated_at = (try? container.decode(String.self, forKey: .updated_at)) ?? ""
        self.lyrics = try? container.decode(String.self, forKey: .lyrics)
        self.abc_score = try? container.decode(String.self, forKey: .abc_score)
        self.engine_prompts = try? container.decode([String: String].self, forKey: .engine_prompts)
        self.instrumental = try? container.decode(Bool.self, forKey: .instrumental)
        self.duration_hint_sec = try? container.decode(Double.self, forKey: .duration_hint_sec)
        self.bpm = try? container.decode(Int.self, forKey: .bpm)
        self.key = try? container.decode(String.self, forKey: .key)
        self.scale = try? container.decode(String.self, forKey: .scale)
        self.genre = try? container.decode(String.self, forKey: .genre)
        self.subgenre = try? container.decode(String.self, forKey: .subgenre)
        self.moods = try? container.decode([String].self, forKey: .moods)
        self.instruments = try? container.decode([String].self, forKey: .instruments)
        self.vocal = try? container.decode(String.self, forKey: .vocal)
    }

    public func encode(to encoder: Encoder) throws {
        var container = encoder.container(keyedBy: CodingKeys.self)
        try container.encode(id, forKey: .id)
        try container.encode(revision, forKey: .revision)
        try container.encode(title, forKey: .title)
        try container.encode(summary, forKey: .summary)
        try container.encode(status, forKey: .status)
        try container.encodeIfPresent(creative, forKey: .creative)
        try container.encodeIfPresent(model_inputs, forKey: .model_inputs)
        try container.encodeIfPresent(created_at, forKey: .created_at)
        try container.encode(updated_at, forKey: .updated_at)
        try container.encodeIfPresent(lyrics, forKey: .lyrics)
        try container.encodeIfPresent(abc_score, forKey: .abc_score)
        try container.encodeIfPresent(engine_prompts, forKey: .engine_prompts)
        try container.encodeIfPresent(instrumental, forKey: .instrumental)
        try container.encodeIfPresent(duration_hint_sec, forKey: .duration_hint_sec)
        try container.encodeIfPresent(bpm, forKey: .bpm)
        try container.encodeIfPresent(key, forKey: .key)
        try container.encodeIfPresent(scale, forKey: .scale)
        try container.encodeIfPresent(genre, forKey: .genre)
        try container.encodeIfPresent(subgenre, forKey: .subgenre)
        try container.encodeIfPresent(moods, forKey: .moods)
        try container.encodeIfPresent(instruments, forKey: .instruments)
        try container.encodeIfPresent(vocal, forKey: .vocal)
    }
}

public struct SongBenchEvaluation: Codable, Hashable, Sendable {
    public var generationId: Int
    public var status: String
    public var melody: Double?
    public var arrangement: Double?
    public var musicality: Double?
    public var vocal: Double?
    public var instrumental: Double?
    public var mixing: Double?
    public var structure: Double?
    public var overall: Double?
    public var device: String?
    public var evaluatorVersion: String
    public var elapsedSec: Double
    public var error: String?
    public var createdAt: Double
    public var updatedAt: Double
}

/// Flattened metadata read from a track's tags or the generations.analysis column.
/// Keys mirror read_audio_tags() output: top-level standard fields plus nested
/// gen/target/dsp/norm/sb groups. Stored as string pairs for display.
public struct TrackAnalysis: Codable, Hashable, Sendable {
    public var standard: [String: String]   // title, artist, bpm, key, duration_ms, ...
    public var gen: [String: String]        // seed, steps, guidance, model, ...
    public var target: [String: String]     // target_bpm, target_key
    public var dsp: [String: String]        // camelot, onset_rate_hz, mood_descriptor, ...
    public var norm: [String: String]       // lufs, lra_lu, pre_peak_db, ...
    public var sb: [String: String]         // score_overall, melody, ...

    public init(standard: [String: String] = [:], gen: [String: String] = [:],
                target: [String: String] = [:], dsp: [String: String] = [:],
                norm: [String: String] = [:], sb: [String: String] = [:]) {
        self.standard = standard; self.gen = gen; self.target = target
        self.dsp = dsp; self.norm = norm; self.sb = sb
    }

    /// Parse the JSON stored in generations.analysis (or `studio.py tags` output).
    public static func parse(_ json: String) -> TrackAnalysis? {
        guard let data = json.data(using: .utf8),
              let obj = try? JSONSerialization.jsonObject(with: data) as? [String: Any]
        else { return nil }
        let groupKeys: Set<String> = ["gen", "target", "dsp", "norm", "sb"]
        func strMap(_ any: Any?) -> [String: String] {
            guard let d = any as? [String: Any] else { return [:] }
            var out = [String: String]()
            for (k, v) in d {
                if v is [String: Any] { continue }
                out[k] = String(describing: v)
            }
            return out
        }
        var std = [String: String]()
        for (k, v) in obj where !groupKeys.contains(k) && !(v is [String: Any]) {
            // Multi-value tags (genre) arrive as arrays; show them as one list.
            std[k] = (v as? [Any]).map { $0.map { String(describing: $0) }.joined(separator: ", ") }
                ?? String(describing: v)
        }
        return TrackAnalysis(
            standard: std, gen: strMap(obj["gen"]), target: strMap(obj["target"]),
            dsp: strMap(obj["dsp"]), norm: strMap(obj["norm"]), sb: strMap(obj["sb"])
        )
    }

    public var isEmpty: Bool {
        standard.isEmpty && gen.isEmpty && target.isEmpty && dsp.isEmpty && norm.isEmpty && sb.isEmpty
    }
}

/// One position on a parameter's label table: normalized start (0...1) and its display text.
public struct ParamStep: Hashable, Sendable {
    public var start: Double
    public var label: String
}

/// One control of a loaded VST3/AU plugin.
///
/// Values are normalized 0...1, the scale both a plugin's VST3 and AU builds share, so the
/// same row can drive a live Audio Unit or a pedalboard (VST3) render. `steps` maps a
/// position to the plugin's own display text ("163 ms", "Gemini"), taken from its VST3
/// build when available.
public struct VSTParameter: Identifiable, Hashable, Sendable {
    public var id: String { name }
    /// Engine key used for `--raw name=value` renders (VST3 param name).
    public var name: String
    public var label: String
    public var raw: Double
    public var steps: [ParamStep]
    public var isChoice: Bool
    public var isHidden: Bool
    /// Live Audio Unit parameter this row drives, with its native range.
    public var auAddress: UInt64?
    public var auMin: Double = 0
    public var auMax: Double = 1

    public init(name: String, label: String, raw: Double, steps: [ParamStep] = [],
                isChoice: Bool = false, isHidden: Bool = false, auAddress: UInt64? = nil,
                auMin: Double = 0, auMax: Double = 1) {
        self.name = name; self.label = label; self.raw = raw; self.steps = steps
        self.isChoice = isChoice; self.isHidden = isHidden
        self.auAddress = auAddress; self.auMin = auMin; self.auMax = auMax
    }

    /// Index of the step covering a normalized value.
    public func stepIndex(for value: Double) -> Int? {
        guard !steps.isEmpty else { return nil }
        var lo = 0, hi = steps.count - 1, found = 0
        while lo <= hi {
            let mid = (lo + hi) / 2
            if steps[mid].start <= value + 1e-9 { found = mid; lo = mid + 1 } else { hi = mid - 1 }
        }
        return found
    }

    /// Display text for the current value: the plugin's label, or a rounded number.
    public var display: String {
        if let i = stepIndex(for: raw) { return steps[i].label }
        return String(format: "%.2f", raw)
    }

    /// Normalized value at the middle of step `i` (safe target when picking a choice).
    public func value(forStep i: Int) -> Double {
        let start = steps[i].start
        let end = i + 1 < steps.count ? steps[i + 1].start : 1.0
        return min(max((start + end) / 2, 0), 1)
    }

    /// Two-state choice labelled Off/On: shown as a switch.
    public var isSwitch: Bool {
        guard isChoice, steps.count == 2 else { return false }
        return steps[0].label.lowercased() == "off" && steps[1].label.lowercased() == "on"
    }

    /// Convert to / from the live Audio Unit's native range.
    public var auValue: Double { auMin + raw * (auMax - auMin) }
    public func normalized(fromAU v: Double) -> Double {
        auMax > auMin ? min(max((v - auMin) / (auMax - auMin), 0), 1) : 0
    }

    /// Placeholder controls some plugins expose (e.g. Reserved1-4).
    public static func looksHidden(_ name: String) -> Bool {
        name.range(of: #"^(reserved|unused|dummy|placeholder)[0-9]*$"#,
                   options: [.regularExpression, .caseInsensitive]) != nil
    }

    /// Loose key for matching an AU parameter to its VST3 counterpart ("Delay_Ms" ~ "delay_ms").
    public static func matchKey(_ s: String) -> String {
        s.lowercased().filter { $0.isLetter || $0.isNumber }
    }

    /// Readable control name: "delay_ms" -> "Delay ms", "LowCut" -> "Low Cut".
    public static func prettyName(_ s: String) -> String {
        var out = ""
        var prev: Character? = nil
        for c in s {
            if c == "_" || c == "-" { out.append(" "); prev = " "; continue }
            if let p = prev, c.isUppercase, p.isLowercase { out.append(" ") }
            out.append(c)
            prev = c
        }
        let words = out.split(separator: " ").map(String.init)
        guard let first = words.first else { return s }
        return ([first.prefix(1).uppercased() + first.dropFirst()] + words.dropFirst()).joined(separator: " ")
    }
}

/// A loaded external effect plugin and its parameters.
public struct VSTPlugin: Hashable, Sendable {
    /// File the user picked (.vst3 or .component).
    public var path: String
    /// File pedalboard renders with offline: the plugin's VST3 when one is installed.
    public var renderPath: String
    public var name: String
    public var manufacturer: String
    public var isEffect: Bool
    /// True when labels/units came from a VST3 build (real values, not raw 0..1).
    public var hasRealLabels: Bool
    public var parameters: [VSTParameter]

    public init(path: String, renderPath: String, name: String, manufacturer: String = "",
                isEffect: Bool = true, hasRealLabels: Bool = true, parameters: [VSTParameter] = []) {
        self.path = path; self.renderPath = renderPath; self.name = name
        self.manufacturer = manufacturer; self.isEffect = isEffect
        self.hasRealLabels = hasRealLabels; self.parameters = parameters
    }

    /// Parse `studio.py effect --list-params` JSON. Parameters keep the plugin's own order.
    public static func parse(_ json: Data, path: String, renderPath: String) -> VSTPlugin? {
        guard let obj = try? JSONSerialization.jsonObject(with: json) as? [String: Any],
              obj["error"] == nil else { return nil }
        var params: [VSTParameter] = []
        // JSONSerialization drops key order, so recover it from the raw text.
        let order = orderedKeys(in: json)
        if let pdict = obj["parameters"] as? [String: Any] {
            for name in order where pdict[name] != nil {
                let info = pdict[name] as? [String: Any] ?? [:]
                let steps: [ParamStep] = (info["steps"] as? [[Any]] ?? []).compactMap { s in
                    guard s.count == 2, let start = (s[0] as? NSNumber)?.doubleValue else { return nil }
                    return ParamStep(start: start, label: String(describing: s[1]))
                }
                params.append(VSTParameter(
                    name: name,
                    // pedalboard's "label" is the unit ("%", "ms"), so name rows from the key.
                    label: VSTParameter.prettyName(name),
                    raw: (info["raw"] as? NSNumber)?.doubleValue ?? 0,
                    steps: steps,
                    isChoice: info["choice"] as? Bool ?? false,
                    isHidden: info["hidden"] as? Bool ?? VSTParameter.looksHidden(name)
                ))
            }
        }
        let isVST3 = URL(fileURLWithPath: renderPath).pathExtension.lowercased() == "vst3"
        return VSTPlugin(
            path: path, renderPath: renderPath,
            name: obj["plugin"] as? String ?? URL(fileURLWithPath: path).deletingPathExtension().lastPathComponent,
            manufacturer: obj["manufacturer"] as? String ?? "",
            isEffect: obj["is_effect"] as? Bool ?? true,
            hasRealLabels: isVST3,
            parameters: params
        )
    }

    /// Parameter names in the order they appear in the engine's JSON.
    private static func orderedKeys(in json: Data) -> [String] {
        guard let text = String(data: json, encoding: .utf8),
              let start = text.range(of: "\"parameters\":{") else { return [] }
        var keys: [String] = []
        var depth = 0, i = start.upperBound, inString = false, escaped = false
        var current = "", collecting = false
        while i < text.endIndex {
            let c = text[i]
            if inString {
                if escaped { escaped = false; if collecting { current.append(c) } }
                else if c == "\\" { escaped = true }
                else if c == "\"" {
                    inString = false
                    if collecting { keys.append(current); collecting = false }
                } else if collecting { current.append(c) }
            } else if c == "\"" {
                inString = true
                if depth == 0 { collecting = true; current = "" }
            } else if c == "{" || c == "[" { depth += 1 }
            else if c == "}" || c == "]" { if depth == 0 { break }; depth -= 1 }
            i = text.index(after: i)
        }
        return keys
    }
}

public struct MusicLoRASource: Codable, Hashable, Sendable {
    public var repo: String
    public var revision: String
    public var file: String
}

public struct MusicLoRAUse: Codable, Hashable, Sendable {
    public var id: String
    public var name: String
    public var sha256: String
    public var strengths: [String: Double]
    public var source: MusicLoRASource?
}

struct MusicLoRAEntry: Codable, Identifiable, Sendable {
    let id: String
    let family: String
    let name: String
    let sha256: String
    let bytes: Int?
    let stages: [String]?
    let source: MusicLoRASource?
    let license: String?
    let prompt_hint: String?
    let catalog_id: String?
    let installed: Bool
    let error: String?
    let pack: String?
}

public struct GenerationHistoryItem: Identifiable, Codable, Hashable {
    public var id: String
    public var timestamp: String
    public var model: String
    public var caption: String
    public var lyrics: String
    public var duration: Double
    public var steps: Int
    public var guidance: Double
    public var seed: Int
    public var output_file: String
    public var sidecar_file: String?
    public var format: String
    public var size_mb: Double
    public var elapsed_sec: Double
    public var songbench: SongBenchEvaluation?
    public var analysis: TrackAnalysis?
    public var user_rating: Double?
    public var title: String?
    /// Measured length of the delivered file; `duration` is the requested length.
    public var audio_duration: Double?
    public var lora: MusicLoRAUse?
    var timeWishSeconds: Double? = nil

    public init(
        id: String,
        timestamp: String,
        model: String,
        caption: String,
        lyrics: String,
        duration: Double,
        steps: Int,
        guidance: Double = 1.7,
        seed: Int,
        output_file: String,
        sidecar_file: String? = nil,
        format: String = "wav",
        size_mb: Double = 0.0,
        elapsed_sec: Double = 0.0,
        songbench: SongBenchEvaluation? = nil,
        analysis: TrackAnalysis? = nil,
        user_rating: Double? = nil,
        title: String? = nil,
        audio_duration: Double? = nil,
        lora: MusicLoRAUse? = nil
    ) {
        self.id = id
        self.timestamp = timestamp
        self.model = model
        self.caption = caption
        self.lyrics = lyrics
        self.duration = duration
        self.steps = steps
        self.guidance = guidance
        self.seed = seed
        self.output_file = output_file
        self.sidecar_file = sidecar_file
        self.format = format
        self.size_mb = size_mb
        self.elapsed_sec = elapsed_sec
        self.songbench = songbench
        self.analysis = analysis
        self.user_rating = user_rating
        self.title = title
        self.audio_duration = audio_duration
        self.lora = lora
    }
}

public struct QueueJobItem: Identifiable, Hashable {
    public var id: Int
    public var batchId: String
    public var status: String
    public var position: Int
    public var seed: Int
    public var duration: Double
    public var steps: Int
    public var format: String
    public var title: String
    /// Full DB/catalog identifier used for calibration and execution.
    public var modelId: String
    /// Short display name for compact queue rows.
    public var model: String
    public var error: String?
    public var lora: MusicLoRAUse?
    var timeWishSeconds: Double? = nil

    public init(id: Int, batchId: String, status: String, position: Int, seed: Int, duration: Double, steps: Int, format: String, title: String, modelId: String, model: String, error: String? = nil, lora: MusicLoRAUse? = nil) {
        self.id = id
        self.batchId = batchId
        self.status = status
        self.position = position
        self.seed = seed
        self.duration = duration
        self.steps = steps
        self.format = format
        self.title = title
        self.modelId = modelId
        self.model = model
        self.error = error
        self.lora = lora
    }
}

/// Full SQLite `jobs` row used when loading a queued job into the Create editor and saving edits back.
public struct QueueJobRecord: Equatable {
    public var id: Int
    public var status: String
    public var modelId: String
    public var caption: String
    public var lyrics: String
    public var seed: Int
    public var paramsJson: String
}

public struct EventMessage: Codable {
    public var event: String
    public var component: String?
    public var level: String?
    public var message: String?
    public var output_file: String?
    public var seed: Int?
    public var item: GenerationHistoryItem?
    public var pending: Int?
    public var processed: Int?
    public var job_id: Int?
    public var generation_id: Int?
    /// `post_process`: the worker's request number, echoed back in the app's reply.
    public var request: Int?
    public var evaluation: SongBenchEvaluation?
    public var index: Int?
    public var total: Int?
    public var stage: String?
    public var fraction: Double?
    public var error: String?
    public var frame: Int?
    public var max_frames: Int?
    public var fps: Double?
    public var chunk: Int?
    public var total_chunks: Int?
    public var step: Int?
    public var total_steps: Int?
    public var steps: Int?
    public var model: String?
    public var duration: Double?
    public var family: String?
    public var elapsed: Double?
    public var abc_file: String?
    public var abc_score: String?
    public var abc: String?
    public var cot: String?
    public var elapsed_sec: Double?
    public var truncated: Bool?
    // Mastering (FR-013)
    public var output: String?
    public var input: String?
    public var lufs: Double?
    public var peak_db: Double?
    public var hf_repair: Bool?
    public var artifact_reduction: Bool?
    public var size_mb: Double?
}
