import Foundation

/// Adapts any `PromptTemplate` (universal or model-specific) into the exact prompt text
/// and model-specific metadata/controls expected by the currently active `EngineSpec`.
struct AdaptedTemplateResult: Sendable {
    enum Compatibility: Equatable, Sendable {
        case native(String)
        case universal
        case adapted(from: String)
    }

    let caption: String
    let lyricStructure: String
    let isInstrumental: Bool
    let duration: Double?
    let timeWishSeconds: Double?
    let steps: Int?
    let guidance: Double?
    let cotMode: CoTMode?
    let extraOptions: [String: EngineValue]
    let compatibility: Compatibility
    let appliedMetadataSummary: [String]
}

enum TemplateAdapter {
    static func adapt(
        _ template: PromptTemplate,
        for family: ModelFamily,
        spec: EngineSpec?
    ) -> AdaptedTemplateResult {
        let compatibility: AdaptedTemplateResult.Compatibility
        if template.normalizedModelFamily == family.rawValue {
            compatibility = .native(template.shortModelBadge)
        } else if template.isUniversal {
            compatibility = .universal
        } else {
            compatibility = .adapted(from: template.shortModelBadge)
        }

        let isNative: Bool = if case .native = compatibility { true } else { false }
        let caption = renderCaption(template, for: family, spec: spec, isNative: isNative)
        let isInstrumental = template.isInstrumentalTemplate
        let lyricStructure = renderLyricStructure(template, for: spec, isNative: isNative)

        // Start from the engine's declared controls and populate model-specific metadata.
        var extra: [String: EngineValue] = [:]
        var steps: Int? = nil
        var guidance: Double? = nil
        var cotMode: CoTMode? = nil
        var summary: [String] = []

        // 1. Restore saved native engine parameters when the template targets this engine.
        if isNative, let spec {
            let params = template.parsedModelParams
            if let rawSteps = numberValue(params["steps"]), let ctrl = spec.control("steps"),
               let lo = ctrl.min, let hi = ctrl.max {
                let inc = max(Int(ctrl.step ?? 1), 1)
                let candidate = Int(rawSteps.rounded())
                let fits = candidate >= Int(lo) && candidate <= Int(hi) && (candidate - Int(lo)) % inc == 0
                steps = fits ? candidate : Int(ctrl.default?.number ?? lo)
            }
            if let rawGuidance = numberValue(params["guidance"]),
               let ctrl = spec.control("guidance"), let lo = ctrl.min, let hi = ctrl.max {
                guidance = min(max(rawGuidance, lo), hi)
            }
            if let rawCot = params["cot"] as? String,
               let ctrl = spec.control("cot"),
               ctrl.values?.contains(rawCot) == true,
               let parsed = CoTMode(rawValue: rawCot) {
                cotMode = parsed
            }
            for ctrl in spec.extraControls {
                guard let raw = params[ctrl.name] else { continue }
                if ctrl.type == "number", let num = numberValue(raw) {
                    let clamped = min(max(num, ctrl.min ?? num), ctrl.max ?? num)
                    extra[ctrl.name] = .number(clamped)
                } else if ctrl.type == "choice", let str = stringValue(raw),
                          ctrl.values?.contains(str) == true {
                    extra[ctrl.name] = .text(str)
                }
            }
        }

        // 2. Map musical metadata (BPM, Key/Scale, Meter) into engine-specific controls
        //    whenever the active engine declares them (e.g. ACE Music V1 Flash).
        if let bpmCtrl = spec?.control("bpm") {
            if let bpm = template.bpm, bpm > 0 {
                let lo = bpmCtrl.min ?? 0
                let hi = bpmCtrl.max ?? 300
                let clamped = min(max(Double(bpm), lo), hi)
                extra["bpm"] = .number(clamped)
                summary.append("\(Int(clamped)) BPM")
            } else {
                extra["bpm"] = .number(0)
            }
        } else if let bpm = template.bpm, bpm > 0 {
            summary.append("\(bpm) BPM")
        }

        if let ksCtrl = spec?.control("keyscale"), let allowed = ksCtrl.values {
            if let mapped = mapKeyScale(key: template.key, scale: template.scale, allowed: allowed) {
                extra["keyscale"] = .text(mapped)
                summary.append(mapped)
            } else if allowed.contains("auto") {
                extra["keyscale"] = .text("auto")
            }
        } else if let ks = template.keyScaleDisplay {
            summary.append(ks)
        }

        if let tsCtrl = spec?.control("timesignature"), let allowed = tsCtrl.values {
            if let mapped = mapTimeSignature(template.time_signature, allowed: allowed) {
                extra["timesignature"] = .text(mapped)
                if template.time_signature != "4/4" {
                    summary.append(template.time_signature)
                }
            } else if allowed.contains("auto") {
                extra["timesignature"] = .text("auto")
            }
        } else if !template.time_signature.isEmpty && template.time_signature != "4/4" {
            summary.append(template.time_signature)
        }

        // 3. Duration / Time wish
        var duration: Double? = nil
        var timeWish: Double? = nil
        if let spec {
            if spec.engine.supports.duration, let d = template.duration, d > 0 {
                let range = spec.durationRange
                let clamped = (min(max(d, range.lowerBound), range.upperBound) / 5.0).rounded() * 5.0
                duration = clamped
                summary.append(formatDuration(clamped))
            } else if !spec.engine.supports.duration, isInstrumental, let d = template.duration, d > 0 {
                timeWish = spec.timeWish(d)
                if let tw = timeWish {
                    summary.append("Wish \(formatDuration(tw))")
                }
            }
        }

        if isInstrumental {
            summary.append("Instrumental")
        }

        if !lyricStructure.isEmpty {
            let count = lyricStructure.components(separatedBy: .newlines).filter { $0.trimmingCharacters(in: .whitespaces).hasPrefix("[") }.count
            if count > 0 {
                summary.append("\(count) sections")
            }
        }

        return AdaptedTemplateResult(
            caption: caption,
            lyricStructure: lyricStructure,
            isInstrumental: isInstrumental,
            duration: duration,
            timeWishSeconds: timeWish,
            steps: steps,
            guidance: guidance,
            cotMode: cotMode,
            extraOptions: extra,
            compatibility: compatibility,
            appliedMetadataSummary: summary
        )
    }

    // MARK: - Prompt Rendering per Engine Format

    static func renderCaption(
        _ pt: PromptTemplate,
        for family: ModelFamily,
        spec: EngineSpec?,
        isNative: Bool = false
    ) -> String {
        let raw = pt.caption.trimmingCharacters(in: .whitespacesAndNewlines)
        if isNative && !raw.isEmpty {
            return raw
        }

        let format = spec?.promptFormat ?? .structured
        switch format {
        case .tagline:
            return buildTagline(from: pt)
        case .prose:
            return buildProseCaption(from: pt)
        case .structured:
            return buildStructuredCaption(from: pt)
        }
    }

    /// Formats a template's lyric segments for the active engine's native tag style
    /// (e.g., MiniMax prefers lowercase `[intro]`/`[verse]`/`[chorus]`; ACE Flash & YuE2
    /// use title-cased tags and ACE supports descriptive cues like `[Intro - ...]`).
    static func renderLyricStructure(
        _ pt: PromptTemplate,
        for spec: EngineSpec?,
        isNative: Bool = false
    ) -> String {
        let raw = pt.lyric_structure.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !raw.isEmpty else { return "" }
        if isNative { return raw }

        let prefersLowercase = (spec?.engine.lyric_tags?.first?.dropFirst().first?.isLowercase == true)
        let lines = raw
            .components(separatedBy: .newlines)
            .map { $0.trimmingCharacters(in: .whitespaces) }
            .filter { $0.hasPrefix("[") && $0.hasSuffix("]") }

        let adapted = lines.map { tag -> String in
            if prefersLowercase {
                // MiniMax works best with concise lowercase structural tags (`[intro]`, `[verse]`, `[chorus]`).
                let inner = String(tag.dropFirst().dropLast())
                let head = inner.components(separatedBy: " - ").first ?? inner
                let strippedNum = head.replacingOccurrences(of: #"\s+\d+$"#, with: "", options: .regularExpression)
                    .trimmingCharacters(in: .whitespaces)
                    .lowercased()
                return "[\(strippedNum)]"
            }
            return tag
        }
        return adapted.joined(separator: "\n\n")
    }

    /// Extracts only structural `[Section]` / `[Section - cue]` lines from arbitrary lyrics text.
    static func extractLyricSegments(from lyrics: String) -> String {
        var tags: [String] = []
        for raw in lyrics.components(separatedBy: .newlines) {
            let trimmed = raw.trimmingCharacters(in: .whitespaces)
            guard trimmed.hasPrefix("["), trimmed.hasSuffix("]"), trimmed.count <= 140 else { continue }
            if trimmed.caseInsensitiveCompare("[instrumental]") == .orderedSame { continue }
            if let last = tags.last, last.caseInsensitiveCompare(trimmed) == .orderedSame { continue }
            tags.append(trimmed)
        }
        return tags.joined(separator: "\n\n")
    }

    /// Crisp comma-separated style line for tagline engines (YuE2-3B).
    static func buildTagline(from pt: PromptTemplate) -> String {
        var bits: [String] = []

        let lang = pt.language.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
        if !lang.isEmpty && lang != "instrumental" {
            bits.append(lang.capitalized)
        }

        var genres: [String] = []
        if !pt.genre.isEmpty { genres.append(pt.genre.lowercased()) }
        if !pt.subgenre.isEmpty && pt.subgenre.lowercased() != pt.genre.lowercased() {
            genres.append(pt.subgenre.lowercased())
        }
        if !genres.isEmpty { bits.append(genres.joined(separator: " / ")) }

        if pt.isInstrumentalTemplate {
            bits.append("instrumental, no vocals")
        } else {
            var voc: [String] = []
            if let reg = pt.vocal_register, reg.lowercased() != "none", !reg.isEmpty {
                voc.append(reg.lowercased())
            }
            if !pt.vocal.isEmpty && pt.vocal.lowercased() != "unknown" {
                voc.append(pt.vocal.lowercased())
            }
            if !voc.isEmpty { bits.append(voc.joined(separator: " ") + " vocal") }
        }

        if let palette = pt.core_palette, !palette.isEmpty, palette.count < 80 {
            bits.append(palette.lowercased())
        }
        for inst in pt.instruments.prefix(4).map({ $0.lowercased() }) {
            if !bits.joined(separator: " ").contains(inst) {
                bits.append(inst)
            }
        }
        for mood in pt.moods.prefix(3).map({ $0.lowercased() }) {
            if !bits.joined(separator: " ").contains(mood) {
                bits.append(mood)
            }
        }

        if let bpm = pt.bpm, bpm > 0 { bits.append("\(bpm) BPM") }
        if let ks = pt.keyScaleDisplay { bits.append(ks) }
        if !pt.time_signature.isEmpty && pt.time_signature != "4/4" {
            bits.append("\(pt.time_signature) time")
        }

        let line = bits.filter { !$0.isEmpty }.joined(separator: ", ")
        if !line.isEmpty { return line }
        return collapseToTagline(pt.caption_flat.isEmpty ? pt.caption : pt.caption_flat)
    }

    /// Rich natural-language acoustic description for prose engines (ACE Music V1 Flash).
    static func buildProseCaption(from pt: PromptTemplate) -> String {
        let raw = (pt.caption_flat.isEmpty ? pt.caption : pt.caption_flat)
            .trimmingCharacters(in: .whitespacesAndNewlines)

        // If the template already has natural prose (universal or ACE style), keep its rich wording.
        let isStructuredMiniMax = raw.contains("Global Metadata") || raw.contains("Basic Attributes:")
        if !raw.isEmpty && !isStructuredMiniMax && pt.format != "tagline" && raw.count >= 60 {
            return raw
        }

        // Convert MiniMax structured caption or short tagline into clean natural prose.
        var sentences: [String] = []

        let genrePhrase: String = {
            let g = pt.genre.trimmingCharacters(in: .whitespaces)
            let s = pt.subgenre.trimmingCharacters(in: .whitespaces)
            if !g.isEmpty && !s.isEmpty {
                if s.localizedCaseInsensitiveContains(g) { return s }
                if g.localizedCaseInsensitiveContains(s) { return g }
                return "\(s) (\(g))"
            }
            return !s.isEmpty ? s : (!g.isEmpty ? g : "modern music")
        }()

        let genreWords = Set(genrePhrase.lowercased().split { !$0.isLetter && !$0.isNumber }.map(String.init))
        let distinctMoods = pt.moods.filter { mood in
            let m = mood.trimmingCharacters(in: .whitespaces).lowercased()
            return !m.isEmpty && !genreWords.contains(m)
        }

        var openerBits: [String] = []
        if !distinctMoods.isEmpty {
            openerBits.append(distinctMoods.prefix(3).joined(separator: ", "))
        }
        openerBits.append(genrePhrase)
        var opener = openerBits.joined(separator: " ").trimmingCharacters(in: .whitespaces)
        if !opener.isEmpty {
            opener = opener.prefix(1).uppercased() + opener.dropFirst()
        }
        var metaBits: [String] = []
        if let bpm = pt.bpm, bpm > 0 { metaBits.append("\(bpm) BPM") }
        if let ks = pt.keyScaleDisplay { metaBits.append(ks.replacingOccurrences(of: "b ", with: "♭ ")) }
        if !pt.time_signature.isEmpty && pt.time_signature != "4/4" { metaBits.append("\(pt.time_signature) meter") }
        if !metaBits.isEmpty {
            opener += ", " + metaBits.joined(separator: ", ")
        }
        if !opener.isEmpty { sentences.append(opener + ".") }

        if pt.isInstrumentalTemplate {
            sentences.append("Purely instrumental, no vocals.")
        } else {
            var vocalDesc: [String] = []
            if !pt.language.isEmpty && pt.language.lowercased() != "instrumental" {
                vocalDesc.append(pt.language.capitalized)
            }
            if !pt.vocal.isEmpty && pt.vocal.lowercased() != "unknown" {
                vocalDesc.append(pt.vocal.lowercased())
            }
            if let reg = pt.vocal_register, !reg.isEmpty, reg.lowercased() != "none" {
                vocalDesc.append(reg.lowercased())
            }
            if !vocalDesc.isEmpty {
                sentences.append("\(vocalDesc.joined(separator: " ")) vocal with clear, expressive delivery.")
            }
        }

        if let palette = pt.core_palette, !palette.isEmpty {
            sentences.append("Built around \(palette).")
        } else if !pt.instruments.isEmpty {
            sentences.append("Featuring \(pt.instruments.prefix(5).joined(separator: ", ")).")
        }

        if isStructuredMiniMax {
            let extracted = extractProseFromStructured(raw)
            if !extracted.isEmpty {
                sentences.append(extracted)
            }
        } else if let arc = pt.mood_arc, !arc.isEmpty {
            let cleanArc = arc
                .components(separatedBy: "->")
                .map { $0.trimmingCharacters(in: .whitespaces) }
                .filter { !$0.isEmpty }
            if cleanArc.count >= 2 {
                sentences.append("Evolving from \(cleanArc.joined(separator: ", into ")).")
            } else {
                sentences.append("Dynamic arc: \(arc).")
            }
        } else if !raw.isEmpty {
            sentences.append(raw)
        }

        return sentences.joined(separator: " ")
    }

    /// Structured multi-section caption for MiniMax Music 3.
    static func buildStructuredCaption(from pt: PromptTemplate) -> String {
        let raw = pt.caption.trimmingCharacters(in: .whitespacesAndNewlines)
        if raw.contains("Global Metadata") || raw.contains("Basic Attributes:") {
            return raw
        }

        var lines: [String] = ["Global Metadata"]

        var basicParts: [String] = []
        if let bpm = pt.bpm, bpm > 0 { basicParts.append("bpm is \(bpm).") }
        if let k = pt.key, !k.isEmpty {
            if let s = pt.scale, !s.isEmpty {
                basicParts.append("key is \(k), and scale is \(s).")
            } else {
                basicParts.append("key is \(k).")
            }
        }
        let genreStr = [pt.genre, pt.subgenre].filter { !$0.isEmpty }.joined(separator: " / ")
        if !genreStr.isEmpty { basicParts.append("\(genreStr).") }
        if !pt.time_signature.isEmpty && pt.time_signature != "4/4" {
            basicParts.append("time signature is \(pt.time_signature).")
        }
        if !basicParts.isEmpty {
            lines.append("Basic Attributes: \(basicParts.joined(separator: " "))")
        }

        if let arc = pt.mood_arc, !arc.isEmpty {
            lines.append("Global Emotional Progression: \(arc)")
        } else if !pt.moods.isEmpty {
            lines.append("Global Emotional Progression: Sustains a \(pt.moods.prefix(4).joined(separator: ", ")) atmosphere with clear dynamic contrast.")
        }

        if !raw.isEmpty {
            lines.append("Sonics & Production Profile: \(raw)")
        }

        lines.append("Vocal Details")
        if pt.isInstrumentalTemplate {
            lines.append("Vocal Gender & Timbre: Purely instrumental with no vocals.")
        } else {
            var vParts: [String] = []
            if !pt.vocal.isEmpty && pt.vocal.lowercased() != "unknown" { vParts.append(pt.vocal.capitalized) }
            if let reg = pt.vocal_register, !reg.isEmpty, reg.lowercased() != "none" { vParts.append(reg) }
            let lang = (!pt.language.isEmpty && pt.language.lowercased() != "instrumental") ? " (\(pt.language.capitalized))" : ""
            let vocalLine = vParts.isEmpty ? "Expressive lead vocal\(lang)." : "\(vParts.joined(separator: " ")) lead vocal\(lang)."
            lines.append("Vocal Gender & Timbre: \(vocalLine)")
        }

        lines.append("Arrangement")
        if let palette = pt.core_palette, !palette.isEmpty {
            lines.append("Primary: \(palette)")
        } else if !pt.instruments.isEmpty {
            lines.append("Primary: \(pt.instruments.prefix(5).joined(separator: ", "))")
        } else if !raw.isEmpty {
            lines.append("Primary: \(raw)")
        }

        return lines.joined(separator: "\n")
    }

    /// Collapse arbitrary hand-typed or structured text into a clean tagline.
    static func collapseToTagline(_ raw: String) -> String {
        let sectionHeaders: Set<String> = ["global metadata", "vocal details", "arrangement", "lyrics"]
        let lines = raw.components(separatedBy: .newlines).map { $0.trimmingCharacters(in: .whitespaces) }.filter { !$0.isEmpty }
        var bits: [String] = []
        for ln in lines {
            let lower = ln.lowercased()
            if sectionHeaders.contains(lower.replacingOccurrences(of: ":", with: "").trimmingCharacters(in: .whitespaces)) { continue }
            if lower.hasSuffix(":") { continue }
            if let colon = ln.firstIndex(of: ":") {
                let val = String(ln[ln.index(after: colon)...]).trimmingCharacters(in: .whitespaces)
                if !val.isEmpty && val.count < 90 {
                    bits.append(val)
                }
            } else if ln.count < 90 && !ln.hasPrefix("[") {
                bits.append(ln)
            }
        }
        return bits.isEmpty ? raw : bits.prefix(6).joined(separator: ", ")
    }

    // MARK: - Helpers

    private static func extractProseFromStructured(_ raw: String) -> String {
        let keepLabels = ["sonics & production profile", "global emotional progression", "vocal style", "primary", "secondary"]
        var picked: [String] = []
        for line in raw.components(separatedBy: .newlines) {
            let trimmed = line.trimmingCharacters(in: .whitespaces)
            guard let colon = trimmed.firstIndex(of: ":") else { continue }
            let label = String(trimmed[..<colon]).trimmingCharacters(in: .whitespaces).lowercased()
            let value = String(trimmed[trimmed.index(after: colon)...]).trimmingCharacters(in: .whitespaces)
            if keepLabels.contains(label), !value.isEmpty {
                picked.append(value)
            }
        }
        return picked.prefix(3).joined(separator: " ")
    }

    /// Maps template key + scale (e.g. "Eb", "minor") onto an engine control's exact allowed choice string
    /// (e.g. ACE Music's "E♭ minor" or enharmonic equivalent).
    static func mapKeyScale(key: String?, scale: String?, allowed: [String]) -> String? {
        guard let rawKey = key?.trimmingCharacters(in: .whitespaces), !rawKey.isEmpty else { return nil }
        let s = (scale?.trimmingCharacters(in: .whitespaces).lowercased()).flatMap { $0.isEmpty ? nil : $0 } ?? "minor"

        // Normalize ASCII 'b' to Unicode flat '♭'
        func toFlat(_ k: String) -> String {
            guard k.count == 2, k.hasSuffix("b") else { return k }
            return String(k.prefix(1)).uppercased() + "♭"
        }

        let flatKey = toFlat(rawKey)
        let enharmonics: [String: String] = [
            "C#": "D♭", "D♭": "C#",
            "D#": "E♭", "E♭": "D#",
            "F#": "G♭", "G♭": "F#",
            "G#": "A♭", "A♭": "G#",
            "A#": "B♭", "B♭": "A#",
        ]

        let candidates = [
            "\(flatKey) \(s)",
            "\(rawKey) \(s)",
            enharmonics[flatKey].map { "\($0) \(s)" },
        ].compactMap { $0 }

        for c in candidates {
            if let hit = allowed.first(where: { $0.caseInsensitiveCompare(c) == .orderedSame }) {
                return hit
            }
        }
        return nil
    }

    static func mapTimeSignature(_ ts: String, allowed: [String]) -> String? {
        let clean = ts.trimmingCharacters(in: .whitespaces)
        if allowed.contains(clean) { return clean }
        let num = clean.split(separator: "/").first.map(String.init) ?? clean
        if allowed.contains(num) { return num }
        return nil
    }

    private static func numberValue(_ any: Any?) -> Double? {
        if let d = any as? Double { return d }
        if let i = any as? Int { return Double(i) }
        if let n = any as? NSNumber, CFGetTypeID(n) != CFBooleanGetTypeID() { return n.doubleValue }
        if let s = any as? String { return Double(s) }
        return nil
    }

    private static func stringValue(_ any: Any?) -> String? {
        if let s = any as? String { return s }
        if let i = any as? Int { return String(i) }
        if let d = any as? Double { return String(format: "%g", d) }
        return nil
    }

    private static func formatDuration(_ sec: Double) -> String {
        let total = Int(sec.rounded())
        let m = total / 60
        let s = total % 60
        return String(format: "%dm %02ds", m, s)
    }
}
