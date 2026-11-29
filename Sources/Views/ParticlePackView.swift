import SwiftUI
import AppKit

struct ParticlePackView: View {
    @ObservedObject var vm: StudioViewModel
    let family: ModelFamily

    var body: some View {
        let entries = vm.musicLoRAs.filter { $0.family == family.rawValue && $0.pack == "particle" }
        let missing = entries.filter { !$0.installed || $0.error != nil }
        if let sample = entries.first {
            HStack {
                VStack(alignment: .leading, spacing: 3) {
                    Text("Particle Effects").font(Theme.smallBold)
                    Text("\(entries.count - missing.count) of \(entries.count) installed • \(sample.license ?? "")")
                        .font(Theme.small).foregroundColor(Theme.comment)
                    if let repo = sample.source?.repo, let url = URL(string: "https://huggingface.co/\(repo)") {
                        Link(family.rawValue == "yue2" ? "Distilled LoRAs · Source" : "Source", destination: url)
                            .font(Theme.small)
                    }
                }
                Spacer()
                if !missing.isEmpty {
                    let bytes = missing.compactMap(\.bytes).reduce(0, +)
                    let size = ByteCountFormatter.string(fromByteCount: Int64(bytes), countStyle: .file)
                    Button("Download Particle Effects (\(size))") {
                        vm.changeMusicLoRA(["install-particle-pack", "--family", family.rawValue])
                    }
                    .disabled(vm.musicLoRABusy)
                }
            }
            let installed = entries.filter(\.installed)
            if !installed.isEmpty {
                DisclosureGroup("Manage downloaded effects") {
                    ForEach(installed) { effect in
                        HStack {
                            Text(effect.particleName)
                            if let error = effect.error { Text(error).foregroundColor(Theme.red) }
                            Spacer()
                            Button("Remove…") { remove(effect) }.disabled(vm.musicLoRABusy)
                        }
                        .font(Theme.small)
                    }
                }
            }
            Divider()
        }
    }

    private func remove(_ effect: MusicLoRAEntry) {
        let alert = NSAlert()
        alert.messageText = "Remove \(effect.particleName)?"
        alert.informativeText = "Queued takes using it will fail unless you reinstall it before they run."
        alert.addButton(withTitle: "Remove")
        alert.addButton(withTitle: "Cancel")
        if alert.runModal() == .alertFirstButtonReturn {
            vm.changeMusicLoRA(["remove", effect.id], removedID: effect.id)
        }
    }
}
