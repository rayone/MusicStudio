import SwiftUI
import AppKit

public struct FlowLayout: Layout {
    public var spacing: CGFloat = 4

    public init(spacing: CGFloat = 4) {
        self.spacing = spacing
    }

    public func sizeThatFits(proposal: ProposedViewSize, subviews: Subviews, cache: inout ()) -> CGSize {
        let maxWidth = proposal.width ?? .infinity
        var x: CGFloat = 0
        var rowHeight: CGFloat = 0
        var total = CGSize.zero

        for v in subviews {
            let s = v.sizeThatFits(.unspecified)
            if x > 0 && x + spacing + s.width > maxWidth {
                total.height += rowHeight + spacing
                total.width = max(total.width, x)
                x = s.width
                rowHeight = s.height
            } else {
                x += (x > 0 ? spacing : 0) + s.width
                rowHeight = max(rowHeight, s.height)
            }
        }
        total.height += rowHeight
        total.width = max(total.width, x)
        return total
    }

    public func placeSubviews(in bounds: CGRect, proposal: ProposedViewSize, subviews: Subviews, cache: inout ()) {
        var x = bounds.minX
        var y = bounds.minY
        var rowHeight: CGFloat = 0

        for v in subviews {
            let s = v.sizeThatFits(.unspecified)
            if x > bounds.minX && x + s.width > bounds.maxX {
                x = bounds.minX
                y += rowHeight + spacing
                rowHeight = 0
            }
            v.place(at: CGPoint(x: x, y: y), proposal: ProposedViewSize(s))
            x += s.width + spacing
            rowHeight = max(rowHeight, s.height)
        }
    }
}

public struct StyleLibraryView: View {
    @ObservedObject var vm: StudioViewModel
    @State private var showFilters: Bool = false
    @State private var showNewTemplateModal: Bool = false
    @State private var templateToEdit: PromptTemplate? = nil
    @State private var templateToDelete: PromptTemplate? = nil
    @State private var showDeleteConfirm: Bool = false
    @State private var hoveredId: String? = nil
    @State private var libDragStartHeight: CGFloat? = nil
    @State private var hoveringLibResize: Bool = false

    public init(vm: StudioViewModel) {
        self.vm = vm
    }

    public var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            // 1. Collapsible & Vertically Resizable Template Library Card
            VStack(alignment: .leading, spacing: 6) {
                libraryHeader

                if !vm.isTemplateLibraryCollapsed {
                    searchAndFiltersBar
                    sourceAndModelStrip
                    genreAndKeywordStrip
                    if showFilters {
                        advancedFilterRow
                    }
                    templateList
                    libraryResizeHandle
                }
            }
            .padding(.horizontal, 10)
            .padding(.top, 8)
            .padding(.bottom, vm.isTemplateLibraryCollapsed ? 8 : 2)
            .background(Theme.bgFloat)
            .cornerRadius(8)
            .overlay(RoundedRectangle(cornerRadius: 8).stroke(Theme.border, lineWidth: 1))

            // 2. Prompt / Style Caption Editor Card
            promptEditorSection
        }
        .sheet(isPresented: $showNewTemplateModal) {
            NewTemplateSheet(vm: vm, isPresented: $showNewTemplateModal, editing: nil)
        }
        .sheet(item: $templateToEdit) { tpl in
            NewTemplateSheet(
                vm: vm,
                isPresented: Binding(
                    get: { templateToEdit != nil },
                    set: { if !$0 { templateToEdit = nil } }
                ),
                editing: tpl
            )
        }
        .sheet(isPresented: $vm.showTemplateBrowser) {
            TemplateBrowserSheet(vm: vm)
        }
        .alert("Delete Template", isPresented: $showDeleteConfirm, presenting: templateToDelete) { pt in
            Button("Delete", role: .destructive) {
                vm.deleteTemplate(id: pt.id)
                templateToDelete = nil
            }
            Button("Cancel", role: .cancel) {
                templateToDelete = nil
            }
        } message: { pt in
            Text("Permanently delete template “\(pt.title)”?")
        }
    }

    // MARK: - Library Header

    private var libraryHeader: some View {
        HStack(spacing: 6) {
            Button(action: {
                withAnimation(.easeInOut(duration: 0.15)) {
                    vm.isTemplateLibraryCollapsed.toggle()
                }
            }) {
                HStack(spacing: 5) {
                    Image(systemName: vm.isTemplateLibraryCollapsed ? "chevron.right" : "chevron.down")
                        .font(.system(size: 9, weight: .bold))
                        .foregroundColor(Theme.comment)
                        .frame(width: 10)
                    Image(systemName: "music.note.list")
                        .font(.system(size: 11))
                        .foregroundColor(Theme.blue)
                    Text("TEMPLATES")
                        .font(Theme.smallBold)
                        .foregroundColor(Theme.comment)
                }
                .contentShape(Rectangle())
            }
            .buttonStyle(.plain)
            .help(vm.isTemplateLibraryCollapsed ? "Expand template library" : "Collapse template library")

            if vm.isTemplateLibraryCollapsed, let sel = vm.selectedTemplate {
                HStack(spacing: 5) {
                    Text(sel.title)
                        .font(Theme.smallMedium)
                        .foregroundColor(Theme.fg)
                        .lineLimit(1)
                    modelPill(for: sel)
                    Text(sel.compactCreatedText)
                        .font(.system(size: 10, design: .monospaced))
                        .foregroundColor(Theme.comment)
                }
            } else if !vm.templateLoadNote.isEmpty {
                Text(vm.templateLoadNote)
                    .font(Theme.small)
                    .foregroundColor(Theme.yellow)
                    .lineLimit(1)
            } else {
                Text(countText)
                    .font(.system(size: 10))
                    .foregroundColor(Theme.comment)
                    .lineLimit(1)
            }

            Spacer(minLength: 4)

            Button(action: { vm.showTemplateBrowser = true }) {
                HStack(spacing: 4) {
                    Image(systemName: "arrow.up.left.and.arrow.down.right")
                        .font(.system(size: 9, weight: .semibold))
                    Text("Browse")
                        .font(Theme.smallMedium)
                }
                .foregroundColor(Theme.fgDark)
                .padding(.horizontal, 7)
                .padding(.vertical, 3)
                .background(Theme.bgDark)
                .cornerRadius(4)
                .overlay(RoundedRectangle(cornerRadius: 4).stroke(Theme.border, lineWidth: 1))
            }
            .buttonStyle(.plain)
            .help("Open full resizable Template Library browser (⌘L)")

            Button(action: { showNewTemplateModal = true }) {
                HStack(spacing: 3) {
                    Image(systemName: "plus")
                        .font(.system(size: 9, weight: .bold))
                    Text("New")
                        .font(Theme.smallBold)
                }
                .foregroundColor(Theme.blue)
                .padding(.horizontal, 7)
                .padding(.vertical, 3)
                .background(Theme.blue.opacity(0.14))
                .cornerRadius(4)
            }
            .buttonStyle(.plain)
            .help("Save current prompt and metadata as a new template")
        }
    }

    // MARK: - Search & Filter Controls

    private var searchAndFiltersBar: some View {
        HStack(spacing: 6) {
            Image(systemName: "magnifyingglass")
                .font(Theme.small)
                .foregroundColor(vm.isSearching ? Theme.blue : Theme.comment)

            TextField("Search title, genre, mood, instrument, BPM, key, model, date…",
                      text: $vm.searchQuery)
                .textFieldStyle(.plain)
                .font(Theme.small)
                .foregroundColor(Theme.fg)
                .onSubmit { vm.filterTemplates() }

            if !vm.searchQuery.isEmpty {
                Button(action: { vm.searchQuery = "" }) {
                    Image(systemName: "xmark.circle.fill")
                        .font(Theme.small)
                        .foregroundColor(Theme.comment)
                }
                .buttonStyle(.plain)
                .help("Clear search")
            }

            // Sort menu pill
            HStack(spacing: 3) {
                Image(systemName: "arrow.up.arrow.down")
                    .font(.system(size: 9))
                Text(sortLabel)
                    .font(.system(size: 10, weight: .medium))
            }
            .foregroundColor(Theme.fgDark)
            .padding(.horizontal, 6)
            .padding(.vertical, 2)
            .background(Theme.bgHighlight.opacity(0.75))
            .cornerRadius(4)
            .fixedSize()
            .overlay {
                Menu {
                    if vm.isSearching {
                        sortMenuButton("Best Match", col: "match", defaultAsc: true)
                    }
                    sortMenuButton("Newest First", col: "created", defaultAsc: false)
                    sortMenuButton("Title (A–Z)", col: "title", defaultAsc: true)
                    sortMenuButton("Genre", col: "genre", defaultAsc: true)
                    sortMenuButton("BPM", col: "bpm", defaultAsc: true)
                    sortMenuButton("Model", col: "model", defaultAsc: true)
                    Divider()
                    Button(vm.sortAscending ? "Order: Ascending" : "Order: Descending") {
                        vm.sortAscending.toggle()
                        vm.filterTemplates()
                    }
                } label: {
                    Color.clear.frame(maxWidth: .infinity, maxHeight: .infinity)
                }
                .menuStyle(.borderlessButton)
                .menuIndicator(.hidden)
                .opacity(0.02)
            }
            .help("Sort templates")

            // Advanced filter toggle
            Button(action: {
                withAnimation(.easeInOut(duration: 0.15)) {
                    showFilters.toggle()
                }
            }) {
                ZStack(alignment: .topTrailing) {
                    Image(systemName: showFilters ? "line.3.horizontal.decrease.circle.fill" : "line.3.horizontal.decrease.circle")
                        .font(Theme.small)
                        .foregroundColor(showFilters || hasAdvancedFilters ? Theme.blue : Theme.comment)
                    if hasAdvancedFilters && !showFilters {
                        Circle().fill(Theme.cyan).frame(width: 5, height: 5).offset(x: 2, y: -1)
                    }
                }
            }
            .buttonStyle(.plain)
            .help("Musical metadata filters (Key, Scale, Vocal, Meter, Language)")
        }
        .padding(.horizontal, 8)
        .padding(.vertical, 5)
        .background(Theme.bgDark)
        .cornerRadius(6)
        .overlay(RoundedRectangle(cornerRadius: 6).stroke(Theme.border, lineWidth: 1))
    }

    private func sortMenuButton(_ label: String, col: String, defaultAsc: Bool) -> some View {
        Button {
            if vm.sortColumn == col {
                vm.sortAscending.toggle()
            } else {
                vm.sortColumn = col
                vm.sortAscending = defaultAsc
            }
            vm.filterTemplates()
        } label: {
            if vm.sortColumn == col {
                Label(label, systemImage: "checkmark")
            } else {
                Text(label)
            }
        }
    }

    private var sortLabel: String {
        switch vm.sortColumn {
        case "match": return vm.isSearching ? "Match" : "Newest"
        case "created": return vm.sortAscending ? "Oldest" : "Newest"
        case "title": return "Title"
        case "genre": return "Genre"
        case "bpm": return "BPM"
        case "model": return "Model"
        default: return "Newest"
        }
    }

    private var hasAdvancedFilters: Bool {
        vm.selectedKey != "All" || vm.selectedScale != "All" || vm.selectedVocal != "All"
            || vm.selectedTimeSignature != "All" || vm.selectedVocalRegister != "All" || vm.selectedLanguage != "All"
    }

    // MARK: - Dynamic Metadata Pills (Model & Favorites)

    private var sourceAndModelStrip: some View {
        ScrollView(.horizontal, showsIndicators: false) {
            HStack(spacing: 4) {
                // "All" pill — clears model & favorite filters, shows live total count
                let allSelected = vm.templateModelFilter == "all" && !vm.favoritesOnlyFilter
                Button(action: {
                    vm.templateModelFilter = "all"
                    vm.favoritesOnlyFilter = false
                }) {
                    HStack(spacing: 3) {
                        Text("All")
                        Text("\(vm.templates.count)")
                            .monospacedDigit()
                            .foregroundColor(allSelected ? Theme.fg : Theme.comment)
                    }
                    .font(.system(size: 10, weight: .semibold))
                    .foregroundColor(allSelected ? Theme.blue : Theme.fgDark)
                    .padding(.horizontal, 7)
                    .padding(.vertical, 3)
                    .background(allSelected ? Theme.blue.opacity(0.16) : Theme.bgDark)
                    .cornerRadius(5)
                    .overlay(
                        RoundedRectangle(cornerRadius: 5)
                            .stroke(allSelected ? Theme.blue.opacity(0.55) : Theme.border, lineWidth: 1)
                    )
                }
                .buttonStyle(.plain)

                // Dynamic pills derived strictly from templates' `model_family` metadata
                ForEach(vm.availableModelFacets) { facet in
                    let selected = vm.templateModelFilter == facet.id
                    let accent = modelFacetAccent(facet.id)
                    Button(action: {
                        vm.templateModelFilter = selected ? "all" : facet.id
                    }) {
                        HStack(spacing: 3) {
                            Text(facet.label)
                            Text("\(facet.count)")
                                .monospacedDigit()
                                .foregroundColor(selected ? Theme.fg : Theme.comment)
                        }
                        .font(.system(size: 10, weight: .semibold))
                        .foregroundColor(selected ? accent : Theme.fgDark)
                        .padding(.horizontal, 7)
                        .padding(.vertical, 3)
                        .background(selected ? accent.opacity(0.16) : Theme.bgDark)
                        .cornerRadius(5)
                        .overlay(
                            RoundedRectangle(cornerRadius: 5)
                                .stroke(selected ? accent.opacity(0.55) : Theme.border, lineWidth: 1)
                        )
                    }
                    .buttonStyle(.plain)
                }

                // Dynamic Favorites pill — only appears when templates have `is_favorite` metadata
                if vm.favoriteTemplateCount > 0 || vm.favoritesOnlyFilter {
                    let selected = vm.favoritesOnlyFilter
                    Button(action: { vm.favoritesOnlyFilter.toggle() }) {
                        HStack(spacing: 3) {
                            Image(systemName: "star.fill").font(.system(size: 8))
                            Text("\(vm.favoriteTemplateCount)")
                                .monospacedDigit()
                                .foregroundColor(selected ? Theme.fg : Theme.comment)
                        }
                        .font(.system(size: 10, weight: .semibold))
                        .foregroundColor(selected ? Theme.orange : Theme.fgDark)
                        .padding(.horizontal, 7)
                        .padding(.vertical, 3)
                        .background(selected ? Theme.orange.opacity(0.16) : Theme.bgDark)
                        .cornerRadius(5)
                        .overlay(
                            RoundedRectangle(cornerRadius: 5)
                                .stroke(selected ? Theme.orange.opacity(0.55) : Theme.border, lineWidth: 1)
                        )
                    }
                    .buttonStyle(.plain)
                    .help("Filter to starred templates")
                }
            }
        }
    }

    private func modelFacetAccent(_ id: String) -> Color {
        if id == "universal" { return Theme.cyan }
        return ModelFamily(rawValue: id).accentColor
    }

    // MARK: - Genre Quick Discovery & Active Keyword Chips

    @ViewBuilder
    private var genreAndKeywordStrip: some View {
        if !vm.availableGenres.isEmpty || !vm.activeKeywords.isEmpty {
            ScrollView(.horizontal, showsIndicators: false) {
                HStack(spacing: 4) {
                    if vm.selectedGenreFilter != "All" {
                        Button(action: { vm.selectedGenreFilter = "All" }) {
                            HStack(spacing: 3) {
                                Text(vm.selectedGenreFilter)
                                Image(systemName: "xmark").font(.system(size: 7, weight: .bold))
                            }
                            .font(.system(size: 10, weight: .semibold))
                            .foregroundColor(Theme.bgDark)
                            .padding(.horizontal, 7)
                            .padding(.vertical, 2)
                            .background(Theme.cyan)
                            .cornerRadius(9)
                        }
                        .buttonStyle(.plain)
                    }

                    ForEach(vm.activeKeywords, id: \.self) { term in
                        Button(action: { vm.removeKeyword(term) }) {
                            HStack(spacing: 3) {
                                Text("#\(term)")
                                Image(systemName: "xmark").font(.system(size: 7, weight: .bold))
                            }
                            .font(.system(size: 10, weight: .semibold))
                            .foregroundColor(Theme.bgDark)
                            .padding(.horizontal, 7)
                            .padding(.vertical, 2)
                            .background(Theme.blue)
                            .cornerRadius(9)
                        }
                        .buttonStyle(.plain)
                    }

                    ForEach(vm.availableGenres.prefix(14)) { item in
                        if item.label.caseInsensitiveCompare(vm.selectedGenreFilter) != .orderedSame {
                            Button(action: { vm.selectedGenreFilter = item.label }) {
                                HStack(spacing: 3) {
                                    Text(item.label)
                                    Text("\(item.count)")
                                        .monospacedDigit()
                                        .foregroundColor(Theme.comment.opacity(0.75))
                                }
                                .font(.system(size: 10))
                                .foregroundColor(Theme.fgDark)
                                .padding(.horizontal, 7)
                                .padding(.vertical, 2)
                                .background(Theme.bgDark)
                                .cornerRadius(9)
                                .overlay(RoundedRectangle(cornerRadius: 9).stroke(Theme.border.opacity(0.6), lineWidth: 1))
                            }
                            .buttonStyle(.plain)
                        }
                    }

                    if vm.hasActiveTemplateFilters {
                        Button("Reset") { vm.resetTemplateFilters() }
                            .buttonStyle(.plain)
                            .font(.system(size: 10, weight: .medium))
                            .foregroundColor(Theme.red)
                            .padding(.horizontal, 5)
                    }
                }
            }
        }
    }

    // MARK: - Template List

    private var templateList: some View {
        ScrollViewReader { proxy in
            ScrollView {
                LazyVStack(spacing: 0) {
                    Color.clear.frame(height: 0).id("__template_list_top__")
                    let firstRelated = vm.filteredTemplates.first { vm.relatedTemplateIDs.contains($0.id) }?.id
                    ForEach(vm.filteredTemplates) { pt in
                        if pt.id == firstRelated {
                            relatedHeader(onlyRelated: pt.id == vm.filteredTemplates.first?.id)
                        }
                        templateRow(pt)
                            .id(pt.id)
                        Divider().background(Theme.border.opacity(0.35))
                    }
                }
            }
            .onChange(of: vm.templateModelFilter) { _, _ in proxy.scrollTo("__template_list_top__", anchor: .top) }
            .onChange(of: vm.favoritesOnlyFilter) { _, _ in proxy.scrollTo("__template_list_top__", anchor: .top) }
            .onChange(of: vm.selectedGenreFilter) { _, _ in proxy.scrollTo("__template_list_top__", anchor: .top) }
            .onChange(of: vm.searchQuery) { _, _ in proxy.scrollTo("__template_list_top__", anchor: .top) }
            .onChange(of: vm.filteredTemplates.count) { _, _ in proxy.scrollTo("__template_list_top__", anchor: .top) }
        }
        .frame(height: vm.templateLibraryHeight)
        .background(Theme.bgDark)
        .cornerRadius(6)
        .overlay(RoundedRectangle(cornerRadius: 6).stroke(Theme.border, lineWidth: 1))
        .overlay {
            if vm.filteredTemplates.isEmpty && vm.templateLoadNote.isEmpty {
                VStack(spacing: 6) {
                    Text(vm.isSearching
                         ? "No templates match “\(vm.searchQuery.trimmingCharacters(in: .whitespaces))”."
                         : "No templates match the current filters.")
                        .font(Theme.small)
                        .foregroundColor(Theme.comment)
                    if vm.hasActiveTemplateFilters || vm.isSearching {
                        Button("Reset Filters") { vm.resetTemplateFilters() }
                            .buttonStyle(.plain)
                            .font(Theme.smallMedium)
                            .foregroundColor(Theme.blue)
                    }
                }
                .padding(12)
            }
        }
    }

    private func templateRow(_ pt: PromptTemplate) -> some View {
        let isSelected = vm.selectedTemplate?.id == pt.id
        let isHovered = hoveredId == pt.id
        return HStack(spacing: 6) {
            // Favorite toggle
            Button(action: { vm.toggleFavoriteTemplate(pt) }) {
                Image(systemName: pt.is_favorite ? "star.fill" : "star")
                    .font(.system(size: 10))
                    .foregroundColor(pt.is_favorite ? Theme.orange : (isHovered ? Theme.comment : Theme.comment.opacity(0.35)))
                    .frame(width: 16, height: 24)
                    .contentShape(Rectangle())
            }
            .buttonStyle(.plain)
            .help(pt.is_favorite ? "Remove from Favorites" : "Star as Favorite")

            // Main clickable row content
            VStack(alignment: .leading, spacing: 2) {
                HStack(spacing: 5) {
                    Text(pt.title)
                        .font(isSelected ? Theme.smallBold : Theme.smallMedium)
                        .foregroundColor(isSelected ? Theme.blue : Theme.fg)
                        .lineLimit(1)

                    modelPill(for: pt)

                    Spacer(minLength: 4)

                    Text(pt.compactCreatedText)
                        .font(.system(size: 10, design: .monospaced))
                        .foregroundColor(Theme.comment)
                        .lineLimit(1)
                        .help("Created \(pt.exactCreatedText)")
                }

                HStack(spacing: 6) {
                    Text(metadataSubtitle(for: pt))
                        .font(.system(size: 10))
                        .foregroundColor(Theme.comment)
                        .lineLimit(1)
                    Spacer(minLength: 4)
                }
            }
            .contentShape(Rectangle())
            .onTapGesture {
                vm.selectTemplate(pt)
            }

            // Compact inline actions (always visible on hover or selection)
            HStack(spacing: 4) {
                Button(action: { templateToEdit = pt }) {
                    Image(systemName: "pencil")
                        .font(.system(size: 10))
                        .foregroundColor(Theme.fgDark)
                        .frame(width: 18, height: 20)
                }
                .buttonStyle(.plain)
                .help("Edit template")

                Button(action: {
                    templateToDelete = pt
                    showDeleteConfirm = true
                }) {
                    Image(systemName: "trash")
                        .font(.system(size: 10))
                        .foregroundColor(Theme.red.opacity(0.85))
                        .frame(width: 18, height: 20)
                }
                .buttonStyle(.plain)
                .help("Delete template")
            }
            .opacity(isHovered || isSelected ? 1 : 0.01)
        }
        .padding(.horizontal, 7)
        .padding(.vertical, 5)
        .background(isSelected ? Theme.blue.opacity(0.14) : (isHovered ? Theme.bgHighlight.opacity(0.35) : Color.clear))
        .onHover { hovering in
            if hovering { hoveredId = pt.id }
            else if hoveredId == pt.id { hoveredId = nil }
        }
        .contextMenu {
            Button(action: { vm.selectTemplate(pt) }) {
                Label("Apply Template for \(vm.selectedModelFamily.displayName)", systemImage: "wand.and.stars")
            }
            Button(action: { vm.toggleFavoriteTemplate(pt) }) {
                Label(pt.is_favorite ? "Unstar Favorite" : "Star as Favorite", systemImage: pt.is_favorite ? "star.slash" : "star")
            }
            Button(action: { templateToEdit = pt }) {
                Label("Edit Template…", systemImage: "pencil")
            }
            Button(action: { vm.duplicateTemplate(pt) }) {
                Label("Duplicate", systemImage: "plus.square.on.square")
            }
            Button(action: {
                let adapted = TemplateAdapter.adapt(pt, for: vm.selectedModelFamily, spec: vm.engineSpec)
                NSPasteboard.general.clearContents()
                NSPasteboard.general.setString(adapted.caption, forType: .string)
            }) {
                Label("Copy Adapted Prompt", systemImage: "doc.on.doc")
            }
            Divider()
            Button(role: .destructive, action: {
                templateToDelete = pt
                showDeleteConfirm = true
            }) {
                Label("Delete Template", systemImage: "trash")
            }
        }
    }

    private func modelPill(for pt: PromptTemplate) -> some View {
        let color: Color = pt.modelFamily?.accentColor ?? Theme.cyan
        let matchesActive = pt.normalizedModelFamily == vm.selectedModelFamily.rawValue
        return Text(pt.shortModelBadge)
            .font(.system(size: 8, weight: .bold))
            .foregroundColor(color)
            .padding(.horizontal, 4)
            .padding(.vertical, 1)
            .background(color.opacity(matchesActive ? 0.22 : 0.12))
            .cornerRadius(3)
            .help(pt.isUniversal
                  ? "Universal template — generates model-specific prompt and metadata for any model"
                  : "Model-specific template for \(pt.shortModelBadge) (auto-adapts when used on other models)")
    }

    private func metadataSubtitle(for pt: PromptTemplate) -> String {
        var bits: [String] = []
        if !pt.genre.isEmpty {
            if !pt.subgenre.isEmpty && pt.subgenre.caseInsensitiveCompare(pt.genre) != .orderedSame {
                bits.append("\(pt.genre) · \(pt.subgenre)")
            } else {
                bits.append(pt.genre)
            }
        } else if !pt.subgenre.isEmpty {
            bits.append(pt.subgenre)
        }
        if let bpm = pt.bpm, bpm > 0 { bits.append("\(bpm) BPM") }
        if let ks = pt.keyScaleDisplay { bits.append(ks) }
        if !pt.time_signature.isEmpty && pt.time_signature != "4/4" { bits.append(pt.time_signature) }
        if pt.isInstrumentalTemplate {
            bits.append("Instrumental")
        } else if !pt.vocal.isEmpty && pt.vocal.lowercased() != "unknown" {
            bits.append(pt.vocal.capitalized)
        }
        if let dur = pt.duration, dur > 0 {
            let m = Int(dur) / 60, s = Int(dur) % 60
            bits.append(String(format: "%d:%02d", m, s))
        }
        let segCount = pt.lyricSegments.count
        if segCount > 0 {
            bits.append("\(segCount) sections")
        }
        return bits.isEmpty ? pt.caption.replacingOccurrences(of: "\n", with: " ") : bits.joined(separator: "  ·  ")
    }

    // MARK: - Drag Handle for Resizing Library Height

    private var libraryResizeHandle: some View {
        ZStack {
            Rectangle()
                .fill(Color.clear)
                .frame(height: 11)
                .contentShape(Rectangle())
            RoundedRectangle(cornerRadius: 1.5)
                .fill(hoveringLibResize ? Theme.blue : Theme.border)
                .frame(width: 38, height: 3)
        }
        .onHover { hoveringLibResize = $0 }
        .gesture(
            DragGesture(minimumDistance: 1)
                .onChanged { value in
                    let start = libDragStartHeight ?? vm.templateLibraryHeight
                    if libDragStartHeight == nil { libDragStartHeight = start }
                    vm.templateLibraryHeight = min(max(start + value.translation.height, 110), 540)
                }
                .onEnded { _ in libDragStartHeight = nil }
        )
        .onTapGesture(count: 2) {
            withAnimation(.easeOut(duration: 0.15)) {
                vm.templateLibraryHeight = 220
            }
        }
        .help("Drag to resize template list · Double-click to reset")
    }

    // MARK: - Prompt / Style Caption Editor

    private var promptEditorSection: some View {
        VStack(alignment: .leading, spacing: 6) {
            HStack(spacing: 6) {
                Text(vm.engineSpec?.promptSectionLabel ?? "MUSIC PROMPT")
                    .font(Theme.smallBold)
                    .foregroundColor(Theme.comment)

                Text(vm.selectedModelFamily.displayName)
                    .font(.system(size: 10, weight: .semibold))
                    .foregroundColor(vm.selectedModelFamily.accentColor)
                    .padding(.horizontal, 5)
                    .padding(.vertical, 1)
                    .background(vm.selectedModelFamily.accentColor.opacity(0.14))
                    .cornerRadius(3)

                Spacer()

                if let pt = vm.selectedTemplate {
                    Button("Re-adapt") {
                        vm.applyAdaptedTemplate(pt, updateTitle: false)
                    }
                    .buttonStyle(.plain)
                    .font(Theme.small)
                    .foregroundColor(Theme.blue)
                    .help("Regenerate model-specific prompt and metadata from “\(pt.title)” for \(vm.selectedModelFamily.displayName)")
                } else if vm.engineSpec?.usesTagline == true {
                    Button("To Tagline") {
                        vm.caption = vm.renderStyleTagline(from: vm.caption)
                    }
                    .buttonStyle(.plain)
                    .font(Theme.small)
                    .foregroundColor(Theme.blue)
                }

                Button("Save Template") {
                    showNewTemplateModal = true
                }
                .buttonStyle(.plain)
                .font(Theme.small)
                .foregroundColor(Theme.cyan)
                .help("Save current prompt and model metadata as a reusable template")

                Text("\(vm.caption.count)c")
                    .font(Theme.mono)
                    .foregroundColor(Theme.comment)

                Button("Clear") {
                    vm.caption = ""
                }
                .buttonStyle(.plain)
                .font(Theme.small)
                .foregroundColor(Theme.red)
            }

            if let pt = vm.selectedTemplate, let adapted = vm.lastAppliedAdaptation {
                HStack(spacing: 6) {
                    adaptationBadge(adapted.compatibility)
                    if !adapted.appliedMetadataSummary.isEmpty {
                        Text(adapted.appliedMetadataSummary.joined(separator: " · "))
                            .font(.system(size: 10, design: .monospaced))
                            .foregroundColor(Theme.fgDark)
                            .lineLimit(1)
                    }
                    Spacer()
                    if let targetFam = pt.modelFamily,
                       targetFam != vm.selectedModelFamily,
                       vm.hasAvailableModel(for: targetFam) {
                        Button("Switch to \(pt.shortModelBadge)") {
                            vm.switchToModelFamily(targetFam)
                        }
                        .buttonStyle(.plain)
                        .font(.system(size: 10, weight: .semibold))
                        .foregroundColor(targetFam.accentColor)
                        .help("Switch active model to \(targetFam.displayName) and use this template natively")
                    }
                    Button(action: { templateToEdit = pt }) {
                        Text("Edit")
                            .font(.system(size: 10, weight: .medium))
                            .foregroundColor(Theme.comment)
                    }
                    .buttonStyle(.plain)
                }
                .padding(.horizontal, 7)
                .padding(.vertical, 3)
                .background(Theme.bgDark)
                .cornerRadius(4)
            }

            ResizableEditor(
                text: $vm.caption,
                height: $vm.promptEditorHeight,
                minHeight: 72,
                maxHeight: 520,
                defaultHeight: 180
            )
        }
        .padding(.horizontal, 10)
        .padding(.top, 8)
        .padding(.bottom, 2)
        .background(Theme.bgFloat)
        .cornerRadius(8)
        .overlay(RoundedRectangle(cornerRadius: 8).stroke(Theme.border, lineWidth: 1))
    }

    private func adaptationBadge(_ compat: AdaptedTemplateResult.Compatibility) -> some View {
        let (label, color): (String, Color) = switch compat {
        case .native(let name): ("Native \(name)", Theme.green)
        case .universal: ("Auto-generated for \(vm.selectedModelFamily.displayName)", Theme.cyan)
        case .adapted(let from): ("Adapted from \(from)", Theme.yellow)
        }
        return Text(label)
            .font(.system(size: 9, weight: .semibold))
            .foregroundColor(color)
            .padding(.horizontal, 5)
            .padding(.vertical, 1)
            .background(color.opacity(0.14))
            .cornerRadius(3)
    }

    // MARK: - Advanced Metadata Filters

    private var advancedFilterRow: some View {
        VStack(alignment: .leading, spacing: 6) {
            HStack(spacing: 10) {
                HStack(spacing: 4) {
                    Text("Key:").font(Theme.small).foregroundColor(Theme.fgDark)
                    Picker("", selection: $vm.selectedKey) {
                        ForEach(["All"] + vm.availableKeys, id: \.self) { Text($0).tag($0) }
                    }
                    .labelsHidden()
                    .pickerStyle(.menu)
                    .frame(width: 58)
                }

                HStack(spacing: 4) {
                    Text("Scale:").font(Theme.small).foregroundColor(Theme.fgDark)
                    Picker("", selection: $vm.selectedScale) {
                        ForEach(["All"] + vm.availableScales, id: \.self) { Text($0.capitalized).tag($0) }
                    }
                    .labelsHidden()
                    .pickerStyle(.menu)
                    .frame(width: 70)
                }

                HStack(spacing: 4) {
                    Text("Vocal:").font(Theme.small).foregroundColor(Theme.fgDark)
                    Picker("", selection: $vm.selectedVocal) {
                        ForEach(["All"] + vm.availableVocals, id: \.self) { Text($0.capitalized).tag($0) }
                    }
                    .labelsHidden()
                    .pickerStyle(.menu)
                    .frame(width: 88)
                }

                Spacer()

                Button("Reset All") { vm.resetTemplateFilters() }
                    .buttonStyle(.plain)
                    .font(Theme.small)
                    .foregroundColor(Theme.blue)
            }

            HStack(spacing: 10) {
                HStack(spacing: 4) {
                    Text("Meter:").font(Theme.small).foregroundColor(Theme.fgDark)
                    Picker("", selection: $vm.selectedTimeSignature) {
                        ForEach(["All"] + vm.availableTimeSignatures, id: \.self) { Text($0).tag($0) }
                    }
                    .labelsHidden()
                    .pickerStyle(.menu)
                    .frame(width: 62)
                }

                HStack(spacing: 4) {
                    Text("Register:").font(Theme.small).foregroundColor(Theme.fgDark)
                    Picker("", selection: $vm.selectedVocalRegister) {
                        ForEach(["All"] + vm.availableVocalRegisters, id: \.self) { Text($0.capitalized).tag($0) }
                    }
                    .labelsHidden()
                    .pickerStyle(.menu)
                    .frame(width: 96)
                }

                HStack(spacing: 4) {
                    Text("Lang:").font(Theme.small).foregroundColor(Theme.fgDark)
                    Picker("", selection: $vm.selectedLanguage) {
                        ForEach(["All"] + vm.availableLanguages, id: \.self) { Text($0.capitalized).tag($0) }
                    }
                    .labelsHidden()
                    .pickerStyle(.menu)
                    .frame(width: 84)
                }

                Spacer()
            }
        }
        .padding(7)
        .background(Theme.bgDark)
        .cornerRadius(6)
        .onChange(of: vm.selectedKey) { _, _ in vm.filterTemplates() }
        .onChange(of: vm.selectedScale) { _, _ in vm.filterTemplates() }
        .onChange(of: vm.selectedVocal) { _, _ in vm.filterTemplates() }
        .onChange(of: vm.selectedTimeSignature) { _, _ in vm.filterTemplates() }
        .onChange(of: vm.selectedVocalRegister) { _, _ in vm.filterTemplates() }
        .onChange(of: vm.selectedLanguage) { _, _ in vm.filterTemplates() }
    }

    private var countText: String {
        guard vm.isSearching else { return "\(vm.filteredTemplates.count) of \(vm.templates.count)" }
        let related = vm.relatedTemplateIDs.count
        let matches = vm.filteredTemplates.count - related
        return "\(matches) match\(matches == 1 ? "" : "es")" + (related > 0 ? " · \(related) related" : "")
    }

    private func relatedHeader(onlyRelated: Bool) -> some View {
        HStack(spacing: 5) {
            Image(systemName: "sparkles")
                .font(.system(size: 9))
            Text(onlyRelated ? "RELATED STYLE & MOOD MATCHES" : "RELATED · SIMILAR STYLE OR MOOD")
                .font(.system(size: 9, weight: .semibold))
            Spacer()
        }
        .foregroundColor(Theme.purple)
        .padding(.horizontal, 8)
        .padding(.top, 7)
        .padding(.bottom, 3)
    }
}
