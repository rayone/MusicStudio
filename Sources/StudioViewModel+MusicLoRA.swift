import Foundation
import AppKit

extension StudioViewModel {
    var availableAdapters: [MusicLoRAEntry] {
        musicLoRAs.filter { $0.family == selectedModelFamily.rawValue && $0.installed && $0.error == nil }
    }

    var compatibleMusicLoRAs: [MusicLoRAEntry] { availableAdapters.filter { $0.pack == nil } }
    var compatibleParticles: [MusicLoRAEntry] {
        let pack = musicLoRAs.filter { $0.family == selectedModelFamily.rawValue && $0.pack == "particle" }
        return pack.allSatisfy { $0.installed && $0.error == nil } ? pack : []
    }

    func selectMusicLoRA(_ id: String?) {
        guard let id, let row = compatibleMusicLoRAs.first(where: { $0.id == id }) else {
            selectedMusicLoRA = nil
            return
        }
        selectedMusicLoRA = MusicLoRAUse(id: row.id, name: row.name, sha256: row.sha256,
                                        strengths: Dictionary(uniqueKeysWithValues: (row.stages ?? []).map { ($0, 1.0) }),
                                        source: row.source)
    }

    func setMusicLoRAStrength(_ stage: String, _ value: Double) {
        guard var use = selectedMusicLoRA else { return }
        use.strengths[stage] = value
        selectedMusicLoRA = use
    }

    func selectParticle(_ entry: MusicLoRAEntry?) {
        selectedParticle = entry.map {
            MusicLoRAUse(id: $0.id, name: $0.name, sha256: $0.sha256, strengths: ["ar": 1], source: $0.source)
        }
    }

    func setParticleStrength(_ value: Double) {
        selectedParticle?.strengths["ar"] = (value * 10).rounded() / 10
    }

    func adapterSnapshot() -> [String: Any]? {
        var snapshot: [String: Any] = [:]
        for (key, selection) in [("lora", selectedMusicLoRA), ("particle", selectedParticle)] {
            guard let use = selection else { continue }
            let particle = key == "particle"
            guard let row = (particle ? compatibleParticles : availableAdapters).first(where: { $0.id == use.id }),
                  Set(use.strengths.keys) == Set(row.stages ?? []),
                  use.strengths.values.allSatisfy({ $0.isFinite && (0...(particle ? 1.0 : 2.0)).contains($0) }),
                  (particle || use.strengths.values.contains(where: { $0 > 0 })),
                  let data = try? JSONEncoder().encode(use),
                  let value = try? JSONSerialization.jsonObject(with: data) else {
                statusText = "\(particle ? "Particle Effect" : "LoRA") is unavailable or has invalid strength. Reinstall it or choose None."
                return nil
            }
            snapshot[key] = value
        }
        if let lora = selectedMusicLoRA, lora.id == selectedParticle?.id {
            statusText = "The same adapter cannot be selected as both LoRA and Particle Effect."
            return nil
        }
        return snapshot
    }

    func refreshMusicLoRAs() {
        let python = pythonBin, script = studioScript, env = engineEnvironment
        musicLoRAQueue.async { [weak self] in
            let result = EngineProcess.run(python: python, arguments: [script, "loras", "list"], environment: env)
            let entries = try? JSONDecoder().decode([MusicLoRAEntry].self, from: Data(result.output.utf8))
            DispatchQueue.main.async {
                guard let self else { return }
                if result.status == 0, let entries { self.musicLoRAs = entries }
                else { self.musicLoRAError = result.output.trimmingCharacters(in: .whitespacesAndNewlines) }
            }
        }
    }

    func changeMusicLoRA(_ arguments: [String], removedID: String? = nil) {
        guard !musicLoRABusy else { return }
        musicLoRABusy = true
        musicLoRAError = nil
        let python = pythonBin, script = studioScript, env = engineEnvironment
        musicLoRAQueue.async { [weak self] in
            let result = EngineProcess.run(python: python, arguments: [script, "loras"] + arguments, environment: env)
            DispatchQueue.main.async {
                guard let self else { return }
                self.musicLoRABusy = false
                if result.status != 0 {
                    self.musicLoRAError = result.output.trimmingCharacters(in: .whitespacesAndNewlines)
                } else if let removedID {
                    if self.selectedMusicLoRA?.id == removedID { self.selectedMusicLoRA = nil }
                    if self.selectedParticle?.id == removedID { self.selectedParticle = nil }
                }
                self.refreshMusicLoRAs()
            }
        }
    }

    func importMusicLoRA(family: ModelFamily) {
        let panel = NSOpenPanel()
        panel.allowedContentTypes = [.data]
        panel.allowsMultipleSelection = false
        if panel.runModal() == .OK, let url = panel.url {
            changeMusicLoRA(["install", "--family", family.rawValue, "--file", url.path])
        }
    }
}
