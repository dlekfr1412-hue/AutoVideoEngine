import SwiftUI
import AppKit

@main
struct AutoVideoEngineApp: App {
    @StateObject private var store = ProjectStore()
    @StateObject private var runner = PipelineRunner()

    init() {
        NSWindow.allowsAutomaticWindowTabbing = false
    }

    var body: some Scene {
        WindowGroup("AutoVideoEngine 스튜디오 — 저작권자: 이주승") {
            MainView()
                .environmentObject(store)
                .environmentObject(runner)
                .frame(minWidth: 1120, minHeight: 740)
        }
        .commands {
            CommandGroup(replacing: .newItem) {
                Button("프로젝트 목록 새로고침") {
                    store.reloadAll()
                }
                .keyboardShortcut("r", modifiers: [.command])
            }
            CommandGroup(replacing: .appInfo) {
                Button("AutoVideoEngine에 관하여 (저작권자: 이주승)") {
                    NSApplication.shared.orderFrontStandardAboutPanel(options: [
                        NSApplication.AboutPanelOptionKey.applicationName: "AutoVideoEngine",
                        NSApplication.AboutPanelOptionKey.applicationVersion: "1.1",
                        NSApplication.AboutPanelOptionKey.credits: NSAttributedString(
                            string: "개인 맞춤형 자동 영상 편집 스튜디오\n저작권자: 이주승 (Juseung Lee)\n\(COPYRIGHT_NOTICE)",
                            attributes: [
                                .font: NSFont.systemFont(ofSize: 12),
                                .foregroundColor: NSColor.labelColor
                            ]
                        )
                    ])
                }
            }
        }
    }
}
