import SwiftUI
import AppKit

/// Full-featured, natively resizable Template Discovery & Inspector browser (`⌘L`).
/// Lets users search, filter by source/model/genre/musical metadata, inspect creation dates,
/// and preview the exact model-specific prompt and parameters before applying.
public struct TemplateBrowserSheet: View {
    @ObservedObject var vm: StudioViewModel
    @Environment(\.dismiss) private var dismiss

    @State private var inspectedId: String? = nil
    @State private var previewFamily: ModelFamily = .primary
    @State private var showNewSheet: Bool = false
    @State private var editingTemplate: PromptTemplate? = nil
    @State private var deletingTemplate: PromptTemplate? = nil
    @State private var showDeleteConfirm: Bool = false
    @State private var hoveredId: String? = nil

    public init(vm: StudioViewModel) {
        self.vm = vm
        _previewFamily = State(initialValue: vm.selectedModelFamily)
        _inspectedId = State(initialValue: vm.selectedTemplate?.id ?? vm.filteredTemplates.first?.id)
    }

    private var inspected: PromptTemplate? {
        if let id = inspectedId, let hit = vm.templates.first(where: { $0.id == id }) {
            return hit
        }
        return vm.filteredTemplates.first
    }

    public var body: some View {
        VStack(spacing: 0) {
            headerBar
            Divider().background(Theme.border)

            HSplitView {
                leftBrowserPane
                    .frame(minWidth: 380, idealWidth: 540, maxWidth: .infinity, maxHeight: .infinity)

                rightInspectorPane
                    .frame(minWidth: 320, idealWidth: 440, maxWidth: .infinity, maxHeight: .infinity)
            }
        }
        .frame(minWidth: 740, idealWidth: 1020, maxWidth: .infinity,
               minHeight: 480, idealHeight: 660, maxHeight: .infinity)
        .background(Theme.bg)
        .preferredColorScheme(.dark)
        .resizableSheet(minWidth: 740, minHeight: 480, idealWidth: 1020, idealHeight: 660)
        .onAppear {
            previewFamily = vm.selectedModelFamily
            if inspectedId == nil {
                inspectedId = vm.selectedTemplate?.id ?? vm.filteredTemplates.first?.id
            }
        }
        .sheet(isPresented: $showNewSheet) {
            NewTemplateSheet(vm: vm, isPresented: $showNewSheet, editing: nil)
        }
        .sheet(item: $editingTemplate) { tpl in
            NewTemplateSheet(
                vm: vm,
                isPresented: Binding(
                    get: { editingTemplate != nil },
                    set: { if !$0 { editingTemplate = nil } }
                ),
                editing: tpl
            )
        }
        .alert("Delete Template", isPresented: $showDeleteConfirm, presenting: deletingTemplate) { pt in
            Button("Delete", role: .destructive) {
                vm.deleteTemplate(id: pt.id)
                if inspectedId == pt.id { inspectedId = vm.filteredTemplates.first?.id }
                deletingTemplate = nil
            }
            Button("Cancel", role: .cancel) {
                deletingTemplate = nil
            }
        } message: { pt in
            Text("Permanently delete template “\(pt.title)”?")
        }
    }

    // MARK: - Header

    private var headerBar: some View {
        HStack(spacing: 10) {
            Image(systemName: "music.note.list")
                .font(.system(size: 14))
                .foregroundColor(Theme.blue)

            VStack(alignment: .leading, spacing: 1) {
                Text("STYLE & TEMPLATE LIBRARY")
                    .font(Theme.smallBold)
                    .foregroundColor(Theme.fg)
                Text("Discover templates, inspect model-specific metadata, or reuse prompts from your generated songs")
                    .font(.system(size: 10))
                    .foregroundColor(Theme.comment)
                    .lineLimit(1)
            }

            Spacer()

            Text("\(vm.filteredTemplates.count) of \(vm.templates.count) templates")
                .font(Theme.small)
                .foregroundColor(Theme.comment)

            Button(action: { showNewSheet = true }) {
                HStack(spacing: 4) {
                    Image(systemName: "plus").font(.system(size: 10, weight: .bold))
                    Text("New Template").font(Theme.smallBold)
                }
                .foregroundColor(Theme.blue)
                .padding(.horizontal, 9)
                .padding(.vertical, 4)
                .background(Theme.blue.opacity(0.15))
                .cornerRadius(5)
            }
            .buttonStyle(.plain)

            Button("Done") { dismiss() }
                .buttonStyle(.plain)
                .font(Theme.smallBold)
                .foregroundColor(Theme.fg)
                .padding(.horizontal, 10)
                .padding(.vertical, 4)
                .background(Theme.bgHighlight)
                .cornerRadius(5)
                .keyboardShortcut(.cancelAction)
        }
        .padding(.horizontal, 14)
        .padding(.vertical, 10)
        .background(Theme.bgFloat)
    }

    // MARK: - Left Browser Pane

    private var leftBrowserPane: some View {
        VStack(alignment: .leading, spacing: 8) {
            // Search + Sort
            HStack(spacing: 8) {
                HStack(spacing: 6) {
                    Image(systemName: "magnifyingglass")
                        .font(Theme.small)
                        .foregroundColor(vm.isSearching ? Theme.blue : Theme.comment)
                    TextField("Search title, genre, mood, instrument, BPM, key, model, date…", text: $vm.searchQuery)
                        .textFieldStyle(.plain)
                        .font(Theme.body)
                        .foregroundColor(Theme.fg)
                    if !vm.searchQuery.isEmpty {
                        Button(action: { vm.searchQuery = "" }) {
                            Image(systemName: "xmark.circle.fill")
                                .font(Theme.small)
                                .foregroundColor(Theme.comment)
                        }
                        .buttonStyle(.plain)
                    }
                }
                .padding(.horizontal, 8)
                .padding(.vertical, 6)
                .background(Theme.bgDark)
                .cornerRadius(6)
                .overlay(RoundedRectangle(cornerRadius: 6).stroke(Theme.border, lineWidth: 1))

                Picker("Sort", selection: $vm.sortColumn) {
                    if vm.isSearching { Text("Best Match").tag("match") }
                    Text("Created").tag("created")
                    Text("Title").tag("title")
                    Text("Genre").tag("genre")
                    Text("BPM").tag("bpm")
                    Text("Model").tag("model")
                }
                .labelsHidden()
                .pickerStyle(.menu)
                .frame(width: 96)
                .onChange(of: vm.sortColumn) { _, newCol in
                    vm.sortAscending = (newCol != "created")
                    vm.filterTemplates()
                }

                Button(action: {
                    vm.sortAscending.toggle()
                    vm.filterTemplates()
                }) {
                    Image(systemName: vm.sortAscending ? "arrow.up" : "arrow.down")
                        .font(.system(size: 10, weight: .bold))
                        .foregroundColor(Theme.fgDark)
                        .frame(width: 24, height: 24)
                        .background(Theme.bgDark)
                        .cornerRadius(5)
                        .overlay(RoundedRectangle(cornerRadius: 5).stroke(Theme.border, lineWidth: 1))
                }
                .buttonStyle(.plain)
                .help(vm.sortAscending ? "Ascending order" : "Descending order")
            }

            // Dynamic Model & Favorites metadata pills
            ScrollView(.horizontal, showsIndicators: false) {
                HStack(spacing: 5) {
                    let allSelected = vm.templateModelFilter == "all" && !vm.favoritesOnlyFilter
                    Button(action: {
                        vm.templateModelFilter = "all"
                        vm.favoritesOnlyFilter = false
                    }) {
                        HStack(spacing: 4) {
                            Text("All")
                            Text("\(vm.templates.count)")
                                .monospacedDigit()
                                .foregroundColor(allSelected ? Theme.fg : Theme.comment)
                        }
                        .font(.system(size: 10, weight: .semibold))
                        .foregroundColor(allSelected ? Theme.blue : Theme.fgDark)
                        .padding(.horizontal, 8)
                        .padding(.vertical, 3)
                        .background(allSelected ? Theme.blue.opacity(0.18) : Theme.bgDark)
                        .cornerRadius(5)
                        .overlay(RoundedRectangle(cornerRadius: 5).stroke(allSelected ? Theme.blue.opacity(0.55) : Theme.border, lineWidth: 1))
                    }
                    .buttonStyle(.plain)

                    ForEach(vm.availableModelFacets) { facet in
                        let selected = vm.templateModelFilter == facet.id
                        let accent: Color = facet.id == "universal" ? Theme.cyan : ModelFamily(rawValue: facet.id).accentColor
                        Button(action: { vm.templateModelFilter = selected ? "all" : facet.id }) {
                            HStack(spacing: 4) {
                                Text(facet.label)
                                Text("\(facet.count)")
                                    .monospacedDigit()
                                    .foregroundColor(selected ? Theme.fg : Theme.comment)
                            }
                            .font(.system(size: 10, weight: .semibold))
                            .foregroundColor(selected ? accent : Theme.fgDark)
                            .padding(.horizontal, 8)
                            .padding(.vertical, 3)
                            .background(selected ? accent.opacity(0.18) : Theme.bgDark)
                            .cornerRadius(5)
                            .overlay(RoundedRectangle(cornerRadius: 5).stroke(selected ? accent.opacity(0.55) : Theme.border, lineWidth: 1))
                        }
                        .buttonStyle(.plain)
                    }

                    if vm.favoriteTemplateCount > 0 || vm.favoritesOnlyFilter {
                        let selected = vm.favoritesOnlyFilter
                        Button(action: { vm.favoritesOnlyFilter.toggle() }) {
                            HStack(spacing: 4) {
                                Image(systemName: "star.fill").font(.system(size: 8))
                                Text("\(vm.favoriteTemplateCount)")
                                    .monospacedDigit()
                                    .foregroundColor(selected ? Theme.fg : Theme.comment)
                            }
                            .font(.system(size: 10, weight: .semibold))
                            .foregroundColor(selected ? Theme.orange : Theme.fgDark)
                            .padding(.horizontal, 8)
                            .padding(.vertical, 3)
                            .background(selected ? Theme.orange.opacity(0.18) : Theme.bgDark)
                            .cornerRadius(5)
                            .overlay(RoundedRectangle(cornerRadius: 5).stroke(selected ? Theme.orange.opacity(0.55) : Theme.border, lineWidth: 1))
                        }
                        .buttonStyle(.plain)
                    }
                }
            }

            // Dynamic Genre chips + active keyword tags
            if !vm.availableGenres.isEmpty || !vm.activeKeywords.isEmpty {
                ScrollView(.horizontal, showsIndicators: false) {
                    HStack(spacing: 5) {
                        if vm.selectedGenreFilter != "All" {
                            Button(action: { vm.selectedGenreFilter = "All" }) {
                                HStack(spacing: 3) {
                                    Text(vm.selectedGenreFilter)
                                    Image(systemName: "xmark").font(.system(size: 8))
                                }
                                .font(.system(size: 10, weight: .semibold))
                                .foregroundColor(Theme.bgDark)
                                .padding(.horizontal, 8).padding(.vertical, 2)
                                .background(Theme.cyan).cornerRadius(10)
                            }
                            .buttonStyle(.plain)
                        }
                        ForEach(vm.activeKeywords, id: \.self) { kw in
                            Button(action: { vm.removeKeyword(kw) }) {
                                HStack(spacing: 3) {
                                    Text("#\(kw)")
                                    Image(systemName: "xmark").font(.system(size: 8))
                                }
                                .font(.system(size: 10, weight: .semibold))
                                .foregroundColor(Theme.bgDark)
                                .padding(.horizontal, 8).padding(.vertical, 2)
                                .background(Theme.blue).cornerRadius(10)
                            }
                            .buttonStyle(.plain)
                        }
                        ForEach(vm.availableGenres) { item in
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
                                    .padding(.horizontal, 8).padding(.vertical, 2)
                                    .background(Theme.bgDark).cornerRadius(10)
                                    .overlay(RoundedRectangle(cornerRadius: 10).stroke(Theme.border.opacity(0.6), lineWidth: 1))
                                }
                                .buttonStyle(.plain)
                            }
                        }
                        if vm.hasActiveTemplateFilters {
                            Button("Reset All") { vm.resetTemplateFilters() }
                                .buttonStyle(.plain)
                                .font(.system(size: 10, weight: .semibold))
                                .foregroundColor(Theme.red)
                        }
                    }
                }
            }

            // Results List
            ScrollViewReader { proxy in
                ScrollView {
                    LazyVStack(spacing: 0) {
                        Color.clear.frame(height: 0).id("__browser_list_top__")
                        let firstRelated = vm.filteredTemplates.first { vm.relatedTemplateIDs.contains($0.id) }?.id
                        ForEach(vm.filteredTemplates) { pt in
                            if pt.id == firstRelated {
                                HStack(spacing: 5) {
                                    Image(systemName: "sparkles").font(.system(size: 9))
                                    Text("RELATED · SIMILAR STYLE OR MOOD")
                                        .font(.system(size: 9, weight: .semibold))
                                    Spacer()
                                }
                                .foregroundColor(Theme.purple)
                                .padding(.horizontal, 10)
                                .padding(.top, 8)
                                .padding(.bottom, 3)
                            }
                            browserRow(pt)
                            Divider().background(Theme.border.opacity(0.4))
                        }
                    }
                }
                .onChange(of: vm.templateModelFilter) { _, _ in proxy.scrollTo("__browser_list_top__", anchor: .top) }
                .onChange(of: vm.favoritesOnlyFilter) { _, _ in proxy.scrollTo("__browser_list_top__", anchor: .top) }
                .onChange(of: vm.selectedGenreFilter) { _, _ in proxy.scrollTo("__browser_list_top__", anchor: .top) }
                .onChange(of: vm.searchQuery) { _, _ in proxy.scrollTo("__browser_list_top__", anchor: .top) }
                .onChange(of: vm.filteredTemplates.count) { _, _ in proxy.scrollTo("__browser_list_top__", anchor: .top) }
            }
            .background(Theme.bgDark)
            .cornerRadius(6)
            .overlay(RoundedRectangle(cornerRadius: 6).stroke(Theme.border, lineWidth: 1))
            .overlay {
                if vm.filteredTemplates.isEmpty {
                    VStack(spacing: 8) {
                        Text("No templates match your filters.")
                            .font(Theme.body)
                            .foregroundColor(Theme.comment)
                        if vm.hasActiveTemplateFilters || vm.isSearching {
                            Button("Reset Filters") { vm.resetTemplateFilters() }
                                .buttonStyle(.plain)
                                .font(Theme.smallBold)
                                .foregroundColor(Theme.blue)
                        }
                    }
                }
            }
        }
        .padding(12)
    }

    private func browserRow(_ pt: PromptTemplate) -> some View {
        let isInspected = inspected?.id == pt.id
        let isHovered = hoveredId == pt.id
        let modelColor = pt.modelFamily?.accentColor ?? Theme.cyan

        return HStack(spacing: 8) {
            Button(action: { vm.toggleFavoriteTemplate(pt) }) {
                Image(systemName: pt.is_favorite ? "star.fill" : "star")
                    .font(.system(size: 11))
                    .foregroundColor(pt.is_favorite ? Theme.orange : Theme.comment.opacity(0.45))
            }
            .buttonStyle(.plain)

            VStack(alignment: .leading, spacing: 3) {
                HStack(spacing: 6) {
                    Text(pt.title)
                        .font(isInspected ? Theme.bodyBold : Theme.body)
                        .foregroundColor(isInspected ? Theme.blue : Theme.fg)
                        .lineLimit(1)

                    Text(pt.shortModelBadge)
                        .font(.system(size: 8, weight: .bold))
                        .foregroundColor(modelColor)
                        .padding(.horizontal, 5).padding(.vertical, 1)
                        .background(modelColor.opacity(0.16)).cornerRadius(3)

                    Spacer()

                    Text(pt.compactCreatedText)
                        .font(.system(size: 10, design: .monospaced))
                        .foregroundColor(Theme.comment)
                        .help("Created \(pt.exactCreatedText)")
                }

                HStack(spacing: 8) {
                    let genreText = [pt.genre, pt.subgenre].filter { !$0.isEmpty }.joined(separator: " / ")
                    if !genreText.isEmpty {
                        Text(genreText).foregroundColor(Theme.fgDark)
                    }
                    if let bpm = pt.bpm, bpm > 0 {
                        Text("\(bpm) BPM").font(Theme.mono).foregroundColor(Theme.yellow)
                    }
                    if let ks = pt.keyScaleDisplay {
                        Text(ks).font(Theme.mono).foregroundColor(Theme.cyan)
                    }
                    if pt.isInstrumentalTemplate {
                        Text("Instrumental").foregroundColor(Theme.green)
                    } else if !pt.vocal.isEmpty && pt.vocal.lowercased() != "unknown" {
                        Text(pt.vocal.capitalized).foregroundColor(Theme.comment)
                    }
                    Spacer()
                }
                .font(Theme.small)
                .lineLimit(1)
            }
        }
        .padding(.horizontal, 10)
        .padding(.vertical, 7)
        .background(isInspected ? Theme.blue.opacity(0.16) : (isHovered ? Theme.bgHighlight.opacity(0.35) : Color.clear))
        .contentShape(Rectangle())
        .onHover { hovering in
            if hovering { hoveredId = pt.id }
            else if hoveredId == pt.id { hoveredId = nil }
        }
        .onTapGesture {
            inspectedId = pt.id
            if let fam = pt.modelFamily {
                previewFamily = fam
            } else {
                previewFamily = vm.selectedModelFamily
            }
        }
        .onTapGesture(count: 2) {
            vm.selectTemplate(pt)
            dismiss()
        }
    }

    // MARK: - Right Inspector & Live Model-Specific Preview Pane

    @ViewBuilder
    private var rightInspectorPane: some View {
        if let pt = inspected {
            let spec = EngineCatalog.spec(for: previewFamily)
            let adapted = TemplateAdapter.adapt(pt, for: previewFamily, spec: spec)

            VStack(spacing: 0) {
                ScrollView {
                    VStack(alignment: .leading, spacing: 12) {
                        // Title + Origin + Created Timestamp
                        VStack(alignment: .leading, spacing: 5) {
                            HStack(alignment: .top, spacing: 8) {
                                Text(pt.title)
                                    .font(.system(size: 16, weight: .semibold))
                                    .foregroundColor(Theme.fg)
                                Spacer()
                                Button(action: { vm.toggleFavoriteTemplate(pt) }) {
                                    Image(systemName: pt.is_favorite ? "star.fill" : "star")
                                        .font(.system(size: 14))
                                        .foregroundColor(pt.is_favorite ? Theme.orange : Theme.comment)
                                }
                                .buttonStyle(.plain)
                            }

                            HStack(spacing: 8) {
                                let modelColor = pt.modelFamily?.accentColor ?? Theme.cyan
                                Label(pt.shortModelBadge, systemImage: "cpu")
                                    .font(.system(size: 10, weight: .semibold))
                                    .foregroundColor(modelColor)
                                    .padding(.horizontal, 6).padding(.vertical, 2)
                                    .background(modelColor.opacity(0.15)).cornerRadius(4)

                                if !pt.genre.isEmpty {
                                    Text(pt.genre)
                                        .font(.system(size: 10, weight: .medium))
                                        .foregroundColor(Theme.fgDark)
                                        .padding(.horizontal, 6).padding(.vertical, 2)
                                        .background(Theme.bgHighlight).cornerRadius(4)
                                }

                                Spacer()

                                Label(pt.exactCreatedText, systemImage: "clock")
                                    .font(.system(size: 10, design: .monospaced))
                                    .foregroundColor(Theme.comment)
                            }
                        }

                        // Musical Metadata Cards
                        LazyVGrid(columns: [GridItem(.adaptive(minimum: 110), spacing: 8)], alignment: .leading, spacing: 8) {
                            metaTile("GENRE", value: [pt.genre, pt.subgenre].filter { !$0.isEmpty }.joined(separator: " / "))
                            metaTile("TEMPO", value: pt.bpm.map { "\($0) BPM" } ?? "Auto")
                            metaTile("KEY / SCALE", value: pt.keyScaleDisplay ?? "Auto")
                            metaTile("METER", value: pt.time_signature)
                            metaTile("VOCAL", value: pt.isInstrumentalTemplate ? "Instrumental" : ([pt.vocal, pt.vocal_register ?? ""].filter { !$0.isEmpty && $0 != "unknown" && $0 != "none" }.joined(separator: " ").capitalized))
                            metaTile("DURATION", value: pt.duration.map { formatDur($0) } ?? "Auto")
                        }

                        // Clickable Moods / Instruments / Tags
                        let allChips = pt.moods + pt.instruments + pt.tags
                        if !allChips.isEmpty {
                            VStack(alignment: .leading, spacing: 5) {
                                Text("DISCOVERY TAGS (click to filter)")
                                    .font(.system(size: 9, weight: .bold))
                                    .foregroundColor(Theme.comment)
                                FlowLayout(spacing: 5) {
                                    ForEach(Array(NSOrderedSet(array: allChips).compactMap { $0 as? String }), id: \.self) { chip in
                                        let active = vm.activeKeywords.contains { $0.caseInsensitiveCompare(chip) == .orderedSame }
                                        Button(action: { vm.toggleKeyword(chip) }) {
                                            Text(chip)
                                                .font(.system(size: 10))
                                                .foregroundColor(active ? Theme.bgDark : Theme.fgDark)
                                                .padding(.horizontal, 7).padding(.vertical, 2)
                                                .background(active ? Theme.blue : Theme.bgDark)
                                                .cornerRadius(9)
                                                .overlay(RoundedRectangle(cornerRadius: 9).stroke(Theme.border, lineWidth: 1))
                                        }
                                        .buttonStyle(.plain)
                                    }
                                }
                            }
                        }

                        if !pt.pro_tip.isEmpty {
                            HStack(alignment: .top, spacing: 7) {
                                Image(systemName: "lightbulb.fill")
                                    .font(.system(size: 11))
                                    .foregroundColor(Theme.yellow)
                                Text(pt.pro_tip)
                                    .font(Theme.small)
                                    .foregroundColor(Theme.fgDark)
                            }
                            .padding(8)
                            .frame(maxWidth: .infinity, alignment: .leading)
                            .background(Theme.yellow.opacity(0.08))
                            .cornerRadius(6)
                            .overlay(RoundedRectangle(cornerRadius: 6).stroke(Theme.yellow.opacity(0.25), lineWidth: 1))
                        }

                        Divider().background(Theme.border)

                        // Live Model-Specific Output Preview
                        VStack(alignment: .leading, spacing: 8) {
                            HStack(spacing: 6) {
                                Text("MODEL-SPECIFIC OUTPUT PREVIEW")
                                    .font(.system(size: 10, weight: .bold))
                                    .foregroundColor(Theme.comment)
                                Spacer()
                                Picker("Preview Model", selection: $previewFamily) {
                                    ForEach(ModelFamily.allCases) { fam in
                                        Text(fam.displayName).tag(fam)
                                    }
                                }
                                .labelsHidden()
                                .pickerStyle(.menu)
                                .frame(width: 155)
                            }

                            // Model-specific metadata that will be populated
                            if !adapted.appliedMetadataSummary.isEmpty || !adapted.extraOptions.isEmpty {
                                FlowLayout(spacing: 5) {
                                    compatPill(adapted.compatibility, for: previewFamily)
                                    ForEach(adapted.appliedMetadataSummary, id: \.self) { item in
                                        Text(item)
                                            .font(.system(size: 10, design: .monospaced))
                                            .foregroundColor(Theme.cyan)
                                            .padding(.horizontal, 6).padding(.vertical, 2)
                                            .background(Theme.cyan.opacity(0.12))
                                            .cornerRadius(4)
                                    }
                                    if let st = adapted.steps {
                                        Text("steps=\(st)")
                                            .font(.system(size: 10, design: .monospaced))
                                            .foregroundColor(Theme.purple)
                                            .padding(.horizontal, 6).padding(.vertical, 2)
                                            .background(Theme.purple.opacity(0.12))
                                            .cornerRadius(4)
                                    }
                                    if let g = adapted.guidance {
                                        Text(String(format: "guidance=%.2f", g))
                                            .font(.system(size: 10, design: .monospaced))
                                            .foregroundColor(Theme.yellow)
                                            .padding(.horizontal, 6).padding(.vertical, 2)
                                            .background(Theme.yellow.opacity(0.12))
                                            .cornerRadius(4)
                                    }
                                }
                            }

                            Text(adapted.caption)
                                .font(Theme.mono)
                                .foregroundColor(Theme.fg)
                                .textSelection(.enabled)
                                .frame(maxWidth: .infinity, alignment: .leading)
                                .padding(10)
                                .background(Theme.bgDark)
                                .cornerRadius(6)
                                .overlay(RoundedRectangle(cornerRadius: 6).stroke(Theme.border, lineWidth: 1))

                            if !adapted.lyricStructure.isEmpty {
                                VStack(alignment: .leading, spacing: 5) {
                                    Text("LYRIC SEGMENTS / STRUCTURE")
                                        .font(.system(size: 10, weight: .bold))
                                        .foregroundColor(Theme.comment)
                                    FlowLayout(spacing: 4) {
                                        ForEach(Array(pt.lyricSegmentShortNames.enumerated()), id: \.offset) { _, seg in
                                            Text(seg)
                                                .font(.system(size: 10, weight: .medium))
                                                .foregroundColor(Theme.green)
                                                .padding(.horizontal, 6)
                                                .padding(.vertical, 2)
                                                .background(Theme.green.opacity(0.12))
                                                .cornerRadius(4)
                                        }
                                    }
                                    if adapted.lyricStructure.contains(" - ") {
                                        Text(adapted.lyricStructure)
                                            .font(Theme.mono)
                                            .foregroundColor(Theme.fgDark)
                                            .textSelection(.enabled)
                                            .frame(maxWidth: .infinity, alignment: .leading)
                                            .padding(8)
                                            .background(Theme.bgDark)
                                            .cornerRadius(6)
                                            .overlay(RoundedRectangle(cornerRadius: 6).stroke(Theme.border.opacity(0.7), lineWidth: 1))
                                    }
                                }
                            }
                        }
                    }
                    .padding(14)
                }

                Divider().background(Theme.border)

                // Footer Action Bar
                HStack(spacing: 8) {
                    Button(action: { editingTemplate = pt }) {
                        Label("Edit", systemImage: "pencil")
                            .font(Theme.smallMedium)
                            .foregroundColor(Theme.fgDark)
                            .padding(.horizontal, 9).padding(.vertical, 5)
                            .background(Theme.bgDark).cornerRadius(5)
                            .overlay(RoundedRectangle(cornerRadius: 5).stroke(Theme.border, lineWidth: 1))
                    }
                    .buttonStyle(.plain)

                    Button(action: { vm.duplicateTemplate(pt) }) {
                        Label("Duplicate", systemImage: "plus.square.on.square")
                            .font(Theme.smallMedium)
                            .foregroundColor(Theme.fgDark)
                            .padding(.horizontal, 9).padding(.vertical, 5)
                            .background(Theme.bgDark).cornerRadius(5)
                            .overlay(RoundedRectangle(cornerRadius: 5).stroke(Theme.border, lineWidth: 1))
                    }
                    .buttonStyle(.plain)

                    Button(action: {
                        deletingTemplate = pt
                        showDeleteConfirm = true
                    }) {
                        Image(systemName: "trash")
                            .font(Theme.small)
                            .foregroundColor(Theme.red)
                            .padding(.horizontal, 8).padding(.vertical, 5)
                            .background(Theme.bgDark).cornerRadius(5)
                            .overlay(RoundedRectangle(cornerRadius: 5).stroke(Theme.border, lineWidth: 1))
                    }
                    .buttonStyle(.plain)
                    .help("Delete template")

                    Spacer()

                    Button(action: {
                        vm.selectTemplate(pt)
                        dismiss()
                    }) {
                        let targetLabel: String = {
                            if let fam = pt.modelFamily, vm.hasAvailableModel(for: fam) {
                                return fam.displayName
                            }
                            return vm.selectedModelFamily.displayName
                        }()
                        HStack(spacing: 5) {
                            Image(systemName: "checkmark.circle.fill")
                                .font(.system(size: 11))
                            Text("Use with \(targetLabel)")
                                .font(Theme.smallBold)
                        }
                        .foregroundColor(Theme.bgDark)
                        .padding(.horizontal, 12).padding(.vertical, 6)
                        .background(Theme.blue)
                        .cornerRadius(6)
                    }
                    .buttonStyle(.plain)
                    .keyboardShortcut(.return, modifiers: [])
                }
                .padding(.horizontal, 14)
                .padding(.vertical, 10)
                .background(Theme.bgFloat)
            }
            .background(Theme.bg)
        } else {
            VStack(spacing: 8) {
                Image(systemName: "music.note.list")
                    .font(.system(size: 28))
                    .foregroundColor(Theme.comment)
                Text("Select a template to inspect")
                    .font(Theme.body)
                    .foregroundColor(Theme.comment)
            }
            .frame(maxWidth: .infinity, maxHeight: .infinity)
            .background(Theme.bg)
        }
    }

    private func metaTile(_ label: String, value: String) -> some View {
        VStack(alignment: .leading, spacing: 2) {
            Text(label)
                .font(.system(size: 9, weight: .bold))
                .foregroundColor(Theme.comment)
            Text(value.isEmpty ? "—" : value)
                .font(Theme.smallMedium)
                .foregroundColor(Theme.fg)
                .lineLimit(1)
        }
        .padding(.horizontal, 8)
        .padding(.vertical, 6)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(Theme.bgDark)
        .cornerRadius(5)
        .overlay(RoundedRectangle(cornerRadius: 5).stroke(Theme.border.opacity(0.6), lineWidth: 1))
    }

    private func compatPill(_ compat: AdaptedTemplateResult.Compatibility, for fam: ModelFamily) -> some View {
        let (text, color): (String, Color) = switch compat {
        case .native(let name): ("Native \(name)", Theme.green)
        case .universal: ("Generated for \(fam.displayName)", Theme.cyan)
        case .adapted(let from): ("Adapted from \(from)", Theme.yellow)
        }
        return Text(text)
            .font(.system(size: 10, weight: .semibold))
            .foregroundColor(color)
            .padding(.horizontal, 6).padding(.vertical, 2)
            .background(color.opacity(0.15))
            .cornerRadius(4)
    }

    private func formatDur(_ sec: Double) -> String {
        let t = Int(sec.rounded())
        return String(format: "%d:%02d", t / 60, t % 60)
    }
}
