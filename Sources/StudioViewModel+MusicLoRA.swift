import Foundation
import AppKit

extension StudioViewModel {
    var compatibleParticles: [MusicLoRAEntry] {
        guard let family = ModelFamily.of(modelId: selectedModel),
              family.spec?.engine.lora_stages?.contains("ar") == true else { return [] }
        return musicLoRAs.filter {
            $0.family == family.rawValue && $0.pack == "particle" && $0.catalog_id != nil &&
                $0.installed && $0.error == nil && $0.stages == ["ar"]
        }
    }

    var unavailableParticle: MusicLoRAUse? {
        selectedParticle.flatMap { use in compatibleParticles.contains { $0.id == use.id } ? nil : use }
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
        guard let use = selectedParticle else { return [:] }
        if unavailableParticle != nil {
            statusText = "\(use.name) is unavailable. Reinstall it or clear the selection in Settings → Models & Weights."
            return nil
        }
        guard use.strengths.count == 1, let strength = use.strengths["ar"], (0...1).contains(strength),
              let data = try? JSONEncoder().encode(use),
              let value = try? JSONSerialization.jsonObject(with: data) else {
            statusText = "Invalid Particle Effect strength. Adjust it or choose None."
            return nil
        }
        return ["particle": value]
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
