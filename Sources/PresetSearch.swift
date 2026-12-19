import Foundation

/// Fast in-memory search index for the Style & Template library.
///
/// Ranks exact/prefix matches by best field hit:
///   - Title: 100
///   - Style & metadata (genre, subgenre, model, source, vocal, key, BPM, tags, moods, instruments, date): 30
///   - Description (caption, production tip, mood arc, palette): 10
/// Whole-word hits score 10% more and multi-word title phrase hits earn a bonus.
/// Also provides instant zero-latency related matches via musical synonym/mood expansion
/// so generated, saved, and curated templates are always immediately discoverable.
struct PresetSearchIndex: Sendable {
    private struct Entry: Sendable {
        /// Sorted unique words for title, style/metadata, and description.
        let fields: [[String]]
        /// Normalised title, for phrase matches.
        let titleText: String
    }

    private enum Match { case whole, prefix }

    private static let fieldWeights: [Double] = [100, 30, 10]
    private static let phraseBonus = 50.0
    private static let fillerWords: Set<String> = [
        "a", "an", "and", "the", "of", "with", "for", "in", "on", "to", "by", "or", "my", "feat",
    ]

    /// Lightweight musical synonym clusters for instant related-template discovery.
    private static let synonymGroups: [[String]] = [
        ["lofi", "lo", "fi", "chillhop", "study", "mellow", "cozy", "vinyl"],
        ["dnb", "drum", "bass", "breakbeat", "liquid", "jungle"],
        ["trance", "progressive", "euphoric", "arpeggio", "arpeggiator", "wave"],
        ["techno", "dub", "industrial", "warehouse", "berlin", "club", "minimal"],
        ["synthwave", "retrowave", "outrun", "cyberpunk", "80s", "retro", "neon"],
        ["synthpop", "darkwave", "coldwave", "post", "punk", "goth"],
        ["sad", "melancholic", "bittersweet", "emotional", "wistful", "tender", "ballad"],
        ["chill", "relaxed", "mellow", "calm", "peaceful", "serene", "meditation", "sleep", "ambient"],
        ["dark", "nocturnal", "brooding", "shadowy", "cold", "menacing", "moody"],
        ["epic", "cinematic", "orchestral", "soundtrack", "film", "score", "trailer", "heroic", "fantasy"],
        ["scifi", "sci", "futuristic", "space", "desert", "synthesis", "modular"],
        ["hiphop", "hip", "hop", "rap", "trap", "boom", "bap", "808"],
        ["rnb", "soul", "neo", "velvet", "smooth", "rhodes", "groovy"],
        ["funk", "disco", "groove", "dance", "danceable", "upbeat", "city"],
        ["rock", "alt", "indie", "shoegaze", "dream", "guitar", "metal", "metalcore", "heavy"],
        ["folk", "acoustic", "celtic", "fingerpicked", "singer", "songwriter", "organic"],
        ["jazz", "bossa", "nova", "swing", "trio", "lounge", "blues"],
        ["piano", "felt", "waltz", "neoclassical", "classical"],
        ["ace", "acemusic", "flash"],
        ["minimax", "minimax3"],
        ["yue", "yue2"],
    ]

    private static let synonymsByWord: [String: [String]] = {
        var map: [String: [String]] = [:]
        for group in synonymGroups {
            for word in group {
                map[word, default: []].append(contentsOf: group.filter { $0 != word })
            }
        }
        return map
    }()

    private var entries: [String: Entry] = [:]

    init() {}

    init(presets: [PromptTemplate]) {
        var entries = [String: Entry](minimumCapacity: presets.count)
        let monthFmt = DateFormatter()
        monthFmt.dateFormat = "yyyy MMMM MMM yyyy-MM"
        for preset in presets {
            var style: [String] = [
                preset.genre,
                preset.subgenre,
                preset.vocal,
                preset.source,
                preset.key ?? "",
                preset.scale ?? "",
                preset.time_signature,
                preset.vocal_register ?? "",
                preset.language,
                preset.shortModelBadge,
                preset.normalizedModelFamily ?? "universal",
                preset.model_id ?? "",
            ]
            if preset.isInstrumentalTemplate {
                style.append("instrumental no vocals")
            }
            if preset.isGenerated {
                style.append("generated song history")
            }
            if preset.is_favorite {
                style.append("favorite starred")
            }
            if let bpm = preset.bpm {
                style.append("\(bpm) bpm")
            }
            if let k = preset.key, !k.isEmpty {
                let s = (preset.scale ?? "").lowercased()
                if s == "minor" { style.append("\(k)m \(k) minor") }
                else if s == "major" { style.append("\(k) major") }
            }
            if let date = preset.createdDate {
                style.append(monthFmt.string(from: date))
            }
            style += preset.tags + preset.moods + preset.instruments

            let description = [
                preset.caption_flat.isEmpty ? preset.caption : preset.caption_flat,
                preset.pro_tip,
                preset.mood_arc ?? "",
                preset.core_palette ?? "",
                preset.lyric_structure,
            ]
            entries[preset.id] = Entry(
                fields: [
                    Self.sortedWords(preset.title),
                    Self.sortedWords(style.joined(separator: " ")),
                    Self.sortedWords(description.joined(separator: " ")),
                ],
                titleText: Self.normalise(preset.title)
            )
        }
        self.entries = entries
    }

    /// Lowercased, accent-free text.
    static func normalise(_ text: String) -> String {
        text.folding(options: [.caseInsensitive, .diacriticInsensitive], locale: nil)
    }

    /// Distinct query words in order, without filler words unless the query is only filler.
    static func terms(_ query: String) -> [String] {
        var seen = Set<String>()
        let all = tokens(query).filter { seen.insert($0).inserted }
        let meaningful = all.filter { !fillerWords.contains($0) }
        return meaningful.isEmpty ? all : meaningful
    }

    /// Relevance of a preset for the query words (all terms must match), or nil when any word is missing.
    func score(id: String, terms: [String]) -> Double? {
        guard !terms.isEmpty, let entry = entries[id] else { return nil }
        var total = 0.0
        for term in terms {
            var best = 0.0
            for (field, words) in entry.fields.enumerated() {
                guard let match = Self.match(term, in: words) else { continue }
                best = Self.fieldWeights[field] * (match == .whole ? 1.1 : 1)
                break
            }
            guard best > 0 else { return nil }
            total += best
        }
        if terms.count > 1, entry.titleText.contains(terms.joined(separator: " ")) {
            total += Self.phraseBonus
        }
        return total
    }

    /// Instant local related score: partial multi-word overlap + musical synonym expansion.
    /// Returns nil if nothing meaningfully relates.
    func relatedScore(id: String, terms: [String]) -> Double? {
        guard !terms.isEmpty, let entry = entries[id] else { return nil }
        var total = 0.0
        var matchedDirect = 0
        for term in terms {
            var hit = 0.0
            for (field, words) in entry.fields.enumerated() {
                if let match = Self.match(term, in: words) {
                    hit = Self.fieldWeights[field] * (match == .whole ? 1.0 : 0.85)
                    matchedDirect += 1
                    break
                }
            }
            if hit == 0, let alts = Self.synonymsByWord[term] {
                for alt in alts {
                    for (field, words) in entry.fields.enumerated() {
                        if Self.match(alt, in: words) != nil {
                            hit = max(hit, Self.fieldWeights[field] * 0.45)
                            break
                        }
                    }
                    if hit > 0 { break }
                }
            }
            total += hit
        }
        // Require either a synonym hit or at least one word match for multi-word queries.
        guard total > 0 else { return nil }
        if terms.count > 1 && matchedDirect == terms.count { return nil }
        return total
    }

    private static func tokens(_ text: String) -> [String] {
        normalise(text).split { !$0.isLetter && !$0.isNumber }.map(String.init)
    }

    private static func sortedWords(_ text: String) -> [String] {
        Array(Set(tokens(text))).sorted()
    }

    /// Finds the first word not ordered before `term`. Words that start with `term`
    /// sort contiguously from there, so one comparison decides whole, prefix or none.
    private static func match(_ term: String, in words: [String]) -> Match? {
        var low = 0
        var high = words.count
        while low < high {
            let mid = (low + high) / 2
            if words[mid] < term { low = mid + 1 } else { high = mid }
        }
        guard low < words.count else { return nil }
        if words[low] == term { return .whole }
        if term.count > 1, words[low].hasPrefix(term) { return .prefix }
        return nil
    }
}
