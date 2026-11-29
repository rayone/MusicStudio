import Darwin
import Foundation

/// Memory: what each plugin used on this Mac (`measurements.json`), and making room before a
/// job starts by ending idle plugin processes (docs/PLUGINS.md, "Memory").
extension PluginHost {
    struct Measurements: Codable {
        var job_peak_bytes: UInt64
        var idle_resident_bytes: UInt64
        var measured_at: String
        var machine: String
    }

    /// Bytes a job of this plugin needs: the measured peak, else the manifest estimate.
    func memoryNeed(_ id: String) -> UInt64 {
        if let measured = measurements(id)?.job_peak_bytes, measured > 0 { return measured }
        return UInt64(max(installed[id]?.memory_estimate_bytes ?? 0, 0))
    }

    func measurements(_ id: String) -> Measurements? {
        guard let manifest = installed[id],
              let data = try? Data(contentsOf: measurementsURL(manifest)) else { return nil }
        return try? JSONDecoder().decode(Measurements.self, from: data)
    }

    /// Before a job starts: if its need exceeds free memory, end other plugins' idle processes.
    /// The job still starts if that is not enough; macOS compresses and swaps rather than fails,
    /// and the plugin reports -32003 if it truly runs out.
    func makeRoom(for id: String) {
        let need = memoryNeed(id)
        guard need > 0 else { return }
        for other in sessions.keys.sorted() where other != id {
            if memoryAvailable() >= need { return }
            idleTokens[other] = nil
            sessions.removeValue(forKey: other)?.shutdown()
            onLog?(false, "Stopped idle \(other) to free memory for \(id)")
        }
    }

    /// After a job: the process's lifetime peak and current footprint, kept as the largest seen.
    func recordMemory(_ id: String) {
        guard let manifest = installed[id], let pid = sessions[id]?.processIdentifier, pid > 0,
              let usage = Self.footprint(pid) else { return }
        let previous = measurements(id)
        guard usage.peak > (previous?.job_peak_bytes ?? 0) || previous == nil else { return }
        let record = Measurements(job_peak_bytes: max(usage.peak, previous?.job_peak_bytes ?? 0),
                                  idle_resident_bytes: usage.current,
                                  measured_at: ISO8601DateFormatter().string(from: Date()),
                                  machine: Self.machineModel)
        let encoder = JSONEncoder()
        encoder.outputFormatting = [.prettyPrinted, .sortedKeys]
        if let data = try? encoder.encode(record) {
            try? data.write(to: measurementsURL(manifest), options: .atomic)
        }
    }

    private func measurementsURL(_ manifest: Manifest) -> URL {
        versionFolder(manifest).appendingPathComponent("measurements.json")
    }

    /// Free, inactive and purgeable pages: memory a new process can take without paging.
    nonisolated static func systemAvailableMemory() -> UInt64 {
        var stats = vm_statistics64()
        var count = mach_msg_type_number_t(MemoryLayout<vm_statistics64_data_t>.size / MemoryLayout<integer_t>.size)
        let result = withUnsafeMutablePointer(to: &stats) {
            $0.withMemoryRebound(to: integer_t.self, capacity: Int(count)) {
                host_statistics64(mach_host_self(), HOST_VM_INFO64, $0, &count)
            }
        }
        guard result == KERN_SUCCESS else { return 0 }
        let pages = UInt64(stats.free_count) + UInt64(stats.inactive_count) + UInt64(stats.purgeable_count)
        return pages * UInt64(vm_kernel_page_size)
    }

    /// Physical footprint now and its lifetime peak, as Activity Monitor's "Memory" counts it.
    nonisolated static func footprint(_ pid: Int32) -> (current: UInt64, peak: UInt64)? {
        var info = rusage_info_v4()
        let result = withUnsafeMutablePointer(to: &info) {
            $0.withMemoryRebound(to: rusage_info_t?.self, capacity: 1) {
                proc_pid_rusage(pid, RUSAGE_INFO_V4, $0)
            }
        }
        guard result == 0 else { return nil }
        return (info.ri_phys_footprint, info.ri_lifetime_max_phys_footprint)
    }

    nonisolated static var machineModel: String {
        var size = 0
        sysctlbyname("hw.model", nil, &size, nil, 0)
        var bytes = [CChar](repeating: 0, count: max(size, 1))
        sysctlbyname("hw.model", &bytes, &size, nil, 0)
        return String(cString: bytes)
    }
}
