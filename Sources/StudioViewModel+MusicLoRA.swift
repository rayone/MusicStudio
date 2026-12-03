import Foundation
import AppKit

extension StudioViewModel {
    func adapterSnapshot() -> [String: Any]? {
        [:]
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
