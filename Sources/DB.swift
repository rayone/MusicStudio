import Foundation
import SQLite3

public class DB {
    public static var shared: DB!
    public static var logger: ((LogComponent, LogLevel, String, String) -> Void)?


    public static var defaultDatabasePath: String {
        let home = FileManager.default.homeDirectoryForCurrentUser
        return home.appendingPathComponent(".MusicStudio/studio.db").path
    }

    private var db: OpaquePointer?
    private let queue = DispatchQueue(label: "studio.db.serial")
    /// Calibration is stable between completed generations. Cache it so the 1s UI ETA
    /// ticker never re-runs SQL or emits a DB log for every queued row.
    private var calibrationCache: [String: Double] = [:]
    private var calibratedModelIds = Set<String>()

    public init(path: String) {
        let flags = SQLITE_OPEN_READWRITE | SQLITE_OPEN_CREATE | SQLITE_OPEN_FULLMUTEX
        if sqlite3_open_v2(path, &db, flags, nil) != SQLITE_OK {
            let msg = db != nil ? String(cString: sqlite3_errmsg(db)) : "unknown"
            Self.logger?(.db, .error, "Error opening database at \(path): \(msg)", "")
        } else {
            Self.logger?(.db, .info, "Database opened successfully", "path=\(path) journal=WAL")
        }
        sqlite3_exec(db, "PRAGMA journal_mode=WAL;", nil, nil, nil)
        sqlite3_exec(db, "PRAGMA foreign_keys = ON;", nil, nil, nil)
        sqlite3_busy_timeout(db, 5000)
    }
    deinit {
        if let db = db {
            sqlite3_close(db)
        }
    }

    public func fetchTemplates() -> [PromptTemplate] { queue.sync { _fetchTemplates() } }
    public func saveTemplate(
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
        tags: [String] = []
    ) -> Int {
        queue.sync {
            _saveTemplate(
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
                tags: tags
            )
        }
    }
    public func deleteTemplate(id: Int) {
        queue.sync { _deleteTemplate(id: id) }
    }
    public func fetchKeywords() -> [Keyword] { queue.sync { _fetchKeywords() } }
    public func fetchGenerations(limit: Int = 200) -> [GenerationHistoryItem] {
        queue.sync { _fetchGenerations(limit: limit) }
    }

    public func pendingJobCount() -> Int { queue.sync { _pendingJobCount() } }
    public func fetchQueueJobs() -> [QueueJobItem] { queue.sync { _fetchQueueJobs() } }
    public func fetchQueueJob(id: Int) -> QueueJobRecord? { queue.sync { _fetchQueueJob(id: id) } }
    @discardableResult
    public func updateQueuedJob(id: Int, modelId: String, caption: String, lyrics: String,
                                seed: Int, params: String) -> Bool {
        queue.sync {
            _updateQueuedJob(id: id, modelId: modelId, caption: caption,
                             lyrics: lyrics, seed: seed, params: params)
        }
    }
    public func cancelJob(id: Int) { queue.sync { _cancelJob(id: id) } }
    public func dismissFailedJobs() { queue.sync { _dismissFailedJobs() } }
    public func deleteGeneration(id: String) { queue.sync { _deleteGeneration(id: id) } }
    public func clearQueue() { queue.sync { _clearQueue() } }
    public func requeueRunningJobs() { queue.sync { _requeueRunningJobs() } }
    public struct DatabaseTableCounts {
        public let generations: Int
        public let templates: Int
        public let lyrics: Int
        public init(generations: Int, templates: Int, lyrics: Int) {
            self.generations = generations
            self.templates = templates
            self.lyrics = lyrics
        }
    }

    public func tableCounts() -> DatabaseTableCounts {
        queue.sync {
            var gen = 0, tmpl = 0, lyr = 0
            var stmt: OpaquePointer?
            if sqlite3_prepare_v2(db, "SELECT count(*) FROM generations", -1, &stmt, nil) == SQLITE_OK {
                if sqlite3_step(stmt) == SQLITE_ROW { gen = Int(sqlite3_column_int(stmt, 0)) }
                sqlite3_finalize(stmt)
            }
            if sqlite3_prepare_v2(db, "SELECT count(*) FROM prompts", -1, &stmt, nil) == SQLITE_OK {
                if sqlite3_step(stmt) == SQLITE_ROW { tmpl = Int(sqlite3_column_int(stmt, 0)) }
                sqlite3_finalize(stmt)
            }
            if sqlite3_prepare_v2(db, "SELECT count(*) FROM lyrics", -1, &stmt, nil) == SQLITE_OK {
                if sqlite3_step(stmt) == SQLITE_ROW { lyr = Int(sqlite3_column_int(stmt, 0)) }
                sqlite3_finalize(stmt)
            }
            return DatabaseTableCounts(generations: gen, templates: tmpl, lyrics: lyr)
        }
    }

    private var elapsedCache: [String: Double] = [:]
    private var elapsedCachedIds = Set<String>()

    /// Median wall-clock seconds of a model's last 20 songs, cached until a generation completes.
    /// Used for engines that pick their own length (YuE2), where seconds per audio second
    /// cannot be applied to a requested length.
    public func medianElapsedSeconds(modelId: String) -> Double? {
        queue.sync {
            if elapsedCachedIds.contains(modelId) { return elapsedCache[modelId] }
            let value = _medianElapsed(modelId: modelId)
            elapsedCachedIds.insert(modelId)
            if let value { elapsedCache[modelId] = value }
            return value
        }
    }

    /// Median seconds-of-compute per second-of-audio for a given model, from recorded generations.
    /// Median seconds-of-compute per second-of-audio, cached until a generation completes.
    public func calibratedSecondsPerAudioSecond(modelId: String) -> Double? {
        queue.sync {
            if calibratedModelIds.contains(modelId) { return calibrationCache[modelId] }
            let ratio = _calibratedSecPerAudioSec(modelId: modelId)
            calibratedModelIds.insert(modelId)
            if let ratio { calibrationCache[modelId] = ratio }
            return ratio
        }
    }

    public func invalidateCalibrationCache() {
        queue.sync {
            calibrationCache.removeAll(keepingCapacity: true)
            calibratedModelIds.removeAll(keepingCapacity: true)
            elapsedCache.removeAll(keepingCapacity: true)
            elapsedCachedIds.removeAll(keepingCapacity: true)
        }
    }
    public func fetchLyrics(forPromptId pid: String? = nil) -> [LyricSet] {
        queue.sync { _fetchLyrics(forPromptId: pid) }
    }

    /// Insert one queued job on the shared WAL connection (serialized, busy-timeout aware).
    /// `position` is supplied by the caller so a batch can compute the base once and
    /// increment in Swift, avoiding a per-row MAX(position) subquery. Returns the new job id.
    public func enqueueJob(batchId: String, modelId: String, caption: String, lyrics: String,
                           seed: Int, params: String, position: Int) -> Int {
        queue.sync { _enqueueJob(batchId: batchId, modelId: modelId, caption: caption,
                                 lyrics: lyrics, seed: seed, params: params, position: position) }
    }

    /// Current base for the next queued job: MAX(position)+1 among queued jobs.
    public func nextQueuedPosition() -> Int {
        queue.sync { _nextQueuedPosition() }
    }

    private func _nextQueuedPosition() -> Int {
        let sql = "SELECT COALESCE(MAX(position), 0) + 1 FROM jobs WHERE status IN ('queued','running')"
        var stmt: OpaquePointer?
        var pos = 1
        if sqlite3_prepare_v2(db, sql, -1, &stmt, nil) == SQLITE_OK {
            if sqlite3_step(stmt) == SQLITE_ROW {
                pos = Int(sqlite3_column_int(stmt, 0))
            }
        }
        sqlite3_finalize(stmt)
        return pos
    }

    private func _enqueueJob(batchId: String, modelId: String, caption: String, lyrics: String,
                             seed: Int, params: String, position: Int) -> Int {
        let sql = """
            INSERT INTO jobs (batch_id, model_id, caption, lyrics, seed, params, status, position, progress, created_at)
            VALUES (?, ?, ?, ?, ?, ?, 'queued', ?, 0.0, ?)
        """
        var stmt: OpaquePointer?
        let SQLITE_TRANSIENT = unsafeBitCast(-1, to: sqlite3_destructor_type.self)
        guard sqlite3_prepare_v2(db, sql, -1, &stmt, nil) == SQLITE_OK else {
            logDb(.error, "enqueueJob prepare failed", String(cString: sqlite3_errmsg(db)))
            return -1
        }
        sqlite3_bind_text(stmt, 1, batchId, -1, SQLITE_TRANSIENT)
        sqlite3_bind_text(stmt, 2, modelId, -1, SQLITE_TRANSIENT)
        sqlite3_bind_text(stmt, 3, caption, -1, SQLITE_TRANSIENT)
        sqlite3_bind_text(stmt, 4, lyrics, -1, SQLITE_TRANSIENT)
        sqlite3_bind_int64(stmt, 5, Int64(seed))
        sqlite3_bind_text(stmt, 6, params, -1, SQLITE_TRANSIENT)
        sqlite3_bind_int(stmt, 7, Int32(position))
        sqlite3_bind_double(stmt, 8, Date().timeIntervalSince1970)
        let rc = sqlite3_step(stmt)
        sqlite3_finalize(stmt)
        if rc != SQLITE_DONE {
            logDb(.error, "enqueueJob insert failed", String(cString: sqlite3_errmsg(db)))
            return -1
        }
        return Int(sqlite3_last_insert_rowid(db))
    }

    private func _fetchQueueJob(id: Int) -> QueueJobRecord? {
        let sql = "SELECT id, status, model_id, caption, lyrics, seed, params FROM jobs WHERE id = ?"
        var stmt: OpaquePointer?
        guard sqlite3_prepare_v2(db, sql, -1, &stmt, nil) == SQLITE_OK else {
            logDb(.error, "fetchQueueJob prepare failed", String(cString: sqlite3_errmsg(db)))
            return nil
        }
        defer { sqlite3_finalize(stmt) }
        sqlite3_bind_int(stmt, 1, Int32(id))
        guard sqlite3_step(stmt) == SQLITE_ROW else { return nil }
        func text(_ i: Int32) -> String {
            guard let p = sqlite3_column_text(stmt, i) else { return "" }
            return String(cString: p)
        }
        return QueueJobRecord(
            id: Int(sqlite3_column_int(stmt, 0)),
            status: text(1),
            modelId: text(2),
            caption: text(3),
            lyrics: text(4),
            seed: Int(sqlite3_column_int64(stmt, 5)),
            paramsJson: text(6)
        )
    }

    private func _updateQueuedJob(id: Int, modelId: String, caption: String, lyrics: String,
                                  seed: Int, params: String) -> Bool {
        let sql = """
            UPDATE jobs
            SET model_id = ?, caption = ?, lyrics = ?, seed = ?, params = ?
            WHERE id = ? AND status = 'queued'
        """
        var stmt: OpaquePointer?
        let SQLITE_TRANSIENT = unsafeBitCast(-1, to: sqlite3_destructor_type.self)
        guard sqlite3_prepare_v2(db, sql, -1, &stmt, nil) == SQLITE_OK else {
            logDb(.error, "updateQueuedJob prepare failed", String(cString: sqlite3_errmsg(db)))
            return false
        }
        sqlite3_bind_text(stmt, 1, modelId, -1, SQLITE_TRANSIENT)
        sqlite3_bind_text(stmt, 2, caption, -1, SQLITE_TRANSIENT)
        sqlite3_bind_text(stmt, 3, lyrics, -1, SQLITE_TRANSIENT)
        sqlite3_bind_int64(stmt, 4, Int64(seed))
        sqlite3_bind_text(stmt, 5, params, -1, SQLITE_TRANSIENT)
        sqlite3_bind_int(stmt, 6, Int32(id))
        let rc = sqlite3_step(stmt)
        sqlite3_finalize(stmt)
        if rc != SQLITE_DONE {
            logDb(.error, "updateQueuedJob update failed", String(cString: sqlite3_errmsg(db)))
            return false
        }
        return sqlite3_changes(db) > 0
    }

    private func logDb(_ level: LogLevel, _ msg: String, _ detail: String = "") {
        Self.logger?(.db, level, msg, detail)
    }

    private static let fieldLabels: [String: String] = [
        "basic_attributes": "Basic Attributes",
        "emotional_progression": "Global Emotional Progression",
        "application_scenarios": "Application Scenarios & Imagery",
        "sonics_production": "Sonics & Production Profile",
        "vocal_gender_timbre": "Vocal Gender & Timbre",
        "vocal_style": "Vocal Style",
        "harmony_backing": "Harmony/Backing Vocals",
        "vocal_fx": "Vocal FX",
        "instrument_lifecycle": "Instrument Lifecycle Description (Primary/Secondary Layering)",
        "primary_layer": "Primary",
        "secondary_layer": "Secondary",
        "groove_foundation": "Groove & Foundation Progression",
        "embellishments": "Embellishments, Textures & Spatial FX"
    ]

    private func _fetchTemplates() -> [PromptTemplate] {
        func cText(_ s: OpaquePointer?, _ i: Int32) -> String {
            guard let p = sqlite3_column_text(s, i) else { return "" }
            return String(cString: p)
        }
        func cOptText(_ s: OpaquePointer?, _ i: Int32) -> String? {
            guard sqlite3_column_type(s, i) != SQLITE_NULL, let p = sqlite3_column_text(s, i) else { return nil }
            return String(cString: p)
        }

        // 1) All prompts, ordered by id.
        var results = [PromptTemplate]()
        var indexByPid = [Int: Int]()   // prompt id -> index in results
        let promptQuery = """
            SELECT id, title, genre, subgenre, source, format,
                   bpm, music_key, scale, vocal, pro_tip,
                   COALESCE(time_signature, '4/4'), vocal_register, mood_arc, core_palette, COALESCE(language, 'english'),
                   COALESCE(is_user, 0)
            FROM prompts
            ORDER BY id ASC
        """
        var stmt: OpaquePointer?
        if sqlite3_prepare_v2(db, promptQuery, -1, &stmt, nil) == SQLITE_OK {
            while sqlite3_step(stmt) == SQLITE_ROW {
                let pid = Int(sqlite3_column_int(stmt, 0))
                let timeSig = sqlite3_column_type(stmt, 11) != SQLITE_NULL ? cText(stmt, 11) : "4/4"
                let lang = sqlite3_column_type(stmt, 15) != SQLITE_NULL ? cText(stmt, 15) : "english"
                let pt = PromptTemplate(
                    id: String(pid),
                    title: cText(stmt, 1),
                    genre: cText(stmt, 2),
                    subgenre: cText(stmt, 3),
                    source: cText(stmt, 4),
                    format: cText(stmt, 5),
                    bpm: sqlite3_column_type(stmt, 6) != SQLITE_NULL ? Int(sqlite3_column_int(stmt, 6)) : nil,
                    key: cOptText(stmt, 7),
                    scale: cOptText(stmt, 8),
                    vocal: cText(stmt, 9),
                    time_signature: timeSig,
                    vocal_register: cOptText(stmt, 12),
                    mood_arc: cOptText(stmt, 13),
                    core_palette: cOptText(stmt, 14),
                    language: lang,
                    moods: [],
                    instruments: [],
                    tags: [],
                    caption: "",
                    caption_flat: "",
                    key_elements: [],
                    variations: [],
                    pro_tip: cText(stmt, 10),
                    is_user: sqlite3_column_int(stmt, 16) != 0
                )
                indexByPid[pid] = results.count
                results.append(pt)
            }
        }
        sqlite3_finalize(stmt)

        // 2) All segments, ordered by prompt_id then ordinal/id — merge into prompts in O(N).
        // Per-prompt caption assembly accumulators keyed by prompt id.
        var captionLines = [Int: [String]]()
        var flatText = [Int: String]()
        var keyEls = [Int: [String]]()
        var vars = [Int: [String]]()
        var lastSec = [Int: String]()
        let segQuery = """
            SELECT prompt_id, section, field, content
            FROM prompt_segments
            ORDER BY prompt_id ASC, ordinal ASC, id ASC
        """
        var segStmt: OpaquePointer?
        if sqlite3_prepare_v2(db, segQuery, -1, &segStmt, nil) == SQLITE_OK {
            while sqlite3_step(segStmt) == SQLITE_ROW {
                let pid = Int(sqlite3_column_int(segStmt, 0))
                guard indexByPid[pid] != nil else { continue }
                let sec = cText(segStmt, 1)
                let fld = cText(segStmt, 2)
                let val = cOptText(segStmt, 3) ?? ""

                if sec == "raw" && fld == "flat" {
                    flatText[pid] = val
                } else if sec == "raw" && fld == "key_elements" {
                    keyEls[pid, default: []].append(val)
                } else if sec == "raw" && fld == "variations" {
                    vars[pid, default: []].append(val)
                } else {
                    if lastSec[pid] != sec {
                        let secHeader = sec == "global_metadata" ? "Global Metadata" : (sec == "vocal_details" ? "Vocal Details" : "Arrangement")
                        captionLines[pid, default: []].append(secHeader)
                        lastSec[pid] = sec
                    }
                    let label = Self.fieldLabels[fld] ?? fld
                    if val.isEmpty {
                        captionLines[pid, default: []].append("\(label):")
                    } else {
                        captionLines[pid, default: []].append("\(label): \(val)")
                    }
                }
            }
        }
        sqlite3_finalize(segStmt)

        // 3) All keyword links, ordered by prompt_id.
        let kwQuery = """
            SELECT pk.prompt_id, k.term, k.kind
            FROM prompt_keywords pk
            JOIN keywords k ON k.id = pk.keyword_id
            ORDER BY pk.prompt_id ASC
        """
        var kwStmt: OpaquePointer?
        if sqlite3_prepare_v2(db, kwQuery, -1, &kwStmt, nil) == SQLITE_OK {
            while sqlite3_step(kwStmt) == SQLITE_ROW {
                let pid = Int(sqlite3_column_int(kwStmt, 0))
                guard let idx = indexByPid[pid] else { continue }
                let term = cText(kwStmt, 1)
                let kind = cText(kwStmt, 2)
                if kind == "instrument" { results[idx].instruments.append(term) }
                else if kind == "mood" || kind == "modifier" { results[idx].moods.append(term) }
                else if kind == "tag" || kind == "scenario" || kind == "genre" { results[idx].tags.append(term) }
            }
        }
        sqlite3_finalize(kwStmt)

        // Assemble caption/segment-derived fields per prompt.
        for (pid, idx) in indexByPid {
            let lines = captionLines[pid] ?? []
            let flat = (flatText[pid] ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
            if !lines.isEmpty {
                results[idx].caption = lines.joined(separator: "\n")
            } else {
                results[idx].caption = flat
            }
            results[idx].caption_flat = flat
            results[idx].key_elements = keyEls[pid] ?? []
            results[idx].variations = vars[pid] ?? []
        }

        logDb(.debug, "Fetched prompt templates", "count=\(results.count)")
        return results
    }

    private func _fetchKeywords() -> [Keyword] {
        var results = [Keyword]()
        let query = "SELECT term, kind, uses FROM keywords WHERE uses >= 1 ORDER BY uses DESC, term ASC"
        var stmt: OpaquePointer?
        if sqlite3_prepare_v2(db, query, -1, &stmt, nil) == SQLITE_OK {
            while sqlite3_step(stmt) == SQLITE_ROW {
                results.append(Keyword(
                    term: String(cString: sqlite3_column_text(stmt, 0)),
                    count: Int(sqlite3_column_int(stmt, 2)),
                    kind: String(cString: sqlite3_column_text(stmt, 1))
                ))
            }
        }
        sqlite3_finalize(stmt)
        logDb(.debug, "Fetched keywords", "count=\(results.count)")
        return results
    }

    private func _hasGenerationColumn(_ name: String) -> Bool {
        var stmt: OpaquePointer?
        defer { sqlite3_finalize(stmt) }
        guard sqlite3_prepare_v2(db, "SELECT 1 FROM pragma_table_info('generations') WHERE name=?", -1, &stmt, nil) == SQLITE_OK else { return false }
        let transient = unsafeBitCast(-1, to: sqlite3_destructor_type.self)
        sqlite3_bind_text(stmt, 1, name, -1, transient)
        return sqlite3_step(stmt) == SQLITE_ROW
    }

    public func songwriterLocalState() -> SongwriterLocalState { queue.sync { _songwriterLocalState() } }

    private func _songwriterLocalState() -> SongwriterLocalState {
        var state = SongwriterLocalState()
        var stmt: OpaquePointer?
        // songwriter_id arrived in schema v9; older databases have no linked renders.
        if _hasGenerationColumn("songwriter_id"),
           sqlite3_prepare_v2(db, "SELECT songwriter_id, songwriter_revision FROM generations WHERE songwriter_id IS NOT NULL",
                              -1, &stmt, nil) == SQLITE_OK {
            while sqlite3_step(stmt) == SQLITE_ROW {
                guard let id = sqlite3_column_text(stmt, 0) else { continue }
                let revision = sqlite3_column_type(stmt, 1) == SQLITE_NULL ? -1 : Int(sqlite3_column_int64(stmt, 1))
                state.generated[String(cString: id), default: []].insert(revision)
            }
        }
        sqlite3_finalize(stmt)
        stmt = nil
        let jobs = """
            SELECT json_extract(params, '$.songwriter_id'), json_extract(params, '$.songwriter_revision')
            FROM jobs WHERE status IN ('queued', 'running') AND json_valid(params)
        """
        if sqlite3_prepare_v2(db, jobs, -1, &stmt, nil) == SQLITE_OK {
            while sqlite3_step(stmt) == SQLITE_ROW {
                guard let id = sqlite3_column_text(stmt, 0), sqlite3_column_type(stmt, 1) != SQLITE_NULL else { continue }
                state.queued.insert("\(String(cString: id)):\(sqlite3_column_int64(stmt, 1))")
            }
        } else {
            logDb(.error, "Could not read queued Songwriter takes", String(cString: sqlite3_errmsg(db)))
        }
        sqlite3_finalize(stmt)
        return state
    }

    /// The Songwriter song a render came from: id, take, title and genre from its job's
    /// params, else the id and take stored on the generation row.
    public struct SongwriterLink: Equatable {
        public let id: String
        public let revision: Int
        public let title: String?
        public let genre: String?
        public let subgenre: String?
    }

    public func songwriterLink(generationId: String) -> SongwriterLink? {
        queue.sync { _songwriterLink(generationId: generationId) }
    }

    private func _songwriterLink(generationId: String) -> SongwriterLink? {
        guard _hasGenerationColumn("songwriter_id"), let rowId = Int64(generationId) else { return nil }
        let sql = """
            SELECT COALESCE(json_extract(j.params, '$.songwriter_id'), g.songwriter_id),
                   COALESCE(json_extract(j.params, '$.songwriter_revision'), g.songwriter_revision),
                   json_extract(j.params, '$.songwriter_title'),
                   json_extract(j.params, '$.genre'), json_extract(j.params, '$.subgenre')
            FROM generations g LEFT JOIN jobs j ON j.id = g.job_id AND json_valid(j.params)
            WHERE g.id = ?
        """
        var stmt: OpaquePointer?
        defer { sqlite3_finalize(stmt) }
        guard sqlite3_prepare_v2(db, sql, -1, &stmt, nil) == SQLITE_OK else {
            logDb(.error, "Could not read the Songwriter link", String(cString: sqlite3_errmsg(db)))
            return nil
        }
        sqlite3_bind_int64(stmt, 1, rowId)
        guard sqlite3_step(stmt) == SQLITE_ROW,
              sqlite3_column_type(stmt, 1) != SQLITE_NULL,
              let id = sqlite3_column_text(stmt, 0) else { return nil }
        func optText(_ i: Int32) -> String? {
            guard let p = sqlite3_column_text(stmt, i) else { return nil }
            let value = String(cString: p)
            return value.isEmpty ? nil : value
        }
        return SongwriterLink(id: String(cString: id), revision: Int(sqlite3_column_int64(stmt, 1)),
                              title: optText(2), genre: optText(3), subgenre: optText(4))
    }

    private func _fetchGenerations(limit: Int) -> [GenerationHistoryItem] {
        var results = [GenerationHistoryItem]()
        let hasEvaluationTable: Bool = {
            var check: OpaquePointer?
            defer { sqlite3_finalize(check) }
            guard sqlite3_prepare_v2(
                db,
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='songbench_evaluations'",
                -1, &check, nil
            ) == SQLITE_OK else { return false }
            return sqlite3_step(check) == SQLITE_ROW
        }()
        let evaluationColumns = hasEvaluationTable
            ? "e.status, e.melody, e.arrangement, e.musicality, e.vocal, e.instrumental, e.mixing, e.structure, e.overall, e.device, e.evaluator_version, e.elapsed_sec, e.error, e.created_at, e.updated_at"
            : "NULL, NULL, NULL, NULL, NULL, NULL, NULL, NULL, NULL, NULL, NULL, NULL, NULL, NULL, NULL"
        let evaluationJoin = hasEvaluationTable
            ? "LEFT JOIN songbench_evaluations e ON e.generation_id = g.id"
            : ""
        // The analysis column arrived in schema v10; tolerate older DBs that lack it.
        let hasAnalysisColumn = _hasGenerationColumn("analysis")
        let analysisColumn = hasAnalysisColumn ? "g.analysis" : "NULL"
        let ratingColumn = _hasGenerationColumn("user_rating") ? "g.user_rating" : "NULL"
        let titleColumn = _hasGenerationColumn("title") ? "g.title" : "NULL"
        let audioDurationColumn = _hasGenerationColumn("audio_duration") ? "g.audio_duration" : "NULL"
        let loraColumn = _hasGenerationColumn("lora") ? "g.lora" : "NULL"
        let query = """
            SELECT g.id, g.model_id, g.caption, g.lyrics, g.seed, g.duration, g.steps,
                   g.format, g.output_file, g.sidecar_file, g.size_mb, g.elapsed_sec,
                   g.created_at, g.guidance, \(evaluationColumns), \(analysisColumn), \(ratingColumn),
                   \(titleColumn), \(audioDurationColumn), \(loraColumn),
                   json_extract(j.params, '$.options.time_wish_sec')
            FROM generations g
            LEFT JOIN jobs j ON j.id = g.job_id AND json_valid(j.params)
            \(evaluationJoin)
            ORDER BY g.created_at DESC
            LIMIT ?
        """
        var stmt: OpaquePointer?
        if sqlite3_prepare_v2(db, query, -1, &stmt, nil) == SQLITE_OK {
            sqlite3_bind_int(stmt, 1, Int32(limit))
            let fmt = DateFormatter()
            fmt.dateFormat = "yyyy-MM-dd HH:mm:ss"

            while sqlite3_step(stmt) == SQLITE_ROW {
                func text(_ i: Int32) -> String {
                    guard let p = sqlite3_column_text(stmt, i) else { return "" }
                    return String(cString: p)
                }
                func optText(_ i: Int32) -> String? {
                    guard sqlite3_column_type(stmt, i) != SQLITE_NULL,
                          let p = sqlite3_column_text(stmt, i) else { return nil }
                    return String(cString: p)
                }

                let id = String(sqlite3_column_int64(stmt, 0))
                let modelId = text(1)
                let cap = text(2)
                let lyr = text(3)
                let seed = Int(sqlite3_column_int64(stmt, 4))
                let dur = sqlite3_column_double(stmt, 5)
                let st = Int(sqlite3_column_int(stmt, 6))
                let format = text(7)
                let outFile = text(8)
                let sidecar = optText(9)
                let sizeMb = sqlite3_column_double(stmt, 10)
                let elapsed = sqlite3_column_double(stmt, 11)
                let createdAt = sqlite3_column_double(stmt, 12)
                let dateStr = fmt.string(from: Date(timeIntervalSince1970: createdAt))

                let guidance = sqlite3_column_type(stmt, 13) != SQLITE_NULL ? sqlite3_column_double(stmt, 13) : 1.7
                let songbench: SongBenchEvaluation?
                if sqlite3_column_type(stmt, 14) != SQLITE_NULL {
                    func optDouble(_ i: Int32) -> Double? {
                        sqlite3_column_type(stmt, i) == SQLITE_NULL ? nil : sqlite3_column_double(stmt, i)
                    }
                    songbench = SongBenchEvaluation(
                        generationId: Int(sqlite3_column_int64(stmt, 0)),
                        status: text(14),
                        melody: optDouble(15),
                        arrangement: optDouble(16),
                        musicality: optDouble(17),
                        vocal: optDouble(18),
                        instrumental: optDouble(19),
                        mixing: optDouble(20),
                        structure: optDouble(21),
                        overall: optDouble(22),
                        device: optText(23),
                        evaluatorVersion: text(24),
                        elapsedSec: sqlite3_column_double(stmt, 25),
                        error: optText(26),
                        createdAt: sqlite3_column_double(stmt, 27),
                        updatedAt: sqlite3_column_double(stmt, 28)
                    )
                } else {
                    songbench = nil
                }
                let analysis: TrackAnalysis? = {
                    guard let json = optText(29) else { return nil }
                    let parsed = TrackAnalysis.parse(json)
                    return (parsed?.isEmpty ?? true) ? nil : parsed
                }()
                let title = optText(31)
                results.append(GenerationHistoryItem(
                    id: id,
                    timestamp: dateStr,
                    model: modelId,
                    caption: cap,
                    lyrics: lyr,
                    duration: dur,
                    steps: st,
                    guidance: guidance,
                    seed: seed,
                    output_file: outFile,
                    sidecar_file: sidecar,
                    format: format,
                    size_mb: sizeMb,
                    elapsed_sec: elapsed,
                    songbench: songbench,
                    analysis: analysis,
                    user_rating: sqlite3_column_type(stmt, 30) == SQLITE_NULL ? nil : sqlite3_column_double(stmt, 30),
                    title: title,
                    audio_duration: sqlite3_column_type(stmt, 32) == SQLITE_NULL ? nil : sqlite3_column_double(stmt, 32),
                    lora: optText(33).flatMap { try? JSONDecoder().decode(MusicLoRAUse.self, from: Data($0.utf8)) }
                ))
                results[results.count - 1].timeWishSeconds = sqlite3_column_type(stmt, 34) == SQLITE_NULL
                    ? nil : sqlite3_column_double(stmt, 34)
            }
        }
        logDb(.debug, "Fetched generations history", "count=\(results.count) limit=\(limit)")
        sqlite3_finalize(stmt)
        return results
    }

    /// Median (elapsed_sec / duration) across the last 20 successful generations for a model.
    private func _calibratedSecPerAudioSec(modelId: String) -> Double? {
        var ratios: [Double] = []
        var stmt: OpaquePointer?
        let q = """
            SELECT elapsed_sec, duration FROM generations
            WHERE model_id = ? AND elapsed_sec > 0 AND duration > 0
            ORDER BY created_at DESC LIMIT 20
        """
        if sqlite3_prepare_v2(db, q, -1, &stmt, nil) == SQLITE_OK {
            sqlite3_bind_text(stmt, 1, (modelId as NSString).utf8String, -1, nil)
            while sqlite3_step(stmt) == SQLITE_ROW {
                let elapsed = sqlite3_column_double(stmt, 0)
                let dur = sqlite3_column_double(stmt, 1)
                if dur > 0 { ratios.append(elapsed / dur) }
            }
        }
        sqlite3_finalize(stmt)
        guard !ratios.isEmpty else { return nil }
        ratios.sort()
        let mid = ratios.count / 2
        let median = ratios.count % 2 == 0 ? (ratios[mid - 1] + ratios[mid]) / 2.0 : ratios[mid]
        return median
    }

    private func _medianElapsed(modelId: String) -> Double? {
        var values: [Double] = []
        var stmt: OpaquePointer?
        let q = """
            SELECT elapsed_sec FROM generations
            WHERE model_id = ? AND elapsed_sec > 0
            ORDER BY created_at DESC LIMIT 20
        """
        if sqlite3_prepare_v2(db, q, -1, &stmt, nil) == SQLITE_OK {
            sqlite3_bind_text(stmt, 1, (modelId as NSString).utf8String, -1, nil)
            while sqlite3_step(stmt) == SQLITE_ROW {
                values.append(sqlite3_column_double(stmt, 0))
            }
        }
        sqlite3_finalize(stmt)
        guard !values.isEmpty else { return nil }
        values.sort()
        let mid = values.count / 2
        return values.count % 2 == 0 ? (values[mid - 1] + values[mid]) / 2.0 : values[mid]
    }
    private func _pendingJobCount() -> Int {
        var count = 0
        var stmt: OpaquePointer?
        if sqlite3_prepare_v2(db, "SELECT count(*) FROM jobs WHERE status IN ('queued', 'running')", -1, &stmt, nil) == SQLITE_OK {
            if sqlite3_step(stmt) == SQLITE_ROW {
                count = Int(sqlite3_column_int(stmt, 0))
            }
        }
        sqlite3_finalize(stmt)
        return count
    }

    private func _fetchQueueJobs() -> [QueueJobItem] {
        var jobs = [QueueJobItem]()
        let q = """
            SELECT id, batch_id, status, position, seed, caption, params, model_id, error
            FROM jobs WHERE status IN ('queued','running','error')
            ORDER BY CASE status WHEN 'running' THEN 0 WHEN 'queued' THEN 1 ELSE 2 END,
                     position ASC, id DESC
        """
        var stmt: OpaquePointer?
        if sqlite3_prepare_v2(db, q, -1, &stmt, nil) == SQLITE_OK {
            while sqlite3_step(stmt) == SQLITE_ROW {
                func text(_ i: Int32) -> String {
                    guard let p = sqlite3_column_text(stmt, i) else { return "" }
                    return String(cString: p)
                }
                let jid = Int(sqlite3_column_int(stmt, 0))
                func optText(_ i: Int32) -> String? {
                    guard sqlite3_column_type(stmt, i) != SQLITE_NULL,
                          let value = sqlite3_column_text(stmt, i) else { return nil }
                    return String(cString: value)
                }
                let batchId = text(1)
                let status = text(2)
                let pos = Int(sqlite3_column_int(stmt, 3))
                let seed = Int(sqlite3_column_int64(stmt, 4))
                let cap = text(5)
                let paramsJson = text(6)
                let model = text(7)

                var dur = 40.0
                var steps = 30
                var fmt = "mp3"
                var lora: MusicLoRAUse?
                var timeWishSeconds: Double?
                if let d = paramsJson.data(using: .utf8),
                   let obj = try? JSONSerialization.jsonObject(with: d) as? [String: Any] {
                    dur = obj["duration"] as? Double ?? 40.0
                    timeWishSeconds = (obj["options"] as? [String: Any])?["time_wish_sec"] as? Double
                    steps = obj["steps"] as? Int ?? 30
                    fmt = obj["format"] as? String ?? "mp3"
                    if let value = obj["lora"], let data = try? JSONSerialization.data(withJSONObject: value) {
                        lora = try? JSONDecoder().decode(MusicLoRAUse.self, from: data)
                    }
                }

                let title = cap.trimmingCharacters(in: .whitespacesAndNewlines).components(separatedBy: .newlines).first ?? "Queued Song"

                jobs.append(QueueJobItem(
                    id: jid,
                    batchId: batchId,
                    status: status,
                    position: pos,
                    seed: seed,
                    duration: dur,
                    steps: steps,
                    format: fmt,
                    title: String(title.prefix(60)),
                    modelId: model,
                    model: model.components(separatedBy: ":").last ?? model,
                    error: optText(8), lora: lora
                ))
                jobs[jobs.count - 1].timeWishSeconds = timeWishSeconds
            }
        }
        sqlite3_finalize(stmt)
        return jobs
    }

    private func _cancelJob(id: Int) {
        let q = "UPDATE jobs SET status='cancelled', finished_at=COALESCE(finished_at, ?) WHERE id=? AND status IN ('queued','running','error')"
        var stmt: OpaquePointer?
        if sqlite3_prepare_v2(db, q, -1, &stmt, nil) == SQLITE_OK {
            sqlite3_bind_double(stmt, 1, Date().timeIntervalSince1970)
            sqlite3_bind_int(stmt, 2, Int32(id))
            sqlite3_step(stmt)
        }
        sqlite3_finalize(stmt)
        logDb(.info, "Cancelled job #\(id)", "job_id=\(id)")
    }
    private func _deleteGeneration(id: String) {
        var stmt: OpaquePointer?
        if sqlite3_prepare_v2(db, "DELETE FROM generations WHERE id = ?", -1, &stmt, nil) == SQLITE_OK {
            sqlite3_bind_text(stmt, 1, (id as NSString).utf8String, -1, nil)
            sqlite3_step(stmt)
        }
        sqlite3_finalize(stmt)
        logDb(.info, "Deleted generation #\(id)", "id=\(id)")
    }

    private func _dismissFailedJobs() {
        sqlite3_exec(db, "UPDATE jobs SET status='cancelled' WHERE status='error';", nil, nil, nil)
        logDb(.info, "Dismissed failed jobs", "")
    }

    private func _clearQueue() {
        sqlite3_exec(db, "UPDATE jobs SET status='cancelled', finished_at=strftime('%s', 'now') WHERE status IN ('queued','running','error');", nil, nil, nil)
        logDb(.info, "Cleared pending queue", "")
    }

    private func _requeueRunningJobs() {
        sqlite3_exec(db, "UPDATE jobs SET status='queued', started_at=NULL, progress=0.0 WHERE status='running';", nil, nil, nil)
        logDb(.info, "Requeued interrupted jobs", "")
    }

    private func _fetchLyrics(forPromptId pidStr: String?) -> [LyricSet] {
        var results = [LyricSet]()
        let query: String
        if let pidStr = pidStr, let pid = Int(pidStr) {
            query = """
                SELECT l.id, l.title, l.structure, l.body, l.language, l.genre_affinity, l.is_user
                FROM lyrics l
                JOIN prompt_lyrics pl ON pl.lyric_id = l.id
                WHERE pl.prompt_id = \(pid)
                UNION
                SELECT id, title, structure, body, language, genre_affinity, is_user
                FROM lyrics
                WHERE is_user = 1
                ORDER BY is_user DESC, id ASC
            """
        } else {
            query = "SELECT id, title, structure, body, language, genre_affinity, is_user FROM lyrics ORDER BY is_user DESC, id ASC"
        }

        var stmt: OpaquePointer?
        if sqlite3_prepare_v2(db, query, -1, &stmt, nil) == SQLITE_OK {
            while sqlite3_step(stmt) == SQLITE_ROW {
                func text(_ i: Int32) -> String {
                    guard let p = sqlite3_column_text(stmt, i) else { return "" }
                    return String(cString: p)
                }
                let lid = Int(sqlite3_column_int(stmt, 0))
                let title = text(1)
                let structDesc = text(2)
                let body = text(3)
                let lang = text(4)
                let genreAffinity = text(5)
                let isUser = sqlite3_column_int(stmt, 6) != 0
                results.append(LyricSet(
                    id: lid,
                    title: title,
                    structure: structDesc,
                    body: body,
                    language: lang,
                    genre_affinity: genreAffinity,
                    is_user: isUser
                ))
            }
        }
        sqlite3_finalize(stmt)
        logDb(.debug, "Fetched lyric sets", "count=\(results.count) prompt_id=\(pidStr ?? "all")")
        return results
    }

    private func _saveTemplate(
        title: String,
        genre: String,
        subgenre: String,
        bpm: Int?,
        key: String?,
        scale: String?,
        vocal: String,
        time_signature: String,
        vocal_register: String?,
        language: String,
        pro_tip: String,
        caption: String,
        moods: [String],
        instruments: [String],
        tags: [String]
    ) -> Int {
        let now = Date().timeIntervalSince1970
        let cleanTitle = title.lowercased().components(separatedBy: CharacterSet.alphanumerics.inverted).filter { !$0.isEmpty }.joined(separator: "_")
        let slug = "user_\(cleanTitle.isEmpty ? "preset" : cleanTitle)_\(Int(now))"

        let ins = """
            INSERT INTO prompts (
                slug, title, genre, subgenre, source, format, bpm, music_key, scale, vocal, pro_tip,
                is_user, is_favorite, created_at, updated_at, time_signature, vocal_register, mood_arc, core_palette, language
            ) VALUES (?, ?, ?, ?, 'User', 'adapted', ?, ?, ?, ?, ?, 1, 0, ?, ?, ?, ?, NULL, NULL, ?)
        """

        var stmt: OpaquePointer?
        var newId = 0
        if sqlite3_prepare_v2(db, ins, -1, &stmt, nil) == SQLITE_OK {
            sqlite3_bind_text(stmt, 1, (slug as NSString).utf8String, -1, nil)
            sqlite3_bind_text(stmt, 2, (title as NSString).utf8String, -1, nil)
            sqlite3_bind_text(stmt, 3, (genre as NSString).utf8String, -1, nil)
            sqlite3_bind_text(stmt, 4, (subgenre as NSString).utf8String, -1, nil)

            if let bpm = bpm {
                sqlite3_bind_int(stmt, 5, Int32(bpm))
            } else {
                sqlite3_bind_null(stmt, 5)
            }

            if let key = key, !key.isEmpty {
                sqlite3_bind_text(stmt, 6, (key as NSString).utf8String, -1, nil)
            } else {
                sqlite3_bind_null(stmt, 6)
            }

            if let scale = scale, !scale.isEmpty {
                sqlite3_bind_text(stmt, 7, (scale as NSString).utf8String, -1, nil)
            } else {
                sqlite3_bind_null(stmt, 7)
            }

            sqlite3_bind_text(stmt, 8, (vocal as NSString).utf8String, -1, nil)
            sqlite3_bind_text(stmt, 9, (pro_tip as NSString).utf8String, -1, nil)
            sqlite3_bind_double(stmt, 10, now)
            sqlite3_bind_double(stmt, 11, now)
            sqlite3_bind_text(stmt, 12, (time_signature.isEmpty ? "4/4" : time_signature as NSString).utf8String, -1, nil)

            if let vr = vocal_register, !vr.isEmpty {
                sqlite3_bind_text(stmt, 13, (vr as NSString).utf8String, -1, nil)
            } else {
                sqlite3_bind_null(stmt, 13)
            }

            sqlite3_bind_text(stmt, 14, (language.isEmpty ? "english" : language as NSString).utf8String, -1, nil)

            if sqlite3_step(stmt) == SQLITE_DONE {
                newId = Int(sqlite3_last_insert_rowid(db))
            }
        }
        sqlite3_finalize(stmt)

        guard newId > 0 else {
            logDb(.error, "Failed to insert template '\(title)'")
            return 0
        }

        var segStmt: OpaquePointer?
        let segIns = "INSERT INTO prompt_segments (prompt_id, section, field, ordinal, content, enabled) VALUES (?, 'raw', 'flat', 0, ?, 1)"
        if sqlite3_prepare_v2(db, segIns, -1, &segStmt, nil) == SQLITE_OK {
            sqlite3_bind_int(segStmt, 1, Int32(newId))
            sqlite3_bind_text(segStmt, 2, (caption as NSString).utf8String, -1, nil)
            sqlite3_step(segStmt)
        }
        sqlite3_finalize(segStmt)

        let kwItems: [(String, String)] = moods.map { ($0, "mood") } +
                                          instruments.map { ($0, "instrument") } +
                                          tags.map { ($0, "tag") }

        for (rawTerm, kind) in kwItems {
            let term = rawTerm.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
            guard !term.isEmpty else { continue }

            var kwInsStmt: OpaquePointer?
            if sqlite3_prepare_v2(db, "INSERT OR IGNORE INTO keywords (term, kind, uses) VALUES (?, ?, 1)", -1, &kwInsStmt, nil) == SQLITE_OK {
                sqlite3_bind_text(kwInsStmt, 1, (term as NSString).utf8String, -1, nil)
                sqlite3_bind_text(kwInsStmt, 2, (kind as NSString).utf8String, -1, nil)
                sqlite3_step(kwInsStmt)
            }
            sqlite3_finalize(kwInsStmt)

            var kwIdStmt: OpaquePointer?
            var kwId = 0
            if sqlite3_prepare_v2(db, "SELECT id FROM keywords WHERE term = ?", -1, &kwIdStmt, nil) == SQLITE_OK {
                sqlite3_bind_text(kwIdStmt, 1, (term as NSString).utf8String, -1, nil)
                if sqlite3_step(kwIdStmt) == SQLITE_ROW {
                    kwId = Int(sqlite3_column_int(kwIdStmt, 0))
                }
            }
            sqlite3_finalize(kwIdStmt)

            if kwId > 0 {
                var linkStmt: OpaquePointer?
                if sqlite3_prepare_v2(db, "INSERT OR IGNORE INTO prompt_keywords (prompt_id, keyword_id) VALUES (?, ?)", -1, &linkStmt, nil) == SQLITE_OK {
                    sqlite3_bind_int(linkStmt, 1, Int32(newId))
                    sqlite3_bind_int(linkStmt, 2, Int32(kwId))
                    sqlite3_step(linkStmt)
                }
                sqlite3_finalize(linkStmt)
            }
        }

        logDb(.info, "Saved prompt template #\(newId)", "slug=\(slug) title=\(title)")
        return newId
    }

    private func _deleteTemplate(id: Int) {
        var stmt1: OpaquePointer?
        if sqlite3_prepare_v2(db, "DELETE FROM prompt_segments WHERE prompt_id = ?", -1, &stmt1, nil) == SQLITE_OK {
            sqlite3_bind_int(stmt1, 1, Int32(id))
            sqlite3_step(stmt1)
        }
        sqlite3_finalize(stmt1)

        var stmt2: OpaquePointer?
        if sqlite3_prepare_v2(db, "DELETE FROM prompt_keywords WHERE prompt_id = ?", -1, &stmt2, nil) == SQLITE_OK {
            sqlite3_bind_int(stmt2, 1, Int32(id))
            sqlite3_step(stmt2)
        }
        sqlite3_finalize(stmt2)

        var stmt3: OpaquePointer?
        if sqlite3_prepare_v2(db, "DELETE FROM prompt_lyrics WHERE prompt_id = ?", -1, &stmt3, nil) == SQLITE_OK {
            sqlite3_bind_int(stmt3, 1, Int32(id))
            sqlite3_step(stmt3)
        }
        sqlite3_finalize(stmt3)

        var stmt4: OpaquePointer?
        if sqlite3_prepare_v2(db, "DELETE FROM prompts WHERE id = ?", -1, &stmt4, nil) == SQLITE_OK {
            sqlite3_bind_int(stmt4, 1, Int32(id))
            sqlite3_step(stmt4)
        }
        sqlite3_finalize(stmt4)

        logDb(.info, "Deleted prompt template #\(id)", "id=\(id)")
    }
}
