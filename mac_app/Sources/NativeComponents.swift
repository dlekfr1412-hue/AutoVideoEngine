import SwiftUI
import AVKit
import AppKit

/// Req #2: Crash-free native macOS AVPlayerView wrapper (replaces buggy SwiftUI VideoPlayer on 10GB+ MP4s)
@MainActor
final class VideoPlaybackController: ObservableObject {
    @Published var currentURL: URL? = nil
    let player = AVPlayer()

    func play(url: URL) {
        if currentURL == url {
            player.play()
            return
        }
        player.pause()
        player.replaceCurrentItem(with: nil)
        currentURL = url
        let item = AVPlayerItem(url: url)
        player.replaceCurrentItem(with: item)
        player.play()
    }

    func stop() {
        player.pause()
        player.replaceCurrentItem(with: nil)
        currentURL = nil
    }
}

struct NativeAVPlayerView: NSViewRepresentable {
    let player: AVPlayer

    func makeNSView(context: Context) -> AVPlayerView {
        let view = AVPlayerView()
        view.controlsStyle = .inline
        view.showsFullScreenToggleButton = true
        view.player = player
        return view
    }

    func updateNSView(_ nsView: AVPlayerView, context: Context) {
        if nsView.player !== player {
            nsView.player = player
        }
    }

    static func dismantleNSView(_ nsView: AVPlayerView, coordinator: ()) {
        nsView.player?.pause()
        nsView.player = nil
    }
}

/// Req #4: Zero-lag native macOS NSTextView for viewing large Markdown / Cut-list / Diff documents
struct FastReadOnlyTextView: NSViewRepresentable {
    let text: String

    func makeNSView(context: Context) -> NSScrollView {
        let scrollView = NSTextView.scrollableTextView()
        scrollView.hasVerticalScroller = true
        scrollView.hasHorizontalScroller = false
        scrollView.autohidesScrollers = true
        scrollView.drawsBackground = true
        scrollView.backgroundColor = NSColor.textBackgroundColor

        if let textView = scrollView.documentView as? NSTextView {
            textView.isEditable = false
            textView.isSelectable = true
            textView.isRichText = false
            textView.font = NSFont.monospacedSystemFont(ofSize: 12.5, weight: .regular)
            textView.textColor = NSColor.labelColor
            textView.backgroundColor = NSColor.textBackgroundColor
            textView.textContainerInset = NSSize(width: 14, height: 14)
            textView.string = text
        }
        return scrollView
    }

    func updateNSView(_ nsView: NSScrollView, context: Context) {
        guard let textView = nsView.documentView as? NSTextView else { return }
        if textView.string != text {
            textView.string = text
            textView.scrollToBeginningOfDocument(nil)
        }
    }
}

