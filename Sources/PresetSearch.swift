import Foundation

/// Word index for the preset library's search.
///
/// Every query word must occur in the preset as the start of a word: "synth" matches
/// "synths" and "synthwave"; one-letter words must match a whole word. A word scores by
/// the best field it occurs in: title 100, style 30 (genre, subgenre, vocal, key, BPM,
/// tags, moods, instruments), description 10 (caption, production tip, mood arc,
/// palette). Whole-word hits score 10% more, and a multi-word query found as a phrase in
/// the title gets a bonus. So presets with every word in the title come first, then
/// style, then description. Filler words ("the", "with", ...) are ignored unless the
/// query has nothing else.
struct PresetSearchIndex: Sendable {
    private struct Entry: Sendable {
        /// Sorted unique words for title, style and description.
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

    private var entries: [String: Entry] = [:]

    init() {}

    init(presets: [PromptTemplate]) {
        var entries = [String: Entry](minimumCapacity: presets.count)
        for preset in presets {
            var style = [preset.genre, preset.subgenre, preset.vocal, preset.source,
                         preset.key ?? "", preset.scale ?? "", preset.vocal_register ?? "", preset.language]
            if let bpm = preset.bpm { style.append("\(bpm) bpm") }
            style += preset.tags + preset.moods + preset.instruments
            let description = [
                preset.caption_flat.isEmpty ? preset.caption : preset.caption_flat,
                preset.pro_tip, preset.mood_arc ?? "", preset.core_palette ?? "",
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

    /// Relevance of a preset for the query words, or nil when any word is missing.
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

    /// Preset ids from `studio.py search` output, best match first. The JSON array is
    /// the last line starting with "["; earlier lines may be engine logs. Nil when the
    /// engine produced no result line.
    static func relatedIDs(fromEngineOutput output: String) -> [String]? {
        guard let line = output.split(whereSeparator: \.isNewline).last(where: { $0.hasPrefix("[") }),
              let data = line.data(using: .utf8),
              let rows = try? JSONSerialization.jsonObject(with: data) as? [[String: Any]]
        else { return nil }
        return rows.compactMap { ($0["db_id"] as? Int).map(String.init) }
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
