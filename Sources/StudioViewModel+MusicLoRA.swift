import Foundation
import AppKit

extension StudioViewModel {
    var compatibleMusicLoRAs: [MusicLoRAEntry] {
        musicLoRAs.filter { $0.family == selectedModelFamily.rawValue && $0.installed && $0.error == nil }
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

    func validateMusicLoRASelection() -> Bool {
        guard let use = selectedMusicLoRA else { return true }
        guard let row = compatibleMusicLoRAs.first(where: { $0.id == use.id }),
              Set(use.strengths.keys) == Set(row.stages ?? []),
              use.strengths.values.allSatisfy({ $0.isFinite && (0...2).contains($0) }),
              use.strengths.values.contains(where: { $0 > 0 }), musicLoRASnapshot() != nil else {
            statusText = "Selected LoRA is unavailable or has invalid strengths. Reinstall it or choose None."
            musicLoRAError = statusText
            return false
        }
        return true
    }

    func musicLoRASnapshot() -> [String: Any]? {
        guard let use = selectedMusicLoRA, let data = try? JSONEncoder().encode(use) else { return nil }
        return (try? JSONSerialization.jsonObject(with: data)) as? [String: Any]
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
                } else {
                    if let removedID, self.selectedMusicLoRA?.id == removedID { self.selectedMusicLoRA = nil }
                    self.refreshMusicLoRAs()
                }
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
