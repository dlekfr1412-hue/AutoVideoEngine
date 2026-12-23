import Foundation
import AppKit

@MainActor
final class PipelineRunner: ObservableObject {
    @Published var isRunning: Bool = false
    @Published var currentTaskTitle: String = ""
    @Published var logText: String = "준비 완료. 왼쪽에서 프로젝트를 고르거나 새 영상 작업을 시작하세요.\n"
    @Published var lastExitCode: Int32? = nil
    @Published var showLogDrawer: Bool = true
    @Published var latestStatusLine: String = ""
    @Published var recentLines: [String] = []
    @Published var progressFraction: Double? = nil

    private var activeProcess: Process?

    func appendLog(_ text: String) {
        logText += text
        if logText.count > 120_000 {
            logText = String(logText.suffix(90_000))
        }
        let lines = text.components(separatedBy: .newlines)
            .map { $0.trimmingCharacters(in: .whitespacesAndNewlines) }
            .filter { !$0.isEmpty && !$0.hasPrefix("━") && !$0.hasPrefix("$ ") }
        if let last = lines.last {
            latestStatusLine = last
            parseProgress(from: last)
        }
        for ln in lines {
            recentLines.append(ln)
        }
        if recentLines.count > 12 {
            recentLines = Array(recentLines.suffix(12))
        }
    }

    private func parseProgress(from line: String) {
        // Parse "[12/123]" or "45%" patterns
        if let pctRange = line.range(of: #"\b([0-9]{1,3})%"#, options: .regularExpression) {
            let numStr = line[pctRange].replacingOccurrences(of: "%", with: "").trimmingCharacters(in: .whitespaces)
            if let v = Double(numStr), v >= 0, v <= 100 {
                progressFraction = v / 100.0
                return
            }
        }
        if let ratioRange = line.range(of: #"\[([0-9]+)/([0-9]+)\]"#, options: .regularExpression) {
            let inner = line[ratioRange].trimmingCharacters(in: CharacterSet(charactersIn: "[]"))
            let parts = inner.split(separator: "/")
            if parts.count == 2, let a = Double(parts[0]), let b = Double(parts[1]), b > 0 {
                progressFraction = min(1.0, max(0.0, a / b))
            }
        }
    }

    func clearLog() {
        logText = ""
        lastExitCode = nil
    }

    func stopCurrentTask() {
        guard let proc = activeProcess, proc.isRunning else { return }
        proc.terminate()
        appendLog("\n[중단됨] 사용자가 작업을 중단했습니다.\n")
        isRunning = false
    }

    func runPython(
        rootURL: URL,
        title: String,
        args: [String],
        onComplete: (@MainActor (Bool) -> Void)? = nil
    ) {
        guard !isRunning else { return }
        let venvPy = rootURL.appendingPathComponent(".venv/bin/python").path
        let cmdLine = ([venvPy] + args).map { arg in
            arg.contains(" ") ? "\"\(arg)\"" : arg
        }.joined(separator: " ")

        runShellCommand(
            rootURL: rootURL,
            title: title,
            executable: venvPy,
            arguments: args,
            displayCommand: cmdLine,
            onComplete: onComplete
        )
    }

    func runShellCommand(
        rootURL: URL,
        title: String,
        executable: String,
        arguments: [String],
        displayCommand: String,
        onComplete: (@MainActor (Bool) -> Void)? = nil
    ) {
        guard !isRunning else { return }
        isRunning = true
        currentTaskTitle = title
        lastExitCode = nil
        latestStatusLine = "작업 시작 중..."
        recentLines = []
        progressFraction = nil
        showLogDrawer = true

        let timestamp = ISO8601DateFormatter().string(from: Date())
        appendLog("\n━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━\n")
        appendLog("▶ [\(timestamp)] \(title)\n")
        appendLog("$ \(displayCommand)\n\n")

        let process = Process()
        process.currentDirectoryURL = rootURL
        process.executableURL = URL(fileURLWithPath: executable)
        process.arguments = arguments

        var env = ProcessInfo.processInfo.environment
        let extraPaths = ["/opt/homebrew/bin", "/usr/local/bin", "/usr/bin", "/bin", "\(NSHomeDirectory())/.local/bin"]
        let existingPath = env["PATH"] ?? "/usr/bin:/bin"
        env["PATH"] = (extraPaths + [existingPath]).joined(separator: ":")
        env["PYTHONUNBUFFERED"] = "1"
        process.environment = env

        let pipe = Pipe()
        process.standardOutput = pipe
        process.standardError = pipe
        process.standardInput = FileHandle.nullDevice

        pipe.fileHandleForReading.readabilityHandler = { [weak self] handle in
            let data = handle.availableData
            guard !data.isEmpty, let chunk = String(data: data, encoding: .utf8) else { return }
            Task { @MainActor in
                self?.appendLog(chunk)
            }
        }

        process.terminationHandler = { [weak self] proc in
            pipe.fileHandleForReading.readabilityHandler = nil
            let code = proc.terminationStatus
            Task { @MainActor in
                guard let self = self else { return }
                self.isRunning = false
                self.lastExitCode = code
                self.activeProcess = nil
                if code == 0 {
                    self.progressFraction = 1.0
                    self.appendLog("\n✓ 완료: \(title) (성공)\n")
                    NSSound(named: NSSound.Name("Glass"))?.play()
                } else {
                    self.appendLog("\n✗ 종료 코드 \(code): \(title) — 위 로그를 확인하세요.\n")
                }
                onComplete?(code == 0)
            }
        }

        do {
            try process.run()
            activeProcess = process
        } catch {
            isRunning = false
            lastExitCode = -1
            appendLog("\n✗ 실행 실패: \(error.localizedDescription)\n")
            onComplete?(false)
        }
    }

    /// 외부 터미널을 띄우지 않고 앱 내부에서 바로 2단계(Claude / Gemini / Antigravity 연동 + FCPXML + 스토리보드)를 일괄 실행
    func runStep2InApp(
        rootURL: URL,
        project: String,
        preset: PresetKind,
        engine: String = "claude",
        userNote: String = "",
        chosenBgm: String = "",
        continueChat: String = "",
        applyBgmOnly: Bool = false,
        buildOnly: Bool = false,
        onComplete: (@MainActor (Bool) -> Void)? = nil
    ) {
        let engineLabel: String
        if engine == "gemini" {
            engineLabel = "Gemini 무료 엔진"
        } else if engine == "antigravity" {
            engineLabel = "Antigravity 연동"
        } else {
            engineLabel = "Claude AI"
        }
        var args = [
            "tools/run_claude_in_app.py",
            "--project", project,
            "--preset", preset.rawValue,
            "--engine", engine
        ]
        let trimmedNote = userNote.trimmingCharacters(in: .whitespacesAndNewlines)
        if !trimmedNote.isEmpty {
            args += ["--note", trimmedNote]
        }
        let trimmedBgm = chosenBgm.trimmingCharacters(in: .whitespacesAndNewlines)
        if !trimmedBgm.isEmpty {
            args += ["--bgm", trimmedBgm]
        }
        let trimmedContinue = continueChat.trimmingCharacters(in: .whitespacesAndNewlines)
        if !trimmedContinue.isEmpty {
            args += ["--continue-chat", trimmedContinue]
        }
        if applyBgmOnly {
            args.append("--apply-bgm-only")
        }
        if buildOnly {
            args.append("--build-only")
        }
        let titleText: String
        if buildOnly {
            titleText = "[\(project)] \(preset.shortBadge) 파컷 파일(.fcpxml) + 스토리보드 즉시 빌드"
        } else if applyBgmOnly {
            titleText = "[\(project)] 배경음악(BGM) 변경 및 파컷 파일 갱신"
        } else if engine == "antigravity" {
            titleText = "[\(project)] Antigravity 연동 작업서 생성 및 명령어 복사"
        } else if !trimmedContinue.isEmpty {
            titleText = "[\(project)] AI에게 답변 전달 및 이어서 편집 (\(engineLabel))"
        } else {
            titleText = "[\(project)] \(preset.shortBadge) 1차 편집 + 파컷 파일 + 스토리보드 생성 (\(engineLabel))"
        }
        if engine == "antigravity" {
            let bgmName = trimmedBgm.isEmpty ? "AI 자동 선곡" : URL(fileURLWithPath: trimmedBgm).lastPathComponent
            let effectiveReq = !trimmedContinue.isEmpty ? trimmedContinue : trimmedNote
            var clipStr = "workspace/ANTIGRAVITY_TASK.md 읽고 '\(project)' (\(preset.shortBadge), BGM: \(bgmName)) 편집·파컷파일·스토리보드 작업 바로 실행해줘."
            if !effectiveReq.isEmpty {
                clipStr += " 요청사항: \(effectiveReq)"
            }
            NSPasteboard.general.clearContents()
            NSPasteboard.general.setString(clipStr, forType: .string)
        }
        runPython(
            rootURL: rootURL,
            title: titleText,
            args: args,
            onComplete: { ok in
                if engine == "antigravity" {
                    let clipFile = rootURL.appendingPathComponent("workspace/.antigravity_clip.txt")
                    if let saved = try? String(contentsOf: clipFile, encoding: .utf8), !saved.isEmpty {
                        NSPasteboard.general.clearContents()
                        NSPasteboard.general.setString(saved, forType: .string)
                    }
                }
                onComplete?(ok)
            }
        )
    }

    /// Claude Code를 터미널에서 해당 프로젝트·스킬 프롬프트로 바로 열어주는 도우미 (AppleScript 권한 오류 -1743 없이 .command로 실행)
    func openClaudeInTerminal(rootURL: URL, project: String, preset: PresetKind, userNote: String) {
        let notePart = userNote.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
            ? ""
            : " 추가 요청사항: \(userNote)"
        let geminiDir = rootURL.appendingPathComponent("workspace/\(project)/gemini_scenes")
        let hasGeminiScenes = ((try? FileManager.default.contentsOfDirectory(atPath: geminiDir.path).filter { $0.hasSuffix(".json") }.count) ?? 0) > 0
        let geminiOpt = hasGeminiScenes
            ? " (참고: workspace/\(project)/context_\(preset.rawValue).md 에 이미 ✨ Gemini 시각·표정 분석 요약과 ★추천점수가 모두 포함되어 있으니, 크레딧 절약을 위해 contact_sheets/*.jpg 이미지들을 일일이 열지 말고 context_\(preset.rawValue).md 텍스트 정보만으로 바로 구성해 줘.)"
            : ""
        let prompt = "취향_프로필.md를 먼저 읽고 프로젝트 '\(project)'의 \(preset.rawValue) 편집 EDL(workspace/\(project)/edl_\(preset.rawValue).json) 및 Final Cut 편집용 FCPXML과 스토리보드를 작성해 줘.\(geminiOpt)\(notePart)"
        let escapedRoot = rootURL.path.replacingOccurrences(of: "\"", with: "\\\"")
        let escapedPrompt = prompt.replacingOccurrences(of: "\"", with: "\\\"")

        let cmdFile = rootURL.appendingPathComponent("workspace/.launch_claude.command")
        let scriptContent = """
        #!/bin/zsh
        cd "\(escapedRoot)"
        export PATH="$HOME/.local/bin:/opt/homebrew/bin:/usr/local/bin:$PATH"
        echo "▶ [AutoVideoEngine] 프로젝트: \(project) / 프리셋: \(preset.rawValue)"
        claude "\(escapedPrompt)"
        """
        do {
            try scriptContent.write(to: cmdFile, atomically: true, encoding: .utf8)
            try FileManager.default.setAttributes([.posixPermissions: 0o755], ofItemAtPath: cmdFile.path)
            NSWorkspace.shared.open(cmdFile)
            appendLog("\n▶ Terminal에서 Claude Code 세션을 열었습니다 (프로젝트: \(project), 프리셋: \(preset.rawValue))\n")
        } catch {
            appendLog("\n[알림] 터미널 실행 파일 생성 실패: \(error.localizedDescription)\n아래 명령어를 터미널에 붙여넣으세요:\ncd \"\(rootURL.path)\" && claude \"\(prompt)\"\n")
        }
    }
}

