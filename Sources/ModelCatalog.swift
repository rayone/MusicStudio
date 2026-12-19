import Foundation
import SwiftUI

/// A model family: one music engine plugin (docs/ENGINE_PLUGINS.md). The families are the
/// engines bundled with this build, so a new engine adds a family without code changes.
public struct ModelFamily: RawRepresentable, Codable, Hashable, Identifiable, Sendable {
    public let rawValue: String
    public init(rawValue: String) { self.rawValue = rawValue }
    public var id: String { rawValue }

    /// Bundled families in manifest `order`.
    static var allCases: [ModelFamily] { EngineCatalog.families }

    /// The family the app starts on: the engine with the lowest manifest `order`.
    static var primary: ModelFamily { EngineCatalog.families.first ?? ModelFamily(rawValue: "") }

    /// The family of a model id (`<family>:<variant>`), if a bundled engine serves it.
    static func of(modelId: String) -> ModelFamily? {
        if let model = ModelCatalog.model(withId: modelId) { return model.family }
        let prefix = String(modelId.split(separator: ":", maxSplits: 1).first ?? "")
        return EngineCatalog.byFamily[prefix] != nil ? ModelFamily(rawValue: prefix) : nil
    }

    var spec: EngineSpec? { EngineCatalog.spec(for: self) }
    public var displayName: String { spec?.engine.display_name ?? rawValue }
    public var shortDescription: String { spec?.engine.description ?? "" }
    public var iconName: String { spec?.engine.icon ?? "waveform" }

    var accentColor: Color {
        switch spec?.engine.accent {
        case "cyan": Theme.cyan
        case "purple": Theme.purple
        case "green": Theme.green
        case "yellow": Theme.yellow
        case "orange": Theme.orange
        default: Theme.blue
        }
    }
}

/// One downloadable model: a variant from an engine manifest's `engine.variants`.
public struct ModelDefinition: Identifiable, Hashable {
    public let id: String
    public let name: String
    public let family: ModelFamily
    public let repo_id: String
    public let subfolder: String?
    public let weights_path: String
    public let quantization: String
    public let size_gb: Double
    public let recommended_min_ram_gb: Int
    public let recommended: Bool
    /// The variant-specific weights file, if the repository holds multiple precisions.
    public let required_file: String?
    /// Repository paths this variant needs (`dir/` for a folder); nil means the whole repository.
    public let include: [String]?

    public var isAvailableLocally: Bool {
        if let include {
            let fm = FileManager.default
            for path in include where path.hasSuffix("/") {
                let folder = localPathURL.appendingPathComponent(String(path.dropLast()))
                guard fm.fileExists(atPath: folder.appendingPathComponent("config.json").path) else { return false }
            }
        }
        let fm = FileManager.default
        let folder = localPathURL
        if let required_file {
            return fm.fileExists(atPath: folder.appendingPathComponent(required_file).path)
        }
        guard fm.fileExists(atPath: folder.appendingPathComponent("config.json").path) else { return false }
        let index = folder.appendingPathComponent("model.safetensors.index.json")
        if fm.fileExists(atPath: index.path) {
            struct Index: Decodable { let weight_map: [String: String] }
            guard let data = try? Data(contentsOf: index),
                  let weights = try? JSONDecoder().decode(Index.self, from: data),
                  !weights.weight_map.isEmpty else { return false }
            return Set(weights.weight_map.values).allSatisfy {
                fm.fileExists(atPath: folder.appendingPathComponent($0).path)
            }
        }
        return fm.fileExists(atPath: folder.appendingPathComponent("model.safetensors").path)
    }

    public var localPathURL: URL {
        ModelCatalog.modelsDirectory.appendingPathComponent(weights_path)
    }
}

public enum ModelCatalog {
    public static var modelsDirectory: URL {
        if let custom = UserDefaults.standard.string(forKey: "modelsDirectory"), !custom.isEmpty {
            return URL(fileURLWithPath: custom)
        }
        let home = FileManager.default.homeDirectoryForCurrentUser
        return home.appendingPathComponent(".MusicStudio/models", isDirectory: true)
    }

    /// Every bundled engine's variants, in engine `order` and then manifest order.
    public static let bundledModels: [ModelDefinition] = ModelFamily.allCases.flatMap { family in
        (family.spec?.engine.variants ?? []).map { v in
            ModelDefinition(id: v.id, name: v.name, family: family, repo_id: v.repo_id,
                            subfolder: v.subfolder, weights_path: v.weights_path,
                            quantization: v.quantization, size_gb: v.size_gb,
                            recommended_min_ram_gb: v.recommended_min_ram_gb,
                            recommended: v.recommended, required_file: v.required_file,
                            include: v.include)
        }
    }

    public static func models(for family: ModelFamily) -> [ModelDefinition] {
        bundledModels.filter { $0.family == family }
    }

    public static func model(withId id: String) -> ModelDefinition? {
        bundledModels.first { $0.id == id }
    }

    /// The variant with the largest memory requirement that fits this Mac; on a Mac below
    /// every requirement, the smallest one.
    public static func recommendedModel(for family: ModelFamily, profile: SystemProfile = .current) -> ModelDefinition? {
        let candidates = models(for: family)
        let fitting = candidates.filter { Double($0.recommended_min_ram_gb) <= profile.physicalMemoryGB }
        return fitting.max { $0.recommended_min_ram_gb < $1.recommended_min_ram_gb }
            ?? candidates.min { $0.recommended_min_ram_gb < $1.recommended_min_ram_gb }
    }
}
