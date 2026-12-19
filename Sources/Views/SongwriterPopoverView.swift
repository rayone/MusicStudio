import SwiftUI

public struct SongwriterPopoverView: View {
    @ObservedObject var vm: StudioViewModel
    @State private var query = ""
    @State private var statusFilter: StatusFilter = .toGenerate
    @State private var sortColumn: SortColumn = .timestamp
    @State private var sortAscending = false
    @State private var hoveredRowId: String?
    @State private var list = ListModel()
    @State private var pendingQueue: PendingQueue?
    @State private var pendingDeletion: SongwriterSongSummary?
    @State private var deletionError: String?

    private enum SortColumn {
        case timestamp, title, status, genre, bpm, key, meter, type, duration, abc
    }

    /// Status filter. By default the list shows takes not yet rendered at their current
    /// revision: new takes plus takes edited in Songwriter since their last render.
    private enum StatusFilter: CaseIterable {
        case toGenerate, queued, generated, all

        var label: String {
            switch self {
            case .toGenerate: "Not generated"
            case .queued: "Queued"
            case .generated: "Generated"
            case .all: "All"
            }
        }

        func matches(_ status: SongwriterTakeStatus) -> Bool {
            switch self {
            case .toGenerate: status == .notGenerated || status == .changed
            case .queued: status == .queued
            case .generated: status == .generated
            case .all: true
            }
        }
    }

    /// One display unit: a multi-take song's visible takes, shown as a group with a
    /// single "Queue all" button, or one standalone take.
    private struct TakeGroup: Identifiable {
        let id: String
        let takes: [SongwriterSongSummary]
        var isMultiTake: Bool { takes[0].takeCount > 1 }
    }

    /// The filtered, sorted, grouped list. Rebuilt only when its inputs change, never on
    /// a redraw, so hovering or scrolling thousands of takes stays cheap. Statuses and
    /// parsed dates are recomputed only when the songs or local library change.
    private struct ListModel {
        var version = -1
        var statuses: [String: SongwriterTakeStatus] = [:]
        var dates: [String: Date] = [:]
        /// Raw server timestamp -> parsed date, reused across status refreshes.
        var parsedDates: [String: Date] = [:]
        var visible: [SongwriterSongSummary] = []
        var groups: [TakeGroup] = []
        var counts: [StatusFilter: Int] = [:]
        /// Visible takes that are not already queued: what the header "Queue all" adds.
        var queueableCount = 0
    }

    /// Sort input with every key precomputed, so comparisons never rebuild ids or look up dates.
    private struct Entry {
        let song: SongwriterSongSummary
        let uid: String
        let date: Date
        let status: SongwriterTakeStatus
    }

    private struct ListKey: Equatable {
        let version: Int
        let query: String
        let filter: StatusFilter
        let sortColumn: SortColumn
        let sortAscending: Bool
    }

    private var listKey: ListKey {
        ListKey(version: vm.songwriterListVersion, query: query, filter: statusFilter,
                sortColumn: sortColumn, sortAscending: sortAscending)
    }

    /// A new result set starts at the top. Status refreshes keep the scroll position.
    private var scrollIdentity: String { "\(statusFilter)|\(sortColumn)|\(sortAscending)|\(query)" }

    private struct PendingQueue: Identifiable {
        let id = UUID()
        let takes: [SongwriterSongSummary]
        let label: String
    }

    /// Batches larger than this ask for confirmation before queueing.
    private static let confirmThreshold = 25

    /// The takes a queue button adds: exactly the ones given, minus takes already queued.
    private func queueable(_ takes: [SongwriterSongSummary]) -> [SongwriterSongSummary] {
        takes.filter { list.statuses[$0.uniqueId] != .queued }
    }

    private func queue(_ takes: [SongwriterSongSummary], label: String, confirmed: Bool = false) {
        let items = queueable(takes)
        guard !items.isEmpty else { return }
        if items.count > Self.confirmThreshold && !confirmed {
            pendingQueue = PendingQueue(takes: items, label: label)
            return
        }
        vm.queueSongs(items.map { (id: $0.id, revision: $0.revision, title: $0.title) }, label: label)
    }

    /// Rebuilds the cached list from the current songs, local library state, search,
    /// filter and sort. Called only when one of those inputs changes.
    private func rebuildList() {
        var model = list
        let songs = vm.songwriterSongs
        if model.version != vm.songwriterListVersion {
            let state = vm.songwriterLocalState
            var statuses = [String: SongwriterTakeStatus](minimumCapacity: songs.count)
            var dates = [String: Date](minimumCapacity: songs.count)
            var parsed = [String: Date](minimumCapacity: songs.count)
            for song in songs {
                let uid = song.uniqueId
                guard statuses[uid] == nil else { continue }
                statuses[uid] = state.status(of: song.id, revision: song.revision)
                let raw = song.created_at ?? song.updated_at
                let date = parsed[raw] ?? model.parsedDates[raw] ?? Self.parseDate(raw) ?? .distantPast
                parsed[raw] = date
                dates[uid] = date
            }
            model.version = vm.songwriterListVersion
            model.statuses = statuses
            model.dates = dates
            model.parsedDates = parsed
        }
        let needle = query.trimmingCharacters(in: .whitespaces)
        var counts: [StatusFilter: Int] = [:]
        var entries: [Entry] = []
        entries.reserveCapacity(songs.count)
        var seen = Set<String>(minimumCapacity: songs.count)
        for song in songs {
            let uid = song.uniqueId
            guard seen.insert(uid).inserted, needle.isEmpty || matches(song, needle) else { continue }
            let status = model.statuses[uid] ?? .notGenerated
            for filter in StatusFilter.allCases where filter.matches(status) {
                counts[filter, default: 0] += 1
            }
            if statusFilter.matches(status) {
                entries.append(Entry(song: song, uid: uid, date: model.dates[uid] ?? .distantPast, status: status))
            }
        }
        entries.sort(by: ordered)
        // Multi-take songs become one group at the position of their first visible take.
        var order: [String] = []
        var buckets: [String: [SongwriterSongSummary]] = [:]
        for entry in entries {
            let take = entry.song
            let key = take.takeCount > 1 ? "group:\(take.takeGroup)" : "take:\(entry.uid)"
            if buckets[key] == nil { order.append(key) }
            buckets[key, default: []].append(take)
        }
        model.visible = entries.map(\.song)
        model.groups = order.map { TakeGroup(id: $0, takes: buckets[$0]!) }
        model.counts = counts
        model.queueableCount = entries.reduce(0) { $0 + ($1.status == .queued ? 0 : 1) }
        list = model
    }

    private func matches(_ song: SongwriterSongSummary, _ needle: String) -> Bool {
        song.title.localizedCaseInsensitiveContains(needle) ||
            song.summary.localizedCaseInsensitiveContains(needle) ||
            song.genre.localizedCaseInsensitiveContains(needle) ||
            song.subgenre.localizedCaseInsensitiveContains(needle) ||
            (song.key ?? "").localizedCaseInsensitiveContains(needle) ||
            String(song.bpm ?? 0).contains(needle) ||
            "take \(song.takeNumber)".localizedCaseInsensitiveContains(needle)
    }

    private static func statusRank(_ status: SongwriterTakeStatus) -> Int {
        switch status {
        case .notGenerated: 0
        case .changed: 1
        case .queued: 2
        case .generated: 3
        }
    }

    private func ordered(_ lhs: Entry, _ rhs: Entry) -> Bool {
        func compare<T: Comparable>(_ left: T, _ right: T) -> ComparisonResult {
            left == right ? .orderedSame : (left < right ? .orderedAscending : .orderedDescending)
        }
        let a = lhs.song, b = rhs.song
        let comparison: ComparisonResult
        switch sortColumn {
        case .timestamp:
            comparison = compare(lhs.date, rhs.date)
        case .title:
            let byTitle = a.title.localizedStandardCompare(b.title)
            comparison = byTitle == .orderedSame ? compare(a.takeNumber, b.takeNumber) : byTitle
        case .status:
            comparison = compare(Self.statusRank(lhs.status), Self.statusRank(rhs.status))
        case .genre:
            comparison = a.genre.localizedStandardCompare(b.genre)
        case .bpm:
            comparison = compare(a.bpm ?? 0, b.bpm ?? 0)
        case .key:
            comparison = (a.key ?? "").localizedStandardCompare(b.key ?? "")
        case .meter:
            comparison = (a.time_signature ?? "").localizedStandardCompare(b.time_signature ?? "")
        case .type:
            comparison = compare(a.instrumental ? 1 : 0, b.instrumental ? 1 : 0)
        case .duration:
            comparison = compare(a.duration_hint_sec ?? 0, b.duration_hint_sec ?? 0)
        case .abc:
            comparison = compare(a.has_abc == true ? 1 : 0, b.has_abc == true ? 1 : 0)
        }
        if comparison == .orderedSame { return lhs.uid < rhs.uid }
        return sortAscending ? comparison == .orderedAscending : comparison == .orderedDescending
    }

    public var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            header
            searchField
            filterBar
            content
            footer
        }
        .padding(16)
        .frame(minWidth: 760, idealWidth: 1060, maxWidth: .infinity,
               minHeight: 440, idealHeight: 620, maxHeight: .infinity, alignment: .topLeading)
        .background(Theme.bgFloat)
        .resizableSheet(minWidth: 760, minHeight: 440)
        .onAppear {
            rebuildList()
            if vm.isSongwriterEnabled {
                vm.loadSongwriterSongs(allRevisions: true)
            }
        }
        .onChange(of: listKey) { _, _ in rebuildList() }
        .confirmationDialog(
            "Queue \(pendingQueue?.takes.count ?? 0) takes?",
            isPresented: Binding(get: { pendingQueue != nil }, set: { if !$0 { pendingQueue = nil } }),
            presenting: pendingQueue
        ) { pending in
            Button("Queue \(pending.takes.count) takes") {
                queue(pending.takes, label: pending.label, confirmed: true)
                pendingQueue = nil
            }
            Button("Cancel", role: .cancel) { pendingQueue = nil }
        } message: { pending in
            Text("This adds \(pending.takes.count) renders to the queue, using the current model and settings.")
        }
        .alert(
            pendingDeletion.map { $0.takeCount > 1 ? "Delete take \($0.takeNumber)?" : "Delete song?" } ?? "Delete song?",
            isPresented: Binding(get: { pendingDeletion != nil }, set: { if !$0 { pendingDeletion = nil } }),
            presenting: pendingDeletion
        ) { take in
            Button("Delete", role: .destructive) {
                Task {
                    do {
                        try await vm.deleteSongwriterSong(id: take.id)
                    } catch {
                        deletionError = error.localizedDescription
                    }
                }
            }
            Button("Cancel", role: .cancel) {}
        } message: { take in
            Text("This permanently deletes the selected entry for “\(take.title)” and its revisions from Songwriter. Local renders and queued jobs are not removed.")
        }
        .alert("Could not delete from Songwriter",
               isPresented: Binding(get: { deletionError != nil }, set: { if !$0 { deletionError = nil } })) {
            Button("OK", role: .cancel) {}
        } message: {
            Text(deletionError ?? "")
        }
    }

    private var header: some View {
        HStack(spacing: 8) {
            Image(systemName: "wand.and.stars").foregroundColor(Theme.purple)
            VStack(alignment: .leading, spacing: 1) {
                Text("SONGWRITER").font(Theme.smallBold).foregroundColor(Theme.fg)
                Text(SongwriterAPI.configuredBaseURL)
                    .font(.system(size: 9, design: .monospaced))
                    .foregroundColor(Theme.comment)
                    .lineLimit(1)
            }

            Spacer()

            let shown = list.queueableCount
            if shown > 0 {
                Button(action: { queue(list.visible, label: "\(shown) shown") }) {
                    HStack(spacing: 4) {
                        Image(systemName: "text.badge.plus").font(.system(size: 11))
                        Text("Queue all \(shown)").font(.system(size: 11, weight: .semibold))
                    }
                    .foregroundColor(Theme.green)
                    .padding(.horizontal, 9).padding(.vertical, 4)
                    .background(Theme.green.opacity(0.16)).cornerRadius(5)
                    .contentShape(Rectangle())
                }
                .buttonStyle(.plain)
                .help("Queue the \(shown) takes shown. Search and the status filter decide which; takes already queued are skipped.")
            }

            Button(action: { vm.loadSongwriterSongs(allRevisions: true) }) {
                if vm.isLoadingSongwriter {
                    ProgressView()
                        .controlSize(.small)
                        .frame(width: 28, height: 28)
                } else {
                    Image(systemName: "arrow.clockwise")
                        .frame(width: 28, height: 28)
                        .contentShape(Rectangle())
                }
            }
            .buttonStyle(.plain)
            .disabled(vm.isLoadingSongwriter)
            .help("Refresh ready songs")

            Button(action: {
                vm.showSongwriterPopover = false
                vm.settingsTab = .api
                vm.showSettingsSheet = true
            }) {
                Image(systemName: "gearshape.fill").frame(width: 28, height: 28).contentShape(Rectangle())
            }
            .buttonStyle(.plain)
            .foregroundColor(Theme.comment)
            .help("Songwriter connection settings")

            Button(action: { vm.showSongwriterPopover = false }) {
                Image(systemName: "xmark.circle.fill")
                    .font(.system(size: 15))
                    .frame(width: 28, height: 28)
                    .contentShape(Rectangle())
            }
            .buttonStyle(.plain)
            .foregroundColor(Theme.comment)
            .keyboardShortcut(.cancelAction)
            .help("Close Songwriter")
        }
    }

    private var searchField: some View {
        HStack(spacing: 8) {
            Image(systemName: "magnifyingglass")
                .foregroundColor(Theme.comment)
                .font(Theme.small)
            TextField("Search title, brief, genre, key, BPM, or take...", text: $query)
                .textFieldStyle(.plain)
                .font(Theme.body)
            if !query.isEmpty {
                Button(action: { query = "" }) {
                    Image(systemName: "xmark.circle.fill")
                        .foregroundColor(Theme.comment)
                        .font(Theme.small)
                }
                .buttonStyle(.plain)
            }
        }
        .padding(.horizontal, 8)
        .padding(.vertical, 6)
        .background(Theme.bgDark)
        .cornerRadius(6)
        .overlay(RoundedRectangle(cornerRadius: 6).stroke(Theme.border, lineWidth: 1))
        .disabled(vm.isLoadingSongwriter && vm.songwriterSongs.isEmpty)
    }

    /// Status filter chips with counts for the current search.
    private var filterBar: some View {
        HStack(spacing: 6) {
            ForEach(StatusFilter.allCases, id: \.self) { filter in
                let selected = statusFilter == filter
                Button(action: { statusFilter = filter }) {
                    HStack(spacing: 4) {
                        Text(filter.label)
                        Text("\(list.counts[filter] ?? 0)")
                            .monospacedDigit()
                            .foregroundColor(selected ? Theme.fg : Theme.comment)
                    }
                    .font(.system(size: 10, weight: .semibold))
                    .foregroundColor(selected ? Theme.purple : Theme.fgDark)
                    .padding(.horizontal, 8).padding(.vertical, 3)
                    .background(selected ? Theme.purple.opacity(0.18) : Theme.bgDark)
                    .cornerRadius(5)
                    .overlay(RoundedRectangle(cornerRadius: 5)
                        .stroke(selected ? Theme.purple.opacity(0.5) : Theme.border, lineWidth: 1))
                    .contentShape(Rectangle())
                }
                .buttonStyle(.plain)
            }
            Spacer()
        }
    }

    private func filteredEmptyState() -> some View {
        let searching = !query.trimmingCharacters(in: .whitespaces).isEmpty
        let matching = list.counts[.all] ?? 0
        guard matching > 0 else {
            return stateView(icon: "magnifyingglass", title: "No matching takes",
                             message: "Try a different title, summary, genre, key, or take.",
                             color: Theme.comment)
        }
        let title: String
        switch statusFilter {
        case .toGenerate: title = "Everything is generated"
        case .queued: title = "Nothing queued"
        case .generated: title = "Nothing generated yet"
        case .all: title = "No takes"
        }
        return stateView(icon: "checkmark.circle", title: title,
                         message: "\(matching) \(searching ? "matching " : "")take\(matching == 1 ? " is" : "s are") hidden by the \(statusFilter.label) filter.",
                         color: Theme.comment, primaryTitle: "Show all",
                         primaryAction: { statusFilter = .all })
    }

    @ViewBuilder
    private var content: some View {
        if !vm.isSongwriterEnabled {
            stateView(icon: "network.slash", title: "Songwriter Integration Disabled",
                      message: "Songwriter is disabled in Settings. Enable and configure the API endpoint to import ready songs.",
                      color: Theme.comment, primaryTitle: "Open Settings",
                      primaryAction: {
                          vm.showSongwriterPopover = false
                          vm.settingsTab = .api
                          vm.showSettingsSheet = true
                      })
        } else if vm.isLoadingSongwriter && vm.songwriterSongs.isEmpty {
            stateView(icon: "arrow.triangle.2.circlepath", title: "Connecting to Songwriter",
                      message: "Loading ready songs from \(SongwriterAPI.configuredBaseURL)…",
                      color: Theme.purple, showsProgress: true)
        } else if let error = vm.songwriterError, vm.songwriterSongs.isEmpty {
            stateView(icon: "exclamationmark.triangle.fill", title: "Songwriter unavailable",
                      message: error, color: Theme.red, primaryTitle: "Retry",
                      primaryAction: { vm.loadSongwriterSongs(allRevisions: true) }, secondaryTitle: "Settings",
                      secondaryAction: { vm.showSongwriterPopover = false; vm.settingsTab = .api; vm.showSettingsSheet = true })
        } else if vm.songwriterSongs.isEmpty {
            stateView(icon: "music.note.list", title: "No ready songs",
                      message: "Create or mark a song ready in Songwriter, then refresh.",
                      color: Theme.comment, primaryTitle: "Refresh",
                      primaryAction: { vm.loadSongwriterSongs(allRevisions: true) })
        } else if list.visible.isEmpty {
            filteredEmptyState()
        } else {
            VStack(spacing: 0) {
                tableHeader
                Divider().background(Theme.border)
                ScrollView {
                    LazyVStack(spacing: 0) {
                        ForEach(list.groups) { group in
                            if group.isMultiTake {
                                takeGroupView(group)
                            } else {
                                takeRow(group.takes[0])
                            }
                            Divider().background(Theme.border.opacity(0.45))
                        }
                    }
                }
                .id(scrollIdentity)
            }
            .background(Theme.bgDark.opacity(0.45))
            .cornerRadius(7)
            .overlay(RoundedRectangle(cornerRadius: 7).stroke(Theme.border, lineWidth: 1))
        }
    }

    // Column widths shared by the header and rows so everything lines up.
    private enum Col {
        static let crafted: CGFloat = 120
        static let title: CGFloat = 230
        static let status: CGFloat = 76
        static let genre: CGFloat = 110
        static let bpm: CGFloat = 44
        static let key: CGFloat = 56
        static let meter: CGFloat = 46
        static let type: CGFloat = 56
        static let length: CGFloat = 50
        static let abc: CGFloat = 40
        static let queue: CGFloat = 154
    }

    private var tableHeader: some View {
        HStack(spacing: 0) {
            sortHeader("Crafted", column: .timestamp, width: Col.crafted, alignment: .leading)
            sortHeader("Song & Take", column: .title, width: Col.title, alignment: .leading)
            sortHeader("Status", column: .status, width: Col.status, alignment: .leading)
            sortHeader("Genre", column: .genre, width: Col.genre, alignment: .leading)
            sortHeader("BPM", column: .bpm, width: Col.bpm, alignment: .center)
            sortHeader("Key", column: .key, width: Col.key, alignment: .center)
            sortHeader("Meter", column: .meter, width: Col.meter, alignment: .center)
            sortHeader("Type", column: .type, width: Col.type, alignment: .center)
            sortHeader("Length", column: .duration, width: Col.length, alignment: .center)
            sortHeader("ABC", column: .abc, width: Col.abc, alignment: .center)
            Text("")
                .frame(width: Col.queue, alignment: .trailing)
        }
        .padding(.horizontal, 10)
        .frame(height: 32)
        .background(Theme.bgDark)
    }

    private func sortHeader(_ title: String, column: SortColumn, width: CGFloat, alignment: Alignment) -> some View {
        Button(action: { toggleSort(column) }) {
            HStack(spacing: 3) {
                Text(title)
                if sortColumn == column {
                    Image(systemName: sortAscending ? "chevron.up" : "chevron.down")
                        .font(.system(size: 8, weight: .bold))
                }
            }
            .font(Theme.smallBold)
            .foregroundColor(sortColumn == column ? Theme.purple : Theme.comment)
            .frame(width: width, alignment: alignment)
            .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
    }

    // MARK: - Take row (one per take)

    private func takeRow(_ take: SongwriterSongSummary) -> some View {
        let rowId = take.uniqueId
        return HStack(spacing: 0) {
            // Crafted (local time)
            VStack(alignment: .leading, spacing: 2) {
                Text(timestampText(take))
                    .font(Theme.mono)
                    .foregroundColor(Theme.fg)
                    .lineLimit(1)
                Text(take.created_at == nil ? "Updated" : "Created")
                    .font(.system(size: 9))
                    .foregroundColor(take.created_at == nil ? Theme.yellow : Theme.comment)
            }
            .frame(width: Col.crafted, alignment: .leading)

            // Grouped takes show "Take N of M"; their group header carries the song title.
            VStack(alignment: .leading, spacing: 2) {
                HStack(spacing: 5) {
                    Text(take.takeCount > 1 ? "Take \(take.takeNumber) of \(take.takeCount)" : take.title)
                        .font(Theme.smallMedium)
                        .foregroundColor(Theme.fg)
                        .lineLimit(1)
                    if take.takeCount > 1 && take.takeNumber == take.takeCount {
                        Text("latest")
                            .font(.system(size: 9, weight: .semibold)).foregroundColor(Theme.green)
                    }
                }
                Text(take.summary)
                    .font(.system(size: 9))
                    .foregroundColor(Theme.comment)
                    .lineLimit(1)
            }
            .frame(width: Col.title, alignment: .leading)

            statusBadge(list.statuses[take.uniqueId] ?? .notGenerated)
                .frame(width: Col.status, alignment: .leading)

            // Genre / subgenre
            VStack(alignment: .leading, spacing: 1) {
                Text(take.genre.isEmpty ? "—" : take.genre)
                    .font(Theme.small)
                    .foregroundColor(Theme.fgDark)
                    .lineLimit(1)
                if !take.subgenre.isEmpty {
                    Text(take.subgenre)
                        .font(.system(size: 9))
                        .foregroundColor(Theme.comment)
                        .lineLimit(1)
                }
            }
            .frame(width: Col.genre, alignment: .leading)

            Text(take.bpm.map(String.init) ?? "—")
                .font(Theme.mono).foregroundColor(Theme.fg)
                .frame(width: Col.bpm, alignment: .center)

            // Key + scale
            VStack(spacing: 1) {
                Text(take.key ?? "—")
                    .font(Theme.small).foregroundColor(Theme.fgDark).lineLimit(1)
                if let scale = take.scale, !scale.isEmpty {
                    Text(scale)
                        .font(.system(size: 9)).foregroundColor(Theme.comment).lineLimit(1)
                }
            }
            .frame(width: Col.key, alignment: .center)

            Text(take.time_signature ?? "4/4")
                .font(Theme.mono).foregroundColor(Theme.comment)
                .frame(width: Col.meter, alignment: .center)

            Text(typeLabel(take))
                .font(.system(size: 9, weight: .semibold))
                .foregroundColor(take.instrumental ? Theme.cyan : Theme.purple)
                .padding(.horizontal, 6).padding(.vertical, 2)
                .background((take.instrumental ? Theme.cyan : Theme.purple).opacity(0.16))
                .cornerRadius(4)
                .frame(width: Col.type, alignment: .center)

            Text(durationText(take))
                .font(Theme.mono).foregroundColor(Theme.comment)
                .frame(width: Col.length, alignment: .center)

            Group {
                if take.has_abc == true {
                    Text("ABC")
                        .font(.system(size: 9, weight: .bold))
                        .foregroundColor(Theme.yellow)
                        .padding(.horizontal, 4).padding(.vertical, 1)
                        .background(Theme.yellow.opacity(0.18))
                        .cornerRadius(3)
                } else {
                    Text("—").font(Theme.mono).foregroundColor(Theme.comment.opacity(0.4))
                }
            }
            .frame(width: Col.abc, alignment: .center)

            // Per-row actions. Multi-take songs queue their visible takes from the group
            // header; each row queues or loads only its own take.
            HStack(spacing: 6) {
                let status = list.statuses[take.uniqueId] ?? .notGenerated
                Button(action: { queue([take], label: take.title) }) {
                    Text(status == .generated ? "Queue again" : "Queue").font(.system(size: 10, weight: .semibold))
                        .foregroundColor(Theme.green)
                        .padding(.horizontal, 7).padding(.vertical, 3)
                        .background(Theme.green.opacity(0.10)).cornerRadius(4)
                        .contentShape(Rectangle())
                }
                .buttonStyle(.plain)
                .disabled(status == .queued)
                .opacity(status == .queued ? 0.4 : 1)
                .help(status == .queued ? "Already in the render queue"
                      : "Queue " + (take.takeCount > 1 ? "Take \(take.takeNumber) of " : "") + take.title)

                Button(action: { vm.importSongwriterSong(take, revision: take.revision) }) {
                    Text("Load").font(.system(size: 10, weight: .semibold))
                        .foregroundColor(Theme.blue)
                        .padding(.horizontal, 7).padding(.vertical, 3)
                        .background(Theme.blue.opacity(0.12)).cornerRadius(4)
                        .contentShape(Rectangle())
                }
                .buttonStyle(.plain)
                .help("Import \(take.title) into the editor")

                Button(role: .destructive) { pendingDeletion = take } label: {
                    Image(systemName: "trash")
                        .font(.system(size: 11, weight: .semibold))
                        .foregroundColor(Theme.red)
                        .frame(width: 24, height: 24)
                        .contentShape(Rectangle())
                }
                .buttonStyle(.plain)
                .disabled(vm.isLoadingSongwriter)
                .help(take.takeCount > 1 ? "Delete this take from Songwriter" : "Delete this song from Songwriter")
                .accessibilityLabel(take.takeCount > 1 ? "Delete take \(take.takeNumber)" : "Delete \(take.title)")
            }
            .frame(width: Col.queue, alignment: .trailing)
        }
        .padding(.horizontal, 10)
        .frame(height: 48)
        .background(rowBackground(take))
        .contentShape(Rectangle())
        .onHover { hovering in setHover(rowId, hovering) }
        .onTapGesture { vm.importSongwriterSong(take, revision: take.revision) }
    }

    private func statusBadge(_ status: SongwriterTakeStatus) -> some View {
        let (label, color, help): (String, Color, String) = switch status {
        case .notGenerated: ("New", Theme.blue, "Not rendered in this library yet")
        case .changed: ("Updated", Theme.yellow, "Edited in Songwriter since its last render")
        case .queued: ("Queued", Theme.cyan, "Waiting in the render queue")
        case .generated: ("Generated", Theme.green, "Rendered in this library")
        }
        return Text(label)
            .font(.system(size: 9, weight: .semibold))
            .foregroundColor(color)
            .padding(.horizontal, 6).padding(.vertical, 2)
            .background(color.opacity(0.16))
            .cornerRadius(4)
            .help(help)
    }

    // MARK: - Take group (songs with several takes)

    /// A song with several visible takes: one header with the title and the only
    /// "Queue all" button, then the takes the current filter shows. The accent bar marks
    /// the group without shifting the shared column layout.
    private func takeGroupView(_ group: TakeGroup) -> some View {
        let first = group.takes[0]
        let total = first.takeCount
        let pending = queueable(group.takes)
        return VStack(spacing: 0) {
            HStack(spacing: 8) {
                Image(systemName: "square.stack.3d.up.fill")
                    .font(.system(size: 10))
                    .foregroundColor(Theme.purple)
                Text(first.title)
                    .font(Theme.smallBold)
                    .foregroundColor(Theme.fg)
                    .lineLimit(1)
                Text(group.takes.count == total ? "\(total) takes" : "\(group.takes.count) of \(total) takes")
                    .font(.system(size: 9, weight: .semibold))
                    .foregroundColor(Theme.purple)
                    .padding(.horizontal, 5).padding(.vertical, 1)
                    .background(Theme.purple.opacity(0.16))
                    .cornerRadius(3)
                Spacer()
                if group.takes.count > 1 && !pending.isEmpty {
                    Button(action: { queue(pending, label: "\(pending.count) takes of \(first.title)") }) {
                        HStack(spacing: 3) {
                            Image(systemName: "text.badge.plus").font(.system(size: 9))
                            Text("Queue all \(pending.count)").font(.system(size: 10, weight: .semibold))
                        }
                        .foregroundColor(Theme.green)
                        .padding(.horizontal, 7).padding(.vertical, 3)
                        .background(Theme.green.opacity(0.18)).cornerRadius(4)
                        .contentShape(Rectangle())
                    }
                    .buttonStyle(.plain)
                    .help("Queue the \(pending.count) takes of \(first.title) shown below that are not already queued")
                }
            }
            .padding(.horizontal, 10)
            .frame(height: 32)

            ForEach(group.takes, id: \.uniqueId) { take in
                Divider().background(Theme.border.opacity(0.3))
                takeRow(take)
            }
        }
        .background(Theme.purple.opacity(0.06))
        .overlay(alignment: .leading) {
            Rectangle().fill(Theme.purple.opacity(0.75)).frame(width: 3)
        }
    }

    private var footer: some View {
        HStack {
            Text("Showing \(list.visible.count) of \(vm.songwriterSongs.count) take\(vm.songwriterSongs.count == 1 ? "" : "s")")
                .font(.system(size: 9)).foregroundColor(Theme.comment)

            if let connected = vm.songwriterLastConnectedAt {
                Label("Connected \(connected.formatted(date: .omitted, time: .shortened))", systemImage: "checkmark.circle.fill")
                    .font(.system(size: 9)).foregroundColor(Theme.green)
            }

            Spacer()

            if let curTitle = vm.selectedSongwriterTitle, let curId = vm.selectedSongwriterId {
                HStack(spacing: 6) {
                    Text("Imported: \(curTitle) (\(curId))" + (vm.selectedSongwriterRevision.map { " Take \($0)" } ?? ""))
                        .font(Theme.small)
                        .foregroundColor(Theme.purple)
                    Button("Clear") { vm.clearSongwriterSelection() }
                        .buttonStyle(.plain)
                        .font(Theme.small)
                        .foregroundColor(Theme.comment)
                }
            }
        }
    }

    // MARK: - Helpers

    private func setHover(_ id: String, _ hovering: Bool) {
        if hovering {
            hoveredRowId = id
        } else if hoveredRowId == id {
            hoveredRowId = nil
        }
    }

    // A take is selected when both its song id and revision match the imported selection.
    private func rowBackground(_ take: SongwriterSongSummary) -> Color {
        if vm.selectedSongwriterId == take.id && vm.selectedSongwriterRevision == take.revision {
            return Theme.bgHighlight.opacity(0.35)
        }
        if hoveredRowId == take.uniqueId { return Theme.bgHighlight.opacity(0.18) }
        return Color.clear
    }

    private func toggleSort(_ column: SortColumn) {
        if sortColumn == column { sortAscending.toggle() }
        else {
            sortColumn = column
            sortAscending = column != .timestamp
        }
    }

    private func typeLabel(_ song: SongwriterSongSummary) -> String {
        song.instrumental ? "Inst" : "Vocal"
    }

    private func durationText(_ song: SongwriterSongSummary) -> String {
        guard let sec = song.duration_hint_sec, sec > 0 else { return "—" }
        let m = Int(sec) / 60
        let s = Int(sec) % 60
        return String(format: "%d:%02d", m, s)
    }

    private static let displayFormatter: DateFormatter = {
        let formatter = DateFormatter()
        formatter.locale = .autoupdatingCurrent
        formatter.timeZone = .autoupdatingCurrent
        formatter.dateFormat = "MMM d, HH:mm"
        return formatter
    }()
    private static let isoFractional: ISO8601DateFormatter = {
        let formatter = ISO8601DateFormatter()
        formatter.formatOptions = [.withInternetDateTime, .withFractionalSeconds]
        return formatter
    }()
    private static let isoStandard = ISO8601DateFormatter()
    private static let fallbackFormatters: [DateFormatter] = [
        "yyyy-MM-dd'T'HH:mm:ss.SSSSSSZ",
        "yyyy-MM-dd'T'HH:mm:ss.SSSZ",
        "yyyy-MM-dd'T'HH:mm:ssZ",
        "yyyy-MM-dd'T'HH:mm:ss.SSSSSS",
        "yyyy-MM-dd'T'HH:mm:ss",
        "yyyy-MM-dd HH:mm:ss"
    ].map { format in
        let formatter = DateFormatter()
        formatter.locale = Locale(identifier: "en_US_POSIX")
        formatter.calendar = Calendar(identifier: .gregorian)
        formatter.timeZone = TimeZone(secondsFromGMT: 0)
        formatter.dateFormat = format
        return formatter
    }

    // Always render in the device's current local time zone.
    private func timestampText(_ song: SongwriterSongSummary) -> String {
        guard let date = list.dates[song.uniqueId], date != .distantPast else { return "—" }
        return Self.displayFormatter.string(from: date)
    }

    // Parse server timestamps. ISO-8601 (with or without fractional seconds and zone) is
    // absolute time; bare values are interpreted as UTC. Formatters are shared because
    // building them per row would dominate the cost of a large list.
    private static func parseDate(_ value: String) -> Date? {
        if let date = isoFractional.date(from: value) ?? isoStandard.date(from: value) { return date }
        for formatter in fallbackFormatters {
            if let date = formatter.date(from: value) { return date }
        }
        return nil
    }

    @ViewBuilder
    private func stateView(icon: String, title: String, message: String, color: Color,
                           showsProgress: Bool = false, primaryTitle: String? = nil,
                           primaryAction: (() -> Void)? = nil, secondaryTitle: String? = nil,
                           secondaryAction: (() -> Void)? = nil) -> some View {
        VStack(spacing: 12) {
            if showsProgress { ProgressView().controlSize(.regular).tint(color) }
            else { Image(systemName: icon).font(.system(size: 28)).foregroundColor(color) }
            Text(title).font(Theme.bodyBold).foregroundColor(Theme.fg)
            Text(message).font(Theme.small).foregroundColor(Theme.comment).multilineTextAlignment(.center).frame(maxWidth: 420)
            HStack(spacing: 10) {
                if let secondaryTitle, let secondaryAction { Button(secondaryTitle, action: secondaryAction).buttonStyle(.bordered) }
                if let primaryTitle, let primaryAction { Button(primaryTitle, action: primaryAction).buttonStyle(.borderedProminent).tint(color) }
            }
        }
        .frame(maxWidth: .infinity, maxHeight: .infinity)
        .padding(20)
        .background(Theme.bgDark.opacity(0.45))
        .cornerRadius(8)
    }
}
