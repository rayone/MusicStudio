import SwiftUI
import AppKit

/// Ensures a macOS SwiftUI `.sheet` window is natively resizable by dragging its edges/corners,
/// opens at a comfortable ideal size (clamped to the visible screen), and respects a sensible
/// minimum content size instead of locking to a fixed frame or collapsing to `minSize`.
private struct ResizableSheetAccessor: NSViewRepresentable {
    let minSize: NSSize
    let idealSize: NSSize?

    final class Coordinator {
        var didApplyInitialSize = false
    }

    func makeCoordinator() -> Coordinator { Coordinator() }

    func makeNSView(context: Context) -> NSView {
        let view = NSView()
        DispatchQueue.main.async {
            configure(window: view.window, coordinator: context.coordinator)
        }
        return view
    }

    func updateNSView(_ nsView: NSView, context: Context) {
        DispatchQueue.main.async {
            configure(window: nsView.window, coordinator: context.coordinator)
        }
    }

    private func configure(window: NSWindow?, coordinator: Coordinator) {
        guard let window else { return }
        if !window.styleMask.contains(.resizable) {
            window.styleMask.insert(.resizable)
        }
        if window.contentMinSize.width < minSize.width || window.contentMinSize.height < minSize.height {
            window.contentMinSize = minSize
        }
        if !coordinator.didApplyInitialSize, let ideal = idealSize {
            coordinator.didApplyInitialSize = true
            let visible = (window.screen ?? NSScreen.main)?.visibleFrame
            let maxW = visible.map { max(minSize.width, $0.width - 80) } ?? ideal.width
            let maxH = visible.map { max(minSize.height, $0.height - 90) } ?? ideal.height
            let targetW = min(max(ideal.width, minSize.width), maxW)
            let targetH = min(max(ideal.height, minSize.height), maxH)
            let current = window.contentLayoutRect.size
            if abs(current.width - targetW) > 8 || abs(current.height - targetH) > 8 {
                window.setContentSize(NSSize(width: targetW, height: targetH))
            }
        }
    }
}

public extension View {
    func resizableSheet(
        minWidth: CGFloat = 540,
        minHeight: CGFloat = 400,
        idealWidth: CGFloat? = nil,
        idealHeight: CGFloat? = nil
    ) -> some View {
        let ideal: NSSize? = (idealWidth != nil || idealHeight != nil)
            ? NSSize(width: idealWidth ?? minWidth, height: idealHeight ?? minHeight)
            : nil
        return background(ResizableSheetAccessor(minSize: NSSize(width: minWidth, height: minHeight), idealSize: ideal))
    }
}
