import Foundation
import AVFoundation

/// Converts tap-mixer float PCM to interleaved int16 and hands it to a sink. Owns all
/// state the tap callback touches (converter, preallocated output buffer), so the
/// callback never reads main-actor state and never allocates a PCM buffer.
/// The tap callback is the only caller of `forward`, so access is single-threaded.
final class TapForwarder: @unchecked Sendable {
    private let converter: AVAudioConverter
    private let outBuffer: AVAudioPCMBuffer
    private let handler: (Data) -> Void

    init?(inFormat: AVAudioFormat, maxFrames: AVAudioFrameCount, handler: @escaping (Data) -> Void) {
        guard inFormat.sampleRate > 0,
              let outFormat = AVAudioFormat(commonFormat: .pcmFormatInt16,
                                            sampleRate: inFormat.sampleRate,
                                            channels: 2, interleaved: true),
              let conv = AVAudioConverter(from: inFormat, to: outFormat),
              let buf = AVAudioPCMBuffer(pcmFormat: outFormat, frameCapacity: maxFrames)
        else { return nil }
        converter = conv
        outBuffer = buf
        self.handler = handler
    }

    func forward(_ input: AVAudioPCMBuffer) {
        guard input.frameLength <= outBuffer.frameCapacity else { return }
        outBuffer.frameLength = 0
        var error: NSError?
        var fed = false
        let status = converter.convert(to: outBuffer, error: &error) { _, outStatus in
            if fed { outStatus.pointee = .noDataNow; return nil }
            fed = true
            outStatus.pointee = .haveData
            return input
        }
        guard status != .error, outBuffer.frameLength > 0,
              let ch = outBuffer.int16ChannelData else { return }
        // Data(bytes:) is the one copy per buffer; the sink owns it from here.
        handler(Data(bytes: ch[0], count: Int(outBuffer.frameLength) * 2 * MemoryLayout<Int16>.size))
    }
}
