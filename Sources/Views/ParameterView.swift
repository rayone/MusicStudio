import SwiftUI

public struct ParameterView: View {
    @ObservedObject var vm: StudioViewModel

    public init(vm: StudioViewModel) {
        self.vm = vm
    }

    public var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            HStack {
                Text("GENERATION PARAMETERS")
                    .font(Theme.smallBold)
                    .foregroundColor(Theme.comment)
                Spacer()

                Button(action: {
                    vm.toggleInstrumental()
                }) {
                    HStack(spacing: 4) {
                        Image(systemName: vm.isInstrumental ? "checkmark.square.fill" : "square")
                        Text("Instrumental")
                    }
                    .font(Theme.small)
                    .foregroundColor(vm.isInstrumental ? Theme.green : Theme.comment)
                }
                .buttonStyle(.plain)
                .help("Generate an instrumental track with no vocals (collapses the Lyrics pane)")

                Text(vm.selectedModelFamily.displayName)
                    .font(Theme.smallMedium)
                    .foregroundColor(Theme.blue)
                    .padding(.horizontal, 6)
                    .padding(.vertical, 2)
                    .background(Theme.blue.opacity(0.12))
                    .cornerRadius(4)
            }

            // Line 1: Duration (engines that take a length) and Steps. Steps is one slider whose
            // stops are the engine's presets (Draft, Default, Quality); an engine without presets
            // gets a plain steps slider.
            HStack(alignment: .top, spacing: 16) {
                if vm.engineSupportsDuration {
                    VStack(alignment: .leading, spacing: 4) {
                        HStack {
                            Text("Duration")
                                .font(Theme.small)
                                .foregroundColor(Theme.fgDark)
                            Spacer()
                            Text("\(Int(vm.duration))s")
                                .font(Theme.monoBody)
                                .foregroundColor(Theme.cyan)
                        }
                        Slider(value: $vm.duration, in: vm.engineSpec?.durationRange ?? 10...360, step: 5)
                            .tint(Theme.cyan)
                    }
                    .frame(maxWidth: .infinity)
                }

                if let spec = vm.engineSpec, spec.control("steps") != nil {
                    VStack(alignment: .leading, spacing: 4) {
                        HStack(spacing: 6) {
                            Text("Steps")
                                .font(Theme.small)
                                .foregroundColor(Theme.fgDark)
                            Spacer()
                            if let name = vm.activePreset {
                                Text(name.capitalized)
                                    .font(Theme.small)
                                    .foregroundColor(Theme.comment)
                            }
                            Text("\(vm.steps)")
                                .font(Theme.monoBody)
                                .foregroundColor(Theme.purple)
                        }
                        stepsSlider(spec)
                    }
                    .frame(maxWidth: .infinity)
                }
            }

            // Line 2: Guidance & Run Controls (Seed / Format / Batch)
            HStack(alignment: .top, spacing: 16) {
                // Guidance and planning, shown only for engines that list them
                VStack(alignment: .leading, spacing: 6) {
                    if let control = vm.engineSpec?.control("guidance"), let lo = control.min, let hi = control.max {
                        HStack {
                            Text(control.label)
                                .font(Theme.small)
                                .foregroundColor(Theme.fgDark)
                            Spacer()
                            Text(String(format: "%.2f", vm.guidance))
                                .font(Theme.monoBody)
                                .foregroundColor(Theme.yellow)
                        }
                        Slider(value: $vm.guidance, in: lo...hi, step: control.step ?? 0.05)
                            .tint(Theme.yellow)
                    }

                    if let control = vm.engineSpec?.control("cot"), let values = control.values {
                        HStack {
                            Text("\(control.label):")
                                .font(Theme.small)
                                .foregroundColor(Theme.fgDark)
                            Picker("", selection: $vm.cotMode) {
                                ForEach(CoTMode.allCases.filter { values.contains($0.rawValue) }) { mode in
                                    Text(mode.displayName).tag(mode)
                                }
                            }
                            .pickerStyle(.menu)
                            .frame(maxWidth: .infinity)
                        }
                        .padding(.top, 2)
                    }

                    // The engine's own controls with no dedicated field, drawn from its manifest.
                    ForEach(vm.engineSpec?.extraControls ?? [], id: \.name) { control in
                        extraControlRow(control)
                    }
                }
                .frame(maxWidth: .infinity)
                // Column 2: Seed, Format, Batch (FR-010 / Formatting)
                VStack(alignment: .leading, spacing: 4) {
                    // 1st Row: Labels
                    HStack(spacing: 8) {
                        Text("Seed")
                            .font(Theme.small)
                            .foregroundColor(Theme.fgDark)
                            .frame(width: 105, alignment: .leading)

                        Spacer()

                        Text("Format")
                            .font(Theme.small)
                            .foregroundColor(Theme.fgDark)
                            .frame(width: 75, alignment: .leading)

                        Spacer()

                        Text("Batch")
                            .font(Theme.small)
                            .foregroundColor(Theme.fgDark)
                            .frame(width: 55, alignment: .trailing)
                    }

                    // 2nd Row: Controls (Seed 1/4 size + lock, format dropdown, batch count)
                    HStack(spacing: 8) {
                        // Seed input + lock
                        HStack(spacing: 4) {
                            if vm.isSeedLocked {
                                TextField("Seed", text: $vm.lockedSeedString)
                                    .textFieldStyle(.plain)
                                    .font(Theme.mono)
                                    .foregroundColor(Theme.fg)
                                    .frame(width: 65)
                            } else {
                                Text("Random")
                                    .font(Theme.small)
                                    .foregroundColor(Theme.green)
                                    .frame(width: 65, alignment: .leading)
                            }

                            Button(action: {
                                if vm.isSeedLocked {
                                    vm.isSeedLocked = false
                                    vm.lockedSeedString = ""
                                } else {
                                    let newSeed = Int.random(in: 100_000...999_999_999)
                                    vm.lockedSeedString = String(newSeed)
                                    vm.isSeedLocked = true
                                }
                            }) {
                                Image(systemName: vm.isSeedLocked ? "lock.fill" : "lock.open.fill")
                                    .font(.system(size: 10))
                                    .foregroundColor(vm.isSeedLocked ? Theme.yellow : Theme.comment)
                            }
                            .buttonStyle(.plain)
                            .help(vm.isSeedLocked ? "Seed is locked. Click to unlock (random per track)." : "Click to lock seed for reproducible generations.")
                        }
                        .padding(.horizontal, 6)
                        .padding(.vertical, 4)
                        .frame(width: 105)
                        .background(Theme.bgDark)
                        .cornerRadius(5)
                        .overlay(
                            RoundedRectangle(cornerRadius: 5)
                                .stroke(vm.isSeedLocked ? Theme.yellow : Theme.border, lineWidth: 1)
                        )

                        Spacer()

                        // Format Dropdown
                        Picker("", selection: $vm.outputFormat) {
                            ForEach(AudioFormat.allCases) { fmt in
                                Text(fmt.rawValue.uppercased()).tag(fmt)
                            }
                        }
                        .pickerStyle(.menu)
                        .frame(width: 75)

                        Spacer()

                        // Batch Count — explicit label avoids the macOS menu picker's "--" state.
                        Menu {
                            ForEach(1...8, id: \.self) { count in
                                Button("\(count)x") { vm.batchCount = count }
                            }
                        } label: {
                            HStack(spacing: 4) {
                                Text("\(vm.batchCount)x")
                                    .font(Theme.smallMedium)
                                    .foregroundColor(Theme.fg)
                                Image(systemName: "chevron.up.chevron.down")
                                    .font(.system(size: 8))
                                    .foregroundColor(Theme.comment)
                            }
                            .frame(width: 55, height: 22)
                            .background(Theme.bgDark)
                            .cornerRadius(5)
                            .overlay(RoundedRectangle(cornerRadius: 5).stroke(Theme.border, lineWidth: 1))
                            .contentShape(Rectangle())
                        }
                        .menuStyle(.borderlessButton)
                        .frame(width: 55)
                    }

                    // Sub-caption describing seed mode behavior
                    HStack {
                        if vm.isSeedLocked {
                            Text("Locked: track 1 uses \(vm.lockedSeedString.isEmpty ? "specified" : vm.lockedSeedString); batch derives deterministically.")
                                .font(.system(size: 9))
                                .foregroundColor(Theme.yellow)
                                .lineLimit(1)
                        } else {
                            Text("Random: fresh cryptographically independent seed per track.")
                                .font(.system(size: 9))
                                .foregroundColor(Theme.comment)
                                .lineLimit(1)
                        }
                    }
                    .padding(.top, 1)
                }
                .frame(maxWidth: .infinity)
            }
            if vm.engineSpec?.engine.lora_stages != nil {
                VStack(alignment: .leading, spacing: 5) {
                    HStack {
                        Text("LoRA").font(Theme.smallBold)
                        Menu(vm.selectedMusicLoRA?.name ?? "None") {
                            Button("None") { vm.selectMusicLoRA(nil) }
                            ForEach(vm.compatibleMusicLoRAs) { entry in
                                Button(entry.name) { vm.selectMusicLoRA(entry.id) }
                            }
                        }
                        if vm.compatibleMusicLoRAs.isEmpty {
                            Text("No LoRAs installed for this model").font(Theme.small).foregroundColor(Theme.comment)
                        }
                        Spacer()
                        Button("Manage Adapters…") { vm.settingsTab = .models; vm.showSettingsSheet = true }
                            .buttonStyle(.link)
                    }
                    if let selected = vm.selectedMusicLoRA {
                        if !vm.availableAdapters.contains(where: { $0.id == selected.id }) {
                            Text("\(selected.name) — unavailable").font(Theme.small).foregroundColor(Theme.red)
                        }
                        ForEach(selected.strengths.keys.sorted(), id: \.self) { stage in
                            HStack {
                                Text(stage == "ar" ? "Planning & tokens" : "Audio rendering").font(Theme.small)
                                Slider(value: Binding(get: { vm.selectedMusicLoRA?.strengths[stage] ?? 1 },
                                                      set: { vm.setMusicLoRAStrength(stage, $0) }), in: 0...2, step: 0.05)
                                Text(String(format: "%.2f", selected.strengths[stage] ?? 1)).font(Theme.mono)
                            }
                        }
                        if let hint = vm.compatibleMusicLoRAs.first(where: { $0.id == selected.id })?.prompt_hint {
                            Text(hint).font(Theme.small).foregroundColor(Theme.comment)
                        }
                    }
                    if !vm.compatibleParticles.isEmpty || vm.selectedParticle != nil {
                        particleRow
                    }
                }
            }
        }
        .padding(12)
        .background(Theme.bgFloat)
        .cornerRadius(8)
        .overlay(RoundedRectangle(cornerRadius: 8).stroke(Theme.border, lineWidth: 1))
    }
}

extension ParameterView {
    private var particleRow: some View {
        let selected = vm.selectedParticle
        let entry = vm.compatibleParticles.first { $0.id == selected?.id }
        let strength = selected?.strengths["ar"] ?? 0
        return VStack(alignment: .leading, spacing: 4) {
            HStack {
                Text("Particle Effect").font(Theme.smallBold)
                Menu(entry?.particleName ?? (selected == nil ? "None" : "Unavailable")) {
                    Button("None") { vm.selectParticle(nil) }
                    ForEach(vm.compatibleParticles) { effect in
                        Button(effect.particleName) { vm.selectParticle(effect) }
                            .disabled(effect.id == vm.selectedMusicLoRA?.id)
                    }
                }
                .accessibilityLabel("Particle Effect")
                Slider(value: Binding(get: { vm.selectedParticle?.strengths["ar"] ?? 0 },
                                      set: { vm.setParticleStrength($0) }), in: 0...1, step: 0.1)
                    .disabled(entry == nil)
                    .accessibilityLabel("Particle strength")
                Text(String(format: "%.1f", strength)).font(Theme.mono)
            }
            if let hint = entry?.prompt_hint {
                Text(hint).font(Theme.small).foregroundColor(Theme.comment)
            } else if let selected {
                Text("\(selected.name) — reinstall it or choose None.")
                    .font(Theme.small).foregroundColor(Theme.red)
            }
        }
    }
}

extension ParameterView {
    /// Steps in increments of 2, with the engine's presets marked on the track as Draft,
    /// Default and Quality at their step counts. Clicking a label applies that preset.
    @ViewBuilder
    private func stepsSlider(_ spec: EngineSpec) -> some View {
        if let control = spec.control("steps"), let rawLo = control.min, let rawHi = control.max {
            let lo = rawLo + rawLo.truncatingRemainder(dividingBy: 2)
            let hi = rawHi - rawHi.truncatingRemainder(dividingBy: 2)
            let marks: [(name: String, steps: Double)] = spec.presetNames.compactMap { name in
                guard let steps = spec.settings(forPreset: name)["steps"]?.number else { return nil }
                return (name, steps)
            }
            VStack(alignment: .leading, spacing: 2) {
                Slider(value: Binding(
                    get: { Double(vm.steps) },
                    set: { vm.steps = Int(($0 / 2).rounded()) * 2 }
                ), in: lo...hi, step: 2)
                .tint(Theme.purple)
                if marks.count > 1, hi > lo {
                    GeometryReader { geo in
                        ForEach(marks, id: \.name) { mark in
                            Button(mark.name.capitalized) { vm.applyPreset(mark.name) }
                                .buttonStyle(.plain)
                                .font(Theme.small)
                                .foregroundColor(Double(vm.steps) == mark.steps ? Theme.purple : Theme.comment)
                                .position(x: min(max(geo.size.width * (mark.steps - lo) / (hi - lo), 24),
                                                 geo.size.width - 24), y: 7)
                        }
                    }
                    .frame(height: 14)
                }
            }
        }
    }

    private func extraValue(_ control: EngineSpec.Control) -> Binding<EngineValue> {
        Binding(
            get: { vm.extraOptions[control.name] ?? control.default ?? .number(control.min ?? 0) },
            set: { vm.extraOptions[control.name] = $0 })
    }

    /// A manifest `choice` control as a menu, a `number` control as a slider.
    @ViewBuilder
    private func extraControlRow(_ control: EngineSpec.Control) -> some View {
        let value = extraValue(control)
        if control.type == "choice", let values = control.values {
            HStack {
                Text("\(control.label):")
                    .font(Theme.small)
                    .foregroundColor(Theme.fgDark)
                Picker("", selection: Binding(
                    get: { value.wrappedValue.text ?? values.first ?? "" },
                    set: { value.wrappedValue = .text($0) })) {
                    ForEach(values, id: \.self) { Text($0).tag($0) }
                }
                .pickerStyle(.menu)
                .frame(maxWidth: .infinity)
            }
            .padding(.top, 2)
        } else if let lo = control.min, let hi = control.max, lo < hi {
            let number = Binding(
                get: { value.wrappedValue.number ?? lo },
                set: { value.wrappedValue = .number($0) })
            HStack {
                Text(control.label)
                    .font(Theme.small)
                    .foregroundColor(Theme.fgDark)
                Spacer()
                Text(String(format: "%g", number.wrappedValue))
                    .font(Theme.monoBody)
                    .foregroundColor(Theme.cyan)
            }
            Slider(value: number, in: lo...hi, step: control.step ?? (hi - lo) / 100)
                .tint(Theme.cyan)
        }
    }
}
