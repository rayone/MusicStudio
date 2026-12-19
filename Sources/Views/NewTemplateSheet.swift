import SwiftUI

public struct NewTemplateSheet: View {
    @ObservedObject var vm: StudioViewModel
    @Binding var isPresented: Bool
    private let editingTemplate: PromptTemplate?

    @State private var title: String = ""
    @State private var targetModelFamily: String = "universal"
    @State private var genre: String = ""
    @State private var subgenre: String = ""
    @State private var bpmText: String = ""
    @State private var durationText: String = ""
    @State private var selectedKey: String = "None"
    @State private var selectedScale: String = "None"
    @State private var isInstrumental: Bool = false
    @State private var vocal: String = "unknown"
    @State private var timeSignature: String = "4/4"
    @State private var language: String = "english"
    @State private var vocalRegister: String = ""
    @State private var moodsText: String = ""
    @State private var instrumentsText: String = ""
    @State private var tagsText: String = ""
    @State private var proTip: String = ""
    @State private var caption: String = ""
    @State private var lyricStructure: String = ""
    @State private var saveActiveModelParams: Bool = true

    private let keyOptions = ["None", "C", "C#", "D", "Eb", "E", "F", "F#", "G", "Ab", "A", "Bb", "B"]
    private let scaleOptions = ["None", "major", "minor"]
    private let vocalOptions = ["unknown", "instrumental", "male", "female", "duet", "choir"]
    private let timeSigOptions = ["4/4", "3/4", "6/8", "2/4", "5/4", "7/8", "12/8"]
    private let registerOptions = ["", "soprano", "mezzo-soprano", "alto", "tenor", "baritone", "bass", "choir"]

    public init(vm: StudioViewModel, isPresented: Binding<Bool>, editing: PromptTemplate? = nil) {
        self.vm = vm
        self._isPresented = isPresented
        self.editingTemplate = editing

        if let tpl = editing {
            _title = State(initialValue: tpl.title)
            _targetModelFamily = State(initialValue: tpl.normalizedModelFamily ?? "universal")
            _genre = State(initialValue: tpl.genre)
            _subgenre = State(initialValue: tpl.subgenre)
            _bpmText = State(initialValue: tpl.bpm.map(String.init) ?? "")
            _durationText = State(initialValue: tpl.duration.map { "\(Int($0.rounded()))" } ?? "")
            _selectedKey = State(initialValue: tpl.key ?? "None")
            _selectedScale = State(initialValue: tpl.scale ?? "None")
            _isInstrumental = State(initialValue: tpl.isInstrumentalTemplate)
            _vocal = State(initialValue: tpl.vocal.isEmpty ? "unknown" : tpl.vocal)
            _timeSignature = State(initialValue: tpl.time_signature.isEmpty ? "4/4" : tpl.time_signature)
            _language = State(initialValue: tpl.language.isEmpty ? "english" : tpl.language)
            _vocalRegister = State(initialValue: tpl.vocal_register ?? "")
            _moodsText = State(initialValue: tpl.moods.joined(separator: ", "))
            _instrumentsText = State(initialValue: tpl.instruments.joined(separator: ", "))
            _tagsText = State(initialValue: tpl.tags.joined(separator: ", "))
            _proTip = State(initialValue: tpl.pro_tip)
            _caption = State(initialValue: tpl.caption)
            _lyricStructure = State(initialValue: tpl.lyric_structure)
            _saveActiveModelParams = State(initialValue: false)
        } else {
            _title = State(initialValue: vm.suggestedNewTemplateName())
            _targetModelFamily = State(initialValue: vm.selectedModelFamily.rawValue.isEmpty ? "universal" : vm.selectedModelFamily.rawValue)
            _caption = State(initialValue: vm.caption)
            _lyricStructure = State(initialValue: TemplateAdapter.extractLyricSegments(from: vm.lyrics))
            _isInstrumental = State(initialValue: vm.isInstrumental)
            if vm.isInstrumental {
                _vocal = State(initialValue: "instrumental")
                _language = State(initialValue: "instrumental")
            }
            if vm.engineSupportsDuration && vm.duration > 0 {
                _durationText = State(initialValue: "\(Int(vm.duration.rounded()))")
            } else if vm.timeWishSeconds > 0 {
                _durationText = State(initialValue: "\(Int(vm.timeWishSeconds.rounded()))")
            }

            // Pull explicit engine metadata controls (e.g. ACE Music bpm/keyscale/timesignature)
            if let bpmVal = vm.extraOptions["bpm"]?.number, bpmVal > 0 {
                _bpmText = State(initialValue: "\(Int(bpmVal.rounded()))")
            }
            if let ks = vm.extraOptions["keyscale"]?.text, ks != "auto" {
                let parts = ks.split(separator: " ").map(String.init)
                if let k = parts.first {
                    let asciiKey = k.replacingOccurrences(of: "♭", with: "b")
                    if ["C", "C#", "D", "Eb", "E", "F", "F#", "G", "Ab", "A", "Bb", "B"].contains(asciiKey) {
                        _selectedKey = State(initialValue: asciiKey)
                    }
                }
                if parts.count > 1, ["major", "minor"].contains(parts[1].lowercased()) {
                    _selectedScale = State(initialValue: parts[1].lowercased())
                }
            }
            if let ts = vm.extraOptions["timesignature"]?.text, ts != "auto" {
                let tsMap = ["2": "2/4", "3": "3/4", "4": "4/4", "6": "6/8"]
                _timeSignature = State(initialValue: tsMap[ts] ?? ts)
            }

            if let sel = vm.selectedTemplate {
                _genre = State(initialValue: sel.genre)
                _subgenre = State(initialValue: sel.subgenre)
                if !vm.isInstrumental {
                    _vocal = State(initialValue: sel.vocal.isEmpty ? "unknown" : sel.vocal)
                    _vocalRegister = State(initialValue: sel.vocal_register ?? "")
                    _language = State(initialValue: sel.language.isEmpty ? "english" : sel.language)
                }
                if _bpmText.wrappedValue.isEmpty, let bpm = sel.bpm {
                    _bpmText = State(initialValue: "\(bpm)")
                }
                if _selectedKey.wrappedValue == "None", let key = sel.key, !key.isEmpty {
                    _selectedKey = State(initialValue: key)
                }
                if _selectedScale.wrappedValue == "None", let scale = sel.scale, !scale.isEmpty {
                    _selectedScale = State(initialValue: scale)
                }
                _moodsText = State(initialValue: sel.moods.joined(separator: ", "))
                _instrumentsText = State(initialValue: sel.instruments.joined(separator: ", "))
                _tagsText = State(initialValue: sel.tags.joined(separator: ", "))
            }
        }
    }

    private var isEditing: Bool { editingTemplate != nil }

    public var body: some View {
        VStack(spacing: 0) {
            // Header
            HStack {
                VStack(alignment: .leading, spacing: 2) {
                    Text(isEditing ? "Edit Style Template" : "New Style Template")
                        .font(Theme.bodyBold)
                        .foregroundColor(Theme.fg)
                    Text(isEditing
                         ? "Update template metadata, target model, and prompt"
                         : "Save a reusable Universal or model-specific template to your library")
                        .font(Theme.small)
                        .foregroundColor(Theme.comment)
                }
                Spacer()

                Button("Cancel") {
                    isPresented = false
                }
                .buttonStyle(.plain)
                .font(Theme.small)
                .foregroundColor(Theme.comment)
                .padding(.horizontal, 10)
                .padding(.vertical, 5)
                .background(Theme.bgDark)
                .cornerRadius(4)
                .fixedSize(horizontal: true, vertical: false)
                .keyboardShortcut(.cancelAction)

                Button(action: savePreset) {
                    HStack(spacing: 4) {
                        Image(systemName: "checkmark")
                            .font(.system(size: 10, weight: .bold))
                        Text(isEditing ? "Save Changes" : "Save Template")
                            .font(Theme.smallBold)
                    }
                    .foregroundColor(title.trimmingCharacters(in: .whitespaces).isEmpty ? Theme.comment : Theme.bgDark)
                    .padding(.horizontal, 12)
                    .padding(.vertical, 5)
                    .background(title.trimmingCharacters(in: .whitespaces).isEmpty ? Theme.bgHighlight : Theme.blue)
                    .cornerRadius(4)
                }
                .buttonStyle(.plain)
                .fixedSize(horizontal: true, vertical: false)
                .disabled(title.trimmingCharacters(in: .whitespaces).isEmpty)
            }
            .padding(14)
            .background(Theme.bgFloat)

            Divider().background(Theme.border)

            GeometryReader { geo in
                ScrollView(.vertical) {
                    VStack(alignment: .leading, spacing: 12) {
                        // Title & Target Model Row
                        HStack(alignment: .top, spacing: 12) {
                            VStack(alignment: .leading, spacing: 4) {
                                Text("STYLE / MUSIC TYPE NAME *")
                                    .font(Theme.smallBold)
                                    .foregroundColor(Theme.comment)
                                TextField("e.g. Dark Ethereal Atmospheric Trance, Cozy Lo-Fi Chillhop", text: $title)
                                    .textFieldStyle(.plain)
                                    .font(Theme.body)
                                    .foregroundColor(Theme.fg)
                                    .padding(6)
                                    .background(Theme.bgDark)
                                    .cornerRadius(4)
                                    .overlay(RoundedRectangle(cornerRadius: 4).stroke(Theme.border, lineWidth: 1))
                            }
                            .frame(minWidth: 0, maxWidth: .infinity)

                            VStack(alignment: .leading, spacing: 4) {
                                Text("TARGET MODEL")
                                    .font(Theme.smallBold)
                                    .foregroundColor(Theme.comment)
                                Picker("", selection: $targetModelFamily) {
                                    Text("Universal (All Models)").tag("universal")
                                    Divider()
                                    ForEach(ModelFamily.allCases) { fam in
                                        Text(fam.displayName).tag(fam.rawValue)
                                    }
                                }
                                .labelsHidden()
                                .pickerStyle(.menu)
                                .frame(width: 184)
                            }
                            .fixedSize(horizontal: true, vertical: false)
                        }

                        // Genre & Subgenre & Instrumental Row
                        HStack(alignment: .top, spacing: 12) {
                            VStack(alignment: .leading, spacing: 4) {
                                Text("GENRE")
                                    .font(Theme.smallBold)
                                    .foregroundColor(Theme.comment)
                                TextField("e.g. Electronic, Pop, Jazz", text: $genre)
                                    .textFieldStyle(.plain)
                                    .font(Theme.body)
                                    .foregroundColor(Theme.fg)
                                    .padding(6)
                                    .background(Theme.bgDark)
                                    .cornerRadius(4)
                                    .overlay(RoundedRectangle(cornerRadius: 4).stroke(Theme.border, lineWidth: 1))
                            }
                            .frame(minWidth: 0, maxWidth: .infinity)

                            VStack(alignment: .leading, spacing: 4) {
                                Text("SUBGENRE")
                                    .font(Theme.smallBold)
                                    .foregroundColor(Theme.comment)
                                TextField("e.g. Dub Techno, Dark Pop", text: $subgenre)
                                    .textFieldStyle(.plain)
                                    .font(Theme.body)
                                    .foregroundColor(Theme.fg)
                                    .padding(6)
                                    .background(Theme.bgDark)
                                    .cornerRadius(4)
                                    .overlay(RoundedRectangle(cornerRadius: 4).stroke(Theme.border, lineWidth: 1))
                            }
                            .frame(minWidth: 0, maxWidth: .infinity)

                            VStack(alignment: .leading, spacing: 4) {
                                Text("TYPE")
                                    .font(Theme.smallBold)
                                    .foregroundColor(Theme.comment)
                                Toggle("Instrumental", isOn: $isInstrumental)
                                    .toggleStyle(.checkbox)
                                    .font(Theme.body)
                                    .foregroundColor(isInstrumental ? Theme.green : Theme.fgDark)
                                    .padding(.top, 5)
                                    .onChange(of: isInstrumental) { _, inst in
                                        if inst { vocal = "instrumental" }
                                        else if vocal == "instrumental" { vocal = "unknown" }
                                    }
                            }
                            .frame(width: 108, alignment: .leading)
                        }

                        // Tempo & Harmony row
                        HStack(alignment: .top, spacing: 10) {
                            VStack(alignment: .leading, spacing: 4) {
                                Text("BPM")
                                    .font(Theme.smallBold)
                                    .foregroundColor(Theme.comment)
                                TextField("126", text: $bpmText)
                                    .textFieldStyle(.plain)
                                    .font(Theme.mono)
                                    .foregroundColor(Theme.fg)
                                    .padding(6)
                                    .background(Theme.bgDark)
                                    .cornerRadius(4)
                                    .overlay(RoundedRectangle(cornerRadius: 4).stroke(Theme.border, lineWidth: 1))
                                    .frame(width: 70)
                            }

                            VStack(alignment: .leading, spacing: 4) {
                                Text("DURATION (s)")
                                    .font(Theme.smallBold)
                                    .foregroundColor(Theme.comment)
                                TextField("210", text: $durationText)
                                    .textFieldStyle(.plain)
                                    .font(Theme.mono)
                                    .foregroundColor(Theme.fg)
                                    .padding(6)
                                    .background(Theme.bgDark)
                                    .cornerRadius(4)
                                    .overlay(RoundedRectangle(cornerRadius: 4).stroke(Theme.border, lineWidth: 1))
                                    .frame(width: 82)
                            }

                            VStack(alignment: .leading, spacing: 4) {
                                Text("KEY")
                                    .font(Theme.smallBold)
                                    .foregroundColor(Theme.comment)
                                Picker("", selection: $selectedKey) {
                                    ForEach(keyOptions, id: \.self) { Text($0).tag($0) }
                                }
                                .labelsHidden()
                                .pickerStyle(.menu)
                                .frame(width: 76)
                            }

                            VStack(alignment: .leading, spacing: 4) {
                                Text("SCALE")
                                    .font(Theme.smallBold)
                                    .foregroundColor(Theme.comment)
                                Picker("", selection: $selectedScale) {
                                    ForEach(scaleOptions, id: \.self) { Text($0).tag($0) }
                                }
                                .labelsHidden()
                                .pickerStyle(.menu)
                                .frame(width: 88)
                            }

                            VStack(alignment: .leading, spacing: 4) {
                                Text("METER")
                                    .font(Theme.smallBold)
                                    .foregroundColor(Theme.comment)
                                Picker("", selection: $timeSignature) {
                                    ForEach(timeSigOptions, id: \.self) { Text($0).tag($0) }
                                }
                                .labelsHidden()
                                .pickerStyle(.menu)
                                .frame(width: 76)
                            }

                            Spacer(minLength: 0)
                        }

                        // Vocal & Language row
                        if !isInstrumental {
                            HStack(alignment: .top, spacing: 10) {
                                VStack(alignment: .leading, spacing: 4) {
                                    Text("VOCAL")
                                        .font(Theme.smallBold)
                                        .foregroundColor(Theme.comment)
                                    Picker("", selection: $vocal) {
                                        ForEach(vocalOptions, id: \.self) { Text($0).tag($0) }
                                    }
                                    .labelsHidden()
                                    .pickerStyle(.menu)
                                    .frame(width: 108)
                                }

                                VStack(alignment: .leading, spacing: 4) {
                                    Text("REGISTER")
                                        .font(Theme.smallBold)
                                        .foregroundColor(Theme.comment)
                                    Picker("", selection: $vocalRegister) {
                                        ForEach(registerOptions, id: \.self) { reg in
                                            Text(reg.isEmpty ? "Any" : reg.capitalized).tag(reg)
                                        }
                                    }
                                    .labelsHidden()
                                    .pickerStyle(.menu)
                                    .frame(width: 112)
                                }

                                VStack(alignment: .leading, spacing: 4) {
                                    Text("LANGUAGE")
                                        .font(Theme.smallBold)
                                        .foregroundColor(Theme.comment)
                                    TextField("english", text: $language)
                                        .textFieldStyle(.plain)
                                        .font(Theme.body)
                                        .foregroundColor(Theme.fg)
                                        .padding(6)
                                        .background(Theme.bgDark)
                                        .cornerRadius(4)
                                        .overlay(RoundedRectangle(cornerRadius: 4).stroke(Theme.border, lineWidth: 1))
                                        .frame(width: 136)
                                }

                                Spacer(minLength: 0)
                            }
                        }

                        // Model parameters capture toggle
                        if targetModelFamily == vm.selectedModelFamily.rawValue {
                            Toggle("Capture current \(vm.selectedModelFamily.displayName) engine parameters (steps, guidance, solver)", isOn: $saveActiveModelParams)
                                .toggleStyle(.checkbox)
                                .font(Theme.small)
                                .foregroundColor(Theme.fgDark)
                                .fixedSize(horizontal: false, vertical: true)
                        }

                        // Keywords & Tags row
                        HStack(alignment: .top, spacing: 10) {
                            VStack(alignment: .leading, spacing: 4) {
                                Text("INSTRUMENTS")
                                    .font(Theme.smallBold)
                                    .foregroundColor(Theme.comment)
                                TextField("e.g. 808 bass, analog synth, piano", text: $instrumentsText)
                                    .textFieldStyle(.plain)
                                    .font(Theme.body)
                                    .foregroundColor(Theme.fg)
                                    .padding(6)
                                    .background(Theme.bgDark)
                                    .cornerRadius(4)
                                    .overlay(RoundedRectangle(cornerRadius: 4).stroke(Theme.border, lineWidth: 1))
                            }
                            .frame(minWidth: 0, maxWidth: .infinity)

                            VStack(alignment: .leading, spacing: 4) {
                                Text("MOODS")
                                    .font(Theme.smallBold)
                                    .foregroundColor(Theme.comment)
                                TextField("e.g. dark, hypnotic, ethereal", text: $moodsText)
                                    .textFieldStyle(.plain)
                                    .font(Theme.body)
                                    .foregroundColor(Theme.fg)
                                    .padding(6)
                                    .background(Theme.bgDark)
                                    .cornerRadius(4)
                                    .overlay(RoundedRectangle(cornerRadius: 4).stroke(Theme.border, lineWidth: 1))
                            }
                            .frame(minWidth: 0, maxWidth: .infinity)

                            VStack(alignment: .leading, spacing: 4) {
                                Text("TAGS")
                                    .font(Theme.smallBold)
                                    .foregroundColor(Theme.comment)
                                TextField("e.g. night drive, cinematic", text: $tagsText)
                                    .textFieldStyle(.plain)
                                    .font(Theme.body)
                                    .foregroundColor(Theme.fg)
                                    .padding(6)
                                    .background(Theme.bgDark)
                                    .cornerRadius(4)
                                    .overlay(RoundedRectangle(cornerRadius: 4).stroke(Theme.border, lineWidth: 1))
                            }
                            .frame(minWidth: 0, maxWidth: .infinity)
                        }

                        // Pro Tip
                        VStack(alignment: .leading, spacing: 4) {
                            Text("PRODUCTION NOTES / TIP")
                                .font(Theme.smallBold)
                                .foregroundColor(Theme.comment)
                            TextField("e.g. Works best with Score First enabled and sparse chorus lyrics", text: $proTip)
                                .textFieldStyle(.plain)
                                .font(Theme.body)
                                .foregroundColor(Theme.fg)
                                .padding(6)
                                .background(Theme.bgDark)
                                .cornerRadius(4)
                                .overlay(RoundedRectangle(cornerRadius: 4).stroke(Theme.border, lineWidth: 1))
                        }
                        .frame(minWidth: 0, maxWidth: .infinity)

                        // Caption / Style Prompt
                        VStack(alignment: .leading, spacing: 6) {
                            HStack {
                                Text("STYLE PROMPT / CAPTION")
                                    .font(Theme.smallBold)
                                    .foregroundColor(Theme.comment)
                                Spacer()
                                Button("Copy from Studio Editor") {
                                    caption = vm.caption
                                }
                                .buttonStyle(.plain)
                                .font(Theme.small)
                                .foregroundColor(Theme.blue)
                            }

                            TextEditor(text: $caption)
                                .font(Theme.monoBody)
                                .foregroundColor(Theme.fg)
                                .scrollContentBackground(.hidden)
                                .padding(8)
                                .background(Theme.bgDark)
                                .cornerRadius(6)
                                .overlay(RoundedRectangle(cornerRadius: 6).stroke(Theme.border, lineWidth: 1))
                                .frame(maxWidth: .infinity)
                                .frame(height: 145)
                        }

                        // Lyric Segments / Song Structure Blueprint
                        VStack(alignment: .leading, spacing: 6) {
                            HStack {
                                Text("LYRIC SEGMENTS / STRUCTURE (section tags only)")
                                    .font(Theme.smallBold)
                                    .foregroundColor(Theme.comment)
                                Spacer()
                                Button("Extract from Studio Lyrics") {
                                    lyricStructure = TemplateAdapter.extractLyricSegments(from: vm.lyrics)
                                }
                                .buttonStyle(.plain)
                                .font(Theme.small)
                                .foregroundColor(Theme.green)
                            }

                            TextEditor(text: $lyricStructure)
                                .font(Theme.mono)
                                .foregroundColor(Theme.fg)
                                .scrollContentBackground(.hidden)
                                .padding(8)
                                .background(Theme.bgDark)
                                .cornerRadius(6)
                                .overlay(RoundedRectangle(cornerRadius: 6).stroke(Theme.border, lineWidth: 1))
                                .frame(maxWidth: .infinity)
                                .frame(height: 104)
                        }
                    }
                    .padding(14)
                    .frame(width: max(0, geo.size.width), alignment: .leading)
                }
            }
        }
        .frame(minWidth: 560, idealWidth: 740, maxWidth: .infinity,
               minHeight: 480, idealHeight: 680, maxHeight: .infinity)
        .background(Theme.bg)
        .preferredColorScheme(.dark)
        .resizableSheet(minWidth: 560, minHeight: 480, idealWidth: 740, idealHeight: 680)
    }

    private func savePreset() {
        let t = title.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !t.isEmpty else { return }

        let bpmInt = Int(bpmText.trimmingCharacters(in: .whitespacesAndNewlines))
        let durVal = Double(durationText.trimmingCharacters(in: .whitespacesAndNewlines))
        let keyVal = selectedKey == "None" ? nil : selectedKey
        let scaleVal = selectedScale == "None" ? nil : selectedScale
        let familyVal: String? = (targetModelFamily == "universal" || targetModelFamily.isEmpty) ? nil : targetModelFamily

        let moods = moodsText.split(separator: ",").map { $0.trimmingCharacters(in: .whitespaces) }.filter { !$0.isEmpty }
        let insts = instrumentsText.split(separator: ",").map { $0.trimmingCharacters(in: .whitespaces) }.filter { !$0.isEmpty }
        let tags = tagsText.split(separator: ",").map { $0.trimmingCharacters(in: .whitespaces) }.filter { !$0.isEmpty }

        let modelParams: String? = {
            if saveActiveModelParams && familyVal == vm.selectedModelFamily.rawValue {
                return vm.currentModelParamsJSON()
            }
            return editingTemplate?.model_params
        }()

        if let existing = editingTemplate {
            vm.updateTemplate(
                id: existing.id,
                title: t,
                genre: genre.trimmingCharacters(in: .whitespaces),
                subgenre: subgenre.trimmingCharacters(in: .whitespaces),
                bpm: bpmInt,
                key: keyVal,
                scale: scaleVal,
                vocal: isInstrumental ? "instrumental" : vocal,
                time_signature: timeSignature,
                vocal_register: vocalRegister.isEmpty ? nil : vocalRegister,
                language: isInstrumental ? "instrumental" : language.trimmingCharacters(in: .whitespaces),
                pro_tip: proTip.trimmingCharacters(in: .whitespaces),
                caption: caption.trimmingCharacters(in: .whitespacesAndNewlines),
                moods: moods,
                instruments: insts,
                tags: tags,
                model_family: familyVal,
                duration: durVal,
                model_params: modelParams,
                instrumental: isInstrumental,
                lyric_structure: lyricStructure.trimmingCharacters(in: .whitespacesAndNewlines)
            )
        } else {
            _ = vm.createTemplate(
                title: t,
                genre: genre.trimmingCharacters(in: .whitespaces),
                subgenre: subgenre.trimmingCharacters(in: .whitespaces),
                bpm: bpmInt,
                key: keyVal,
                scale: scaleVal,
                vocal: isInstrumental ? "instrumental" : vocal,
                time_signature: timeSignature,
                vocal_register: vocalRegister.isEmpty ? nil : vocalRegister,
                language: isInstrumental ? "instrumental" : language.trimmingCharacters(in: .whitespaces),
                pro_tip: proTip.trimmingCharacters(in: .whitespaces),
                caption: caption.trimmingCharacters(in: .whitespacesAndNewlines),
                moods: moods,
                instruments: insts,
                tags: tags,
                model_family: familyVal,
                duration: durVal,
                model_params: modelParams,
                instrumental: isInstrumental,
                lyric_structure: lyricStructure.trimmingCharacters(in: .whitespacesAndNewlines)
            )
        }

        isPresented = false
    }
}
