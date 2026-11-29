import Foundation
import Metal

public struct SystemProfile: Equatable {
    public let physicalMemoryBytes: UInt64
    public let physicalMemoryGB: Double
    public let usableGPUBudgetGB: Double
    public let chipName: String
    public let performanceCores: Int
    public let metalWorkingSetLimitBytes: UInt64
    public let hasUnifiedMemory: Bool
    public let wiredLimitMB: UInt64?

    public static let current: SystemProfile = {
        // Physical memory
        var memSize: UInt64 = 0
        var len = MemoryLayout<UInt64>.size
        if sysctlbyname("hw.memsize", &memSize, &len, nil, 0) != 0 {
            memSize = ProcessInfo.processInfo.physicalMemory
        }
        let memGB = Double(memSize) / 1_073_741_824.0

        // Usable memory formula: min(0.85 * RAM, RAM - 4.0 GB)
        let usableGB = max(1.0, min(0.85 * memGB, memGB - 4.0))

        // CPU Brand String
        var brand = "Apple Silicon"
        var brandLen = 0
        if sysctlbyname("machdep.cpu.brand_string", nil, &brandLen, nil, 0) == 0 && brandLen > 0 {
            var brandBuf = [CChar](repeating: 0, count: brandLen)
            if sysctlbyname("machdep.cpu.brand_string", &brandBuf, &brandLen, nil, 0) == 0 {
                brand = String(cString: brandBuf).trimmingCharacters(in: .whitespacesAndNewlines)
            }
        }

        // Logical Perf Cores
        var pCores: Int32 = 0
        var pCoresLen = MemoryLayout<Int32>.size
        if sysctlbyname("hw.perflevel0.logicalcpu", &pCores, &pCoresLen, nil, 0) != 0 {
            pCores = Int32(ProcessInfo.processInfo.processorCount)
        }

        // Wired limit if present
        var wiredMB: UInt64 = 0
        var wiredLen = MemoryLayout<UInt64>.size
        var wiredVal: UInt64? = nil
        if sysctlbyname("iogpu.wired_limit_mb", &wiredMB, &wiredLen, nil, 0) == 0 && wiredMB > 0 {
            wiredVal = wiredMB
        }

        // Metal default device
        let metalDev = MTLCreateSystemDefaultDevice()
        let metalLimit = metalDev?.recommendedMaxWorkingSetSize ?? memSize
        let unified = metalDev?.hasUnifiedMemory ?? true

        return SystemProfile(
            physicalMemoryBytes: memSize,
            physicalMemoryGB: memGB,
            usableGPUBudgetGB: usableGB,
            chipName: brand,
            performanceCores: Int(pCores),
            metalWorkingSetLimitBytes: metalLimit,
            hasUnifiedMemory: unified,
            wiredLimitMB: wiredVal
        )
    }()

    public var memoryDisplay: String {
        let rounded = Int(round(physicalMemoryGB))
        return "\(rounded) GB"
    }

    /// The recommended variant of a family on this Mac, from each variant's
    /// `recommended_min_ram_gb` in the engine manifest.
    public func recommendationBadge(for family: ModelFamily) -> String {
        guard let model = ModelCatalog.recommendedModel(for: family, profile: self) else {
            return "No \(family.displayName) model is available"
        }
        if physicalMemoryGB < Double(model.recommended_min_ram_gb) {
            return "⚠️ \(memoryDisplay) is below the \(model.recommended_min_ram_gb) GB \(model.name) needs"
        }
        return "✨ Recommended for \(memoryDisplay): \(model.name)"
    }

    /// One line naming each bundled engine's recommended model on this Mac.
    public var tierNotes: String {
        let picks = ModelFamily.allCases.compactMap { family in
            ModelCatalog.recommendedModel(for: family, profile: self).map { "\(family.displayName): \($0.quantization)" }
        }
        let summary = "Host has \(memoryDisplay) unified memory."
        return picks.isEmpty ? summary : "\(summary) Recommended: \(picks.joined(separator: ", "))."
    }
}
