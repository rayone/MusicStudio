import SwiftUI
import AppKit

/// Settings › Plugins: install, enable and remove optional features (docs/PLUGINS.md).
struct PluginsSettingsSection: View {
    @ObservedObject var vm: StudioViewModel
    @ObservedObject var host: PluginHost
    @State private var licenseFor: PluginHost.Manifest?
    @State private var removeFor: PluginHost.Manifest?

    var body: some View {
        VStack(alignment: .leading, spacing: 14) {
            Text("Plugins run in their own process with their own Python environment, in ~/.MusicStudio/plugins. MusicStudio works without them. A plugin is loaded only while it has work, and never while a song is generating.")
                .font(Theme.small)
                .foregroundColor(Theme.comment)
                .fixedSize(horizontal: false, vertical: true)
            if host.bundled.isEmpty {
                Text("No plugins are bundled with this build.")
                    .font(Theme.small)
                    .foregroundColor(Theme.comment)
            }
            ForEach(host.bundled) { manifest in
                card(manifest)
            }
        }
        .onAppear { host.refresh() }
        .alert(item: $licenseFor) { manifest in
            Alert(
                title: Text("\(manifest.name) licence"),
                message: Text("\(manifest.license.name)\n\n\(manifest.license.summary ?? "Not for commercial use.")\n\nInstall only if your use complies with this licence."),
                primaryButton: .default(Text("Accept and Install")) { install(manifest) },
                secondaryButton: .cancel())
        }
        .confirmationDialog("Remove \(removeFor?.name ?? "plugin")?", isPresented: Binding(
            get: { removeFor != nil }, set: { if !$0 { removeFor = nil } })) {
            Button("Remove", role: .destructive) {
                if let id = removeFor?.id { host.uninstall(id) }
                removeFor = nil
            }
        } message: {
            Text("Deletes its environment and downloaded weights. Results already saved to your tracks are kept.")
        }
    }

    private func card(_ manifest: PluginHost.Manifest) -> some View {
        let installed = host.installed[manifest.id]
        let activity = host.activity[manifest.id]
        return VStack(alignment: .leading, spacing: 8) {
            HStack(alignment: .firstTextBaseline) {
                Text(manifest.name).font(Theme.bodyBold).foregroundColor(Theme.fg)
                Text(installed.map { "v\($0.version) installed" } ?? "v\(manifest.version)")
                    .font(Theme.small).foregroundColor(Theme.comment)
                Spacer()
                if installed != nil {
                    Toggle("Enabled", isOn: Binding(
                        get: { host.enabled.contains(manifest.id) },
                        set: { host.setEnabled(manifest.id, $0) }))
                        .toggleStyle(.switch)
                        .controlSize(.small)
                }
            }
            if let text = manifest.description {
                Text(text).font(Theme.small).foregroundColor(Theme.fgDark)
                    .fixedSize(horizontal: false, vertical: true)
            }
            Text(facts(manifest)).font(Theme.small).foregroundColor(Theme.comment)
            if !manifest.license.commercial_use {
                Label(manifest.license.summary ?? "Not for commercial use", systemImage: "exclamationmark.triangle.fill")
                    .font(Theme.small).foregroundColor(Theme.yellow)
            }
            switch activity {
            case .installing(let stage, let fraction)?:
                HStack(spacing: 8) {
                    if let fraction { ProgressView(value: fraction).frame(width: 160) }
                    else { ProgressView().controlSize(.small) }
                    Text(stage + (fraction.map { " \(Int($0 * 100))%" } ?? ""))
                        .font(Theme.small).foregroundColor(Theme.fgDark)
                }
            case .failed(let message)?:
                Text(message).font(Theme.small).foregroundColor(Theme.red)
                    .fixedSize(horizontal: false, vertical: true)
                buttons(manifest, installed: installed)
            case nil:
                buttons(manifest, installed: installed)
            }
        }
        .padding(14)
        .background(Theme.bgFloat)
        .cornerRadius(8)
        .overlay(RoundedRectangle(cornerRadius: 8).stroke(Theme.border, lineWidth: 1))
    }

    @ViewBuilder
    private func buttons(_ manifest: PluginHost.Manifest, installed: PluginHost.Manifest?) -> some View {
        HStack(spacing: 8) {
            if installed == nil || installed?.version != manifest.version {
                Button(installed == nil ? "Install" : "Update to v\(manifest.version)") {
                    if manifest.license.commercial_use { install(manifest) } else { licenseFor = manifest }
                }
                .buttonStyle(.borderedProminent).tint(Theme.blue).controlSize(.small)
            }
            if installed != nil {
                Button("Remove") { removeFor = manifest }
                    .buttonStyle(.bordered).controlSize(.small)
            }
            Button("Licence") { openLicense(manifest) }
                .buttonStyle(.bordered).controlSize(.small)
        }
    }

    private func facts(_ manifest: PluginHost.Manifest) -> String {
        let bytes = ByteCountFormatter.string(fromByteCount: manifest.downloadBytes, countStyle: .file)
        var parts = ["Download \(bytes)"]
        if let peak = manifest.memory_estimate_bytes {
            parts.append("needs up to \(ByteCountFormatter.string(fromByteCount: peak, countStyle: .memory)) of memory while running")
        }
        return parts.joined(separator: " · ")
    }

    private func install(_ manifest: PluginHost.Manifest) {
        // Weights from the evaluator MusicStudio used before plugins are verified and reused.
        let earlier = ModelCatalog.modelsDirectory.appendingPathComponent("evaluators/songbench-reference-cpu", isDirectory: true)
        let reuse = manifest.id == StudioViewModel.songBenchId && FileManager.default.fileExists(atPath: earlier.path)
        host.install(manifest, importFrom: reuse ? earlier : nil)
    }

    private func openLicense(_ manifest: PluginHost.Manifest) {
        let folder = host.installed[manifest.id].map { host.versionFolder($0) }
            ?? host.bundleRoot.appendingPathComponent(manifest.id, isDirectory: true)
        NSWorkspace.shared.open(folder.appendingPathComponent(manifest.license.file))
    }
}
