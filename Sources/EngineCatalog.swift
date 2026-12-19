import Foundation

/// A value in an engine manifest's presets or control defaults: a number or a word.
enum EngineValue: Decodable, Equatable, Sendable {
    case number(Double)
    case text(String)

    init(from decoder: Decoder) throws {
        let container = try decoder.singleValueContainer()
        if let number = try? container.decode(Double.self) {
            self = .number(number)
        } else {
            self = .text(try container.decode(String.self))
        }
    }

    var number: Double? { if case .number(let n) = self { n } else { nil } }
    var text: String? { if case .text(let t) = self { t } else { nil } }
    /// The value as JSON, for a queued job's `options`.
    var jsonValue: Any {
        switch self {
        case .number(let n): n
        case .text(let t): t
        }
    }
}

/// A music engine's manifest (Resources/engines/<id>/plugin.json, docs/ENGINE_PLUGINS.md).
/// Everything the app knows about an engine comes from here: its models, the Create tab's
/// controls and presets, its prompt style and tags, and its time estimate.
struct EngineSpec: Decodable, Sendable {
    struct Supports: Decodable, Sendable {
        let lyrics: Bool
        let instrumental: Bool
        let seed: Bool
        let duration: Bool
    }
    struct Control: Decodable, Sendable {
        let name: String
        let label: String
        let type: String
        let min: Double?
        let max: Double?
        let step: Double?
        let `default`: EngineValue?
        let values: [String]?
    }
    struct Estimate: Decodable, Sendable {
        let seconds_per_audio_second: Double
        let typical_audio_sec: Double?
    }
    /// One model the engine runs: a size or quantization of its weights.
    struct Variant: Decodable, Sendable {
        let id: String
        let name: String
        let quantization: String
        let repo_id: String
        let subfolder: String?
        let weights_path: String
        let size_gb: Double
        let recommended_min_ram_gb: Int
        let recommended: Bool
        let required_file: String?
        /// Repository paths this variant needs (`dir/` for a folder); nil downloads the whole repo.
        let include: [String]?
    }
    /// Text and link a model license requires on the create screen.
    struct Attribution: Decodable, Sendable {
        let text: String
        let url: String
    }
    struct Engine: Decodable, Sendable {
        let family: String
        let display_name: String
        let description: String?
        let icon: String?
        let accent: String?
        let order: Int?
        let prompt_format: String?
        let songwriter_key: String?
        /// Songwriter prompt keys to fall back on, in order, when a song has none of its own.
        let songwriter_fallback_keys: [String]?
        let attribution: Attribution?
        let instrumental_tag: String?
        let lyric_tags: [String]?
        let estimate: Estimate
        let max_duration_sec: Double
        let min_duration_sec: Double?
        let supports: Supports
        let lora_stages: [String]?
        let variants: [Variant]
        let presets: [String: [String: EngineValue]]
        let controls: [Control]
    }
    let id: String
    let name: String
    let version: String
    let python: String?
    let engine: Engine

    static let presetOrder = ["draft", "default", "quality"]

    func control(_ name: String) -> Control? { engine.controls.first { $0.name == name } }

    /// Controls with their own Create-tab field; everything else is generic.
    static let dedicatedControls: Set<String> = ["steps", "guidance", "cot", "abc", "precision", "time_wish_sec"]

    /// Engine-specific controls the app has no dedicated field for (an ACE-Step scheduler, say):
    /// drawn generically in the Create tab and sent with each job as `options`.
    var extraControls: [Control] {
        engine.controls.filter {
            !Self.dedicatedControls.contains($0.name) && ($0.type == "number" || $0.type == "choice")
        }
    }
    /// The presets this engine offers, in Draft, Default, Quality order.
    var presetNames: [String] { Self.presetOrder.filter { engine.presets[$0] != nil } }

    /// A preset's full settings: every control's default, with the preset's values on top.
    func settings(forPreset name: String) -> [String: EngineValue] {
        var values: [String: EngineValue] = [:]
        for control in engine.controls {
            if let value = control.default { values[control.name] = value }
        }
        values.merge(engine.presets[name] ?? [:]) { $1 }
        return values
    }

    /// Prompt formatting style declared by the engine manifest.
    enum PromptFormat: String, Sendable {
        case structured
        case prose
        case tagline
    }

    var promptFormat: PromptFormat {
        switch engine.prompt_format?.lowercased() {
        case "tagline": return .tagline
        case "prose": return .prose
        default: return .structured
        }
    }

    /// The caption is one comma-separated style line rather than a multi-line or prose description.
    var usesTagline: Bool { promptFormat == .tagline }

    var promptSectionLabel: String {
        switch promptFormat {
        case .tagline: return "STYLE TAGLINE"
        case .prose: return "STYLE CAPTION"
        case .structured: return "STRUCTURED PROMPT"
        }
    }

    /// What the lyrics hold for an instrumental take.
    var instrumentalTag: String { engine.instrumental_tag ?? "[instrumental]" }

    func isInstrumentalLyrics(_ lyrics: String) -> Bool {
        let text = lyrics.trimmingCharacters(in: .whitespacesAndNewlines)
        return text.isEmpty || text.caseInsensitiveCompare(instrumentalTag) == .orderedSame
    }

    /// Key of this engine's prompt in a Songwriter song's `engine_prompts`.
    var songwriterKey: String { engine.songwriter_key ?? engine.family }

    /// This engine's Songwriter prompt keys in lookup order: its own, then its fallbacks.
    var songwriterKeys: [String] { [songwriterKey] + (engine.songwriter_fallback_keys ?? []) }

    /// Duration slider range.
    var durationRange: ClosedRange<Double> { (engine.min_duration_sec ?? 10)...engine.max_duration_sec }

    /// Zero (Auto) and missing values do not request a particular length.
    func timeWish(_ seconds: Double?) -> Double? {
        guard let maxSeconds = control("time_wish_sec")?.max,
              let seconds, seconds.isFinite, seconds > 0 else { return nil }
        return min(max(seconds.rounded(), 1), maxSeconds)
    }

    /// Seconds one song takes, from the manifest's measured rate. Used until this Mac has
    /// history for the model.
    func estimatedSeconds(audioDuration: Double) -> Double {
        let length = engine.supports.duration
            ? audioDuration
            : (engine.estimate.typical_audio_sec ?? engine.max_duration_sec)
        return engine.estimate.seconds_per_audio_second * length
    }
}

/// The music engines bundled with this build, by the model family each one serves.
enum EngineCatalog {
    static let byFamily: [String: EngineSpec] = {
        var found: [String: EngineSpec] = [:]
        for (_, spec) in EngineInstaller.bundled(in: SetupManager.bundledEnginesURL) {
            found[spec.engine.family] = spec
        }
        return found
    }()

    /// Bundled engine families in manifest `order`; the first is the app's default.
    static let families: [ModelFamily] = byFamily.values
        .sorted { ($0.engine.order ?? Int.max, $0.engine.family) < ($1.engine.order ?? Int.max, $1.engine.family) }
        .map { ModelFamily(rawValue: $0.engine.family) }

    static func spec(for family: ModelFamily) -> EngineSpec? { byFamily[family.rawValue] }
}
