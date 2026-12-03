import Foundation

struct CoverError: Error { let message: String }

/// CoverArtGen through the plugin host, after each queued song. The app passes the song
/// file; the plugin draws a cover from the file's tags, writes it into the file and reports
/// what it did. The app only logs the result.
extension StudioViewModel {
    static let coverArtId = "coverartgen"

    var isCoverArtInstalled: Bool { plugins.isActive(Self.coverArtId) }

    /// After SongBench: the plugin draws a cover into the new song, then the worker goes on.
    func coverAfterSong(_ generationId: Int, audioPath: String, then: @escaping () -> Void) {
        guard isCoverArtInstalled else { then(); return }
        var params: [String: Any] = ["audio_path": audioPath, "seed": generationId & 0x7FFF_FFFF,
                                     "size": 1024]
        if SongwriterAPI.isEnabled {
            params["songwriter_url"] = SongwriterAPI.configuredBaseURL
            params["songwriter_token"] = SongwriterAPI.configuredToken
        }
        postProcessToken = plugins.run(Self.coverArtId, "cover.generate",
                                       params: params) { [weak self] result in
            guard let self else { return }
            self.postProcessToken = nil
            self.logCover(generationId, result)
            then()
        }
    }

    private func logCover(_ generationId: Int, _ result: Result<[String: Any], PluginSession.RPCError>) {
        let detail = "generation=\(generationId)"
        switch result {
        case .success(let value) where value["schema"] as? String != "cover.generate/2":
            appendLog(component: .plugin, level: .warn,
                      message: "CoverArtGen returned an unknown result version", detail: detail)
        case .success(let value) where value["cover_written"] as? Bool == true:
            appendLog(component: .plugin, level: .info,
                      message: "Saved front cover (\(value["style_family"] as? String ?? "style"))", detail: detail)
            loadHistory()
        case .success(let value):
            let words = (value["lettering"] as? [[String]] ?? []).map { $0.joined(separator: " ") }
            let shown = (value["instruments"] as? [[String]] ?? []).map { $0.joined(separator: " ") }.filter { !$0.isEmpty }
            var extra = detail
            if !words.isEmpty { extra += " lettering: \(words.joined(separator: "; "))" }
            if !shown.isEmpty { extra += " instruments: \(shown.joined(separator: "; "))" }
            appendLog(component: .plugin, level: .warn,
                      message: value["cover_error"] as? String ?? "Cover not saved",
                      detail: extra)
        case .failure(let error):
            appendLog(component: .plugin, level: .warn, message: "Cover not saved: \(error.message)", detail: detail)
        }
    }
}
