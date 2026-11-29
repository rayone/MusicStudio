import Foundation
import Network

/// Loopback processed-PCM sender. Admission is bounded before async sends are queued;
/// completions from a retired connection cannot modify the new connection's backlog.
public final class PCMFeed: @unchecked Sendable {
    private let queue = DispatchQueue(label: "ai.opencode.musicstudio.pcmfeed")
    private let lock = NSLock()
    private var connection: NWConnection?
    private var generation: UInt64 = 0
    private var connected = false
    private var backlog = 0
    private let maxBacklog = 192_000

    public init() {}

    public func connect(port: Int) {
        guard let value = UInt16(exactly: port), let port = NWEndpoint.Port(rawValue: value) else { return }
        stop()
        lock.lock()
        let gen = generation
        let conn = NWConnection(host: "127.0.0.1", port: port, using: .tcp)
        connection = conn
        lock.unlock()
        conn.stateUpdateHandler = { [weak self] state in
            guard let self else { return }
            self.lock.lock(); defer { self.lock.unlock() }
            guard self.generation == gen else { return }
            if case .ready = state { self.connected = true }
            if case .failed = state { self.connected = false }
            if case .cancelled = state { self.connected = false }
        }
        conn.start(queue: queue)
    }

    public func write(_ data: Data) {
        lock.lock()
        guard connected, let conn = connection, backlog + data.count <= maxBacklog else {
            lock.unlock()
            return
        }
        let gen = generation
        backlog += data.count
        lock.unlock()
        conn.send(content: data, completion: .contentProcessed { [weak self] _ in
            guard let self else { return }
            self.lock.lock(); defer { self.lock.unlock() }
            if self.generation == gen { self.backlog -= data.count }
        })
    }

    public func stop() {
        lock.lock()
        generation &+= 1
        let old = connection
        connection = nil; connected = false; backlog = 0
        lock.unlock()
        old?.cancel()
    }
}
