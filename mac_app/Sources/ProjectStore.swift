import Foundation
import AppKit
import ImageIO

@MainActor
final class ProjectStore: ObservableObject {
    @Published var rootURL: URL
    @Published var projects: [ProjectInfo] = []
    @Published var selectedProjectName: String?
    @Published var selectedPreset: PresetKind = .vlog
    @Published var presetFilter: PresetFilter = .all
    @Published var groupsConfig: ProjectGroupsFile = ProjectGroupsFile(groups: ["기본 프로젝트", "완료·보관함"], projectToGroup: [:])
    @Published var tasteProfileText: String = ""
    @Published var isScanning: Bool = false
    @Published var hasGeminiKey: Bool = false
    @Published var bgmTracks: [BgmTrackItem] = []
    @Published var previewingBgmPath: String? = nil

    private let imageCache = NSCache<NSURL, NSImage>()
    private var docCache: [URL: String] = [:]
    private var watchTimer: Timer?
    private var lastSignature: String = ""
    private var bgmAudioPlayer: NSSound? = nil

    init() {
        self.rootURL = ProjectStore.detectRootURL()
        loadGroupsConfig()
        checkGeminiKey()
        loadBgmLibrary()
        reloadAll()
        startAutoWatcher()
    }

    func loadBgmLibrary() {
        let libURL = rootURL.appendingPathComponent("bgm/library.json")
        let bgmRoot = rootURL.appendingPathComponent("bgm")
        guard let data = try? Data(contentsOf: libURL),
              let dict = try? JSONSerialization.jsonObject(with: data) as? [String: [String: Any]] else {
            return
        }
        var items: [BgmTrackItem] = []
        for (relPath, info) in dict {
            let dur = Int((info["duration"] as? Double) ?? 0)
            if dur >= 900 { continue } // Skip full 1-hour playlists
            let fileURL = bgmRoot.appendingPathComponent(relPath)
            let comps = relPath.components(separatedBy: "/")
            let folder = comps.count > 1 ? comps[0] : "기본"
            let title = comps.last ?? relPath
            let mood = (info["mood"] as? String) ?? "chill"
            let bpm = Int((info["bpm"] as? Double) ?? 0)
            let vocal = info["vocal"] as? Bool
            items.append(BgmTrackItem(
                relativePath: relPath,
                title: title,
                folder: folder,
                mood: mood,
                bpm: bpm,
                durationSec: dur,
                hasVocal: vocal,
                fileURL: fileURL
            ))
        }
        items.sort {
            if $0.mood != $1.mood { return $0.mood < $1.mood }
            return $0.relativePath.localizedStandardCompare($1.relativePath) == .orderedAscending
        }
        self.bgmTracks = items
    }

    func toggleBgmPreview(_ track: BgmTrackItem) {
        if previewingBgmPath == track.relativePath {
            stopBgmPreview()
            return
        }
        stopBgmPreview()
        if let sound = NSSound(contentsOf: track.fileURL, byReference: true) {
            bgmAudioPlayer = sound
            previewingBgmPath = track.relativePath
            sound.play()
        }
    }

    func stopBgmPreview() {
        bgmAudioPlayer?.stop()
        bgmAudioPlayer = nil
        previewingBgmPath = nil
    }

    func checkGeminiKey() {
        if let envVal = ProcessInfo.processInfo.environment["GEMINI_API_KEY"], !envVal.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty {
            hasGeminiKey = true
            return
        }
        let paths = [
            FileManager.default.homeDirectoryForCurrentUser.appendingPathComponent(".env"),
            rootURL.appendingPathComponent(".env"),
            rootURL.appendingPathComponent("workspace/.gemini_api_key")
        ]
        for p in paths {
            if let txt = try? String(contentsOf: p, encoding: .utf8) {
                for line in txt.components(separatedBy: .newlines) {
                    let trimmed = line.trimmingCharacters(in: .whitespacesAndNewlines)
                    if trimmed.hasPrefix("GEMINI_API_KEY=") {
                        let val = String(trimmed.dropFirst("GEMINI_API_KEY=".count)).trimmingCharacters(in: CharacterSet(charactersIn: " \"'"))
                        if !val.isEmpty {
                            hasGeminiKey = true
                            return
                        }
                    } else if p.lastPathComponent == ".gemini_api_key" && trimmed.count > 20 && !trimmed.contains("=") {
                        hasGeminiKey = true
                        return
                    }
                }
            }
        }
        hasGeminiKey = false
    }

    func saveGeminiKey(_ rawKey: String) {
        let key = rawKey.trimmingCharacters(in: CharacterSet(charactersIn: " \t\r\n\"'"))
        guard !key.isEmpty else { return }
        let envURL = FileManager.default.homeDirectoryForCurrentUser.appendingPathComponent(".env")
        var lines: [String] = []
        if let existing = try? String(contentsOf: envURL, encoding: .utf8) {
            lines = existing.components(separatedBy: .newlines).filter {
                !$0.trimmingCharacters(in: .whitespaces).hasPrefix("GEMINI_API_KEY=") && !$0.isEmpty
            }
        }
        lines.append("GEMINI_API_KEY=\(key)")
        let output = lines.joined(separator: "\n") + "\n"
        try? output.write(to: envURL, atomically: true, encoding: .utf8)
        try? FileManager.default.setAttributes([.posixPermissions: 0o600], ofItemAtPath: envURL.path)
        checkGeminiKey()
    }

    static func detectRootURL() -> URL {
        let envRoot = ProcessInfo.processInfo.environment["AUTOVIDEO_ROOT"]
        if let envRoot = envRoot, FileManager.default.fileExists(atPath: envRoot + "/auto_edit.py") {
            return URL(fileURLWithPath: envRoot)
        }
        let bundleParent = Bundle.main.bundleURL.deletingLastPathComponent()
        if FileManager.default.fileExists(atPath: bundleParent.appendingPathComponent("auto_edit.py").path) {
            return bundleParent
        }
        return URL(fileURLWithPath: "/Users/user/Desktop/AutoVideoEngine")
    }

    private func startAutoWatcher() {
        watchTimer = Timer.scheduledTimer(withTimeInterval: 3.0, repeats: true) { [weak self] _ in
            Task { @MainActor in
                self?.checkLightweightChanges()
            }
        }
    }

    private func checkLightweightChanges() {
        guard !isScanning else { return }
        let fm = FileManager.default
        let wsRoot = rootURL.appendingPathComponent("workspace")
        let outRoot = rootURL.appendingPathComponent("output")
        var sigParts: [String] = []
        if let dirs = try? fm.contentsOfDirectory(at: wsRoot, includingPropertiesForKeys: [.contentModificationDateKey], options: [.skipsHiddenFiles]) {
            for d in dirs where !d.lastPathComponent.hasPrefix("_") && !d.lastPathComponent.hasPrefix(".") {
                let m1 = (try? d.resourceValues(forKeys: [.contentModificationDateKey]).contentModificationDate?.timeIntervalSince1970) ?? 0
                let fcp = d.appendingPathComponent("fcp")
                let m2 = (try? fcp.resourceValues(forKeys: [.contentModificationDateKey]).contentModificationDate?.timeIntervalSince1970) ?? 0
                let outP = outRoot.appendingPathComponent(d.lastPathComponent)
                let m3 = (try? outP.resourceValues(forKeys: [.contentModificationDateKey]).contentModificationDate?.timeIntervalSince1970) ?? 0
                sigParts.append("\(d.lastPathComponent):\(Int(m1)):\(Int(m2)):\(Int(m3))")
            }
        }
        let sig = sigParts.sorted().joined(separator: "|")
        if !lastSignature.isEmpty && sig != lastSignature {
            reloadAll()
        }
        lastSignature = sig
    }

    var filteredProjects: [ProjectInfo] {
        projects.filter { $0.matches(filter: presetFilter) }
    }

    var selectedProject: ProjectInfo? {
        guard let name = selectedProjectName else { return filteredProjects.first ?? projects.first }
        return projects.first(where: { $0.name == name }) ?? filteredProjects.first ?? projects.first
    }

    // MARK: - Group Management

    private var groupsFileURL: URL {
        rootURL.appendingPathComponent("workspace/project_groups.json")
    }

    func loadGroupsConfig() {
        if let data = try? Data(contentsOf: groupsFileURL),
           let decoded = try? JSONDecoder().decode(ProjectGroupsFile.self, from: data) {
            self.groupsConfig = decoded
            if self.groupsConfig.groups.isEmpty {
                self.groupsConfig.groups = ["기본 프로젝트", "완료·보관함"]
            }
        }
    }

    func saveGroupsConfig() {
        if let data = try? JSONEncoder().encode(groupsConfig) {
            try? data.write(to: groupsFileURL, options: .atomic)
        }
    }

    func groupName(for projectName: String) -> String {
        let g = groupsConfig.projectToGroup[projectName] ?? "기본 프로젝트"
        return groupsConfig.groups.contains(g) ? g : (groupsConfig.groups.first ?? "기본 프로젝트")
    }

    func createGroup(_ rawName: String) {
        let trimmed = rawName.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty, !groupsConfig.groups.contains(trimmed) else { return }
        groupsConfig.groups.append(trimmed)
        saveGroupsConfig()
    }

    func deleteGroup(_ name: String) {
        guard groupsConfig.groups.count > 1 else { return }
        groupsConfig.groups.removeAll { $0 == name }
        let fallback = groupsConfig.groups.first ?? "기본 프로젝트"
        for (proj, grp) in groupsConfig.projectToGroup where grp == name {
            groupsConfig.projectToGroup[proj] = fallback
        }
        saveGroupsConfig()
    }

    func moveProject(_ projectName: String, toGroup groupName: String) {
        if !groupsConfig.groups.contains(groupName) {
            groupsConfig.groups.append(groupName)
        }
        groupsConfig.projectToGroup[projectName] = groupName
        saveGroupsConfig()
    }

    // MARK: - Storyboard Notes & Diff Snapshot

    func loadStoryboardNotes(for project: String) -> StoryboardNotesFile {
        let jsonURL = rootURL.appendingPathComponent("workspace/\(project)/스토리보드_수정메모.json")
        if let data = try? Data(contentsOf: jsonURL),
           let decoded = try? JSONDecoder().decode(StoryboardNotesFile.self, from: data) {
            return decoded
        }
        return StoryboardNotesFile(sheetNotes: [:], generalNote: "")
    }

    func saveStoryboardNotes(_ notes: StoryboardNotesFile, for project: String) {
        let wsDir = rootURL.appendingPathComponent("workspace/\(project)")
        let jsonURL = wsDir.appendingPathComponent("스토리보드_수정메모.json")
        let mdURL = wsDir.appendingPathComponent("스토리보드_수정메모.md")

        if let data = try? JSONEncoder().encode(notes) {
            try? data.write(to: jsonURL, options: .atomic)
        }

        var lines: [String] = ["# \(project) — 스토리보드·장면시트 수정 메모", ""]
        if !notes.generalNote.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty {
            lines.append("## 전체 수정 메모")
            lines.append(notes.generalNote)
            lines.append("")
        }
        let sortedKeys = notes.sheetNotes.keys.sorted()
        for k in sortedKeys {
            let v = (notes.sheetNotes[k] ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
            if !v.isEmpty {
                lines.append("## \(k)")
                lines.append(v)
                lines.append("")
            }
        }
        let mdText = lines.joined(separator: "\n")
        try? mdText.write(to: mdURL, atomically: true, encoding: .utf8)
        docCache.removeValue(forKey: mdURL)
    }

    func markStoryboardChangesReviewed(for project: ProjectInfo) {
        let snapURL = project.workspaceURL.appendingPathComponent(".storyboard_snapshot.json")
        var entries: [String: StoryboardSnapshotFile.Entry] = [:]
        for sb in project.storyboards {
            entries[sb.name] = StoryboardSnapshotFile.Entry(
                size: sb.fileSize,
                mtime: sb.modifiedDate.timeIntervalSince1970
            )
        }
        let snap = StoryboardSnapshotFile(
            entries: entries,
            savedAt: ISO8601DateFormatter().string(from: Date())
        )
        if let data = try? JSONEncoder().encode(snap) {
            try? data.write(to: snapURL, options: .atomic)
        }
        reloadAll()
    }

    // MARK: - Fast Async Loaders

    func loadDocumentText(url: URL, completion: @escaping (String) -> Void) {
        if let cached = docCache[url] {
            completion(cached)
            return
        }
        Task.detached(priority: .userInitiated) {
            let text = (try? String(contentsOf: url, encoding: .utf8)) ?? "문서를 읽을 수 없습니다: \(url.path)"
            await MainActor.run {
                self.docCache[url] = text
                completion(text)
            }
        }
    }

    func loadThumbnailImage(url: URL, maxPixelSize: Int = 2000, completion: @escaping (NSImage?) -> Void) {
        let key = url as NSURL
        if let cached = imageCache.object(forKey: key) {
            completion(cached)
            return
        }
        Task.detached(priority: .userInitiated) {
            var loadedImage: NSImage? = nil
            if let src = CGImageSourceCreateWithURL(url as CFURL, nil) {
                let opts: [CFString: Any] = [
                    kCGImageSourceCreateThumbnailFromImageAlways: true,
                    kCGImageSourceCreateThumbnailWithTransform: true,
                    kCGImageSourceThumbnailMaxPixelSize: maxPixelSize
                ]
                if let cgImg = CGImageSourceCreateThumbnailAtIndex(src, 0, opts as CFDictionary) {
                    loadedImage = NSImage(cgImage: cgImg, size: NSSize(width: cgImg.width, height: cgImg.height))
                }
            }
            if loadedImage == nil {
                loadedImage = NSImage(contentsOf: url)
            }
            let finalImg = loadedImage
            await MainActor.run {
                if let img = finalImg {
                    self.imageCache.setObject(img, forKey: key)
                }
                completion(finalImg)
            }
        }
    }

    // MARK: - Reload All

    func reloadAll() {
        isScanning = true
        docCache.removeAll()
        let root = rootURL
        let tasteURL = root.appendingPathComponent("취향_프로필.md")
        if let txt = try? String(contentsOf: tasteURL, encoding: .utf8) {
            self.tasteProfileText = txt
        }

        Task.detached(priority: .utility) {
            let loaded = Self.scanProjects(root: root)
            await MainActor.run {
                self.projects = loaded
                if self.selectedProjectName == nil || !loaded.contains(where: { $0.name == self.selectedProjectName }) {
                    let lastURL = root.appendingPathComponent("workspace/.last_project")
                    if let last = try? String(contentsOf: lastURL, encoding: .utf8).trimmingCharacters(in: .whitespacesAndNewlines),
                       loaded.contains(where: { $0.name == last }) {
                        self.selectedProjectName = last
                    } else {
                        self.selectedProjectName = loaded.first?.name
                    }
                }
                self.isScanning = false
            }
        }
    }

    func saveTasteProfile(_ newText: String) {
        let tasteURL = rootURL.appendingPathComponent("취향_프로필.md")
        try? newText.write(to: tasteURL, atomically: true, encoding: .utf8)
        tasteProfileText = newText
    }

    func loadGlossary(for project: String) -> String {
        let url = rootURL.appendingPathComponent("workspace").appendingPathComponent(project).appendingPathComponent("glossary.txt")
        return (try? String(contentsOf: url, encoding: .utf8)) ?? "# 자막 오인식 교정 사전 (형식: 정답 = 오인식1, 오인식2)\n"
    }

    func saveGlossary(_ text: String, for project: String) {
        let url = rootURL.appendingPathComponent("workspace").appendingPathComponent(project).appendingPathComponent("glossary.txt")
        try? text.write(to: url, atomically: true, encoding: .utf8)
    }

    nonisolated static func directoryBytes(_ url: URL) -> Int64 {
        let fm = FileManager.default
        guard fm.fileExists(atPath: url.path) else { return 0 }
        var total: Int64 = 0
        let keys: [URLResourceKey] = [.isRegularFileKey, .fileSizeKey]
        guard let enumerator = fm.enumerator(at: url, includingPropertiesForKeys: keys, options: [.skipsHiddenFiles]) else {
            return 0
        }
        for case let fileURL as URL in enumerator {
            if let vals = try? fileURL.resourceValues(forKeys: Set(keys)),
               vals.isRegularFile == true,
               let sz = vals.fileSize {
                total += Int64(sz)
            }
        }
        return total
    }

    nonisolated static func inspectManifest(manifestURL: URL) -> (count: Int, sourcePath: String, firstClipReachable: Bool) {
        guard let data = try? Data(contentsOf: manifestURL),
              let json = try? JSONSerialization.jsonObject(with: data) as? [String: Any] else {
            return (0, "", false)
        }
        let src = (json["source"] as? String) ?? ""
        let clips = (json["clips"] as? [[String: Any]]) ?? []
        var reachable = false
        if let first = clips.first {
            if let loc = first["local"] as? String, FileManager.default.fileExists(atPath: loc) {
                reachable = true
            } else if let p = first["path"] as? String, FileManager.default.fileExists(atPath: p) {
                reachable = true
            }
        }
        if !reachable && !src.isEmpty && FileManager.default.fileExists(atPath: src) {
            reachable = true
        }
        return (clips.count, src, reachable)
    }

    nonisolated static func inspectEdl(edlURL: URL?) -> (cuts: Int, bgm: String?) {
        guard let u = edlURL,
              let data = try? Data(contentsOf: u),
              let json = try? JSONSerialization.jsonObject(with: data) as? [String: Any] else {
            return (0, nil)
        }
        let clips = (json["clips"] as? [[String: Any]]) ?? []
        let bgm = json["bgm"] as? String
        return (clips.count, bgm)
    }

    nonisolated static func scanProjects(root: URL) -> [ProjectInfo] {
        let fm = FileManager.default
        let wsRoot = root.appendingPathComponent("workspace")
        let mediaRoot = root.appendingPathComponent("media")
        let outRoot = root.appendingPathComponent("output")

        guard let items = try? fm.contentsOfDirectory(at: wsRoot, includingPropertiesForKeys: [.isDirectoryKey], options: [.skipsHiddenFiles]) else {
            return []
        }

        var result: [ProjectInfo] = []
        for dir in items {
            let name = dir.lastPathComponent
            if name.hasPrefix("_") || name.hasPrefix(".") { continue }
            var isDir: ObjCBool = false
            guard fm.fileExists(atPath: dir.path, isDirectory: &isDir), isDir.boolValue else { continue }

            let manifestURL = dir.appendingPathComponent("manifest.json")
            let (clipCount, manifestSource, firstReachable) = inspectManifest(manifestURL: manifestURL)

            // Read 경로설정.json if present
            var customSourceDir: String? = nil
            var externalOutputDir: String? = nil
            let pathCfgURL = dir.appendingPathComponent("경로설정.json")
            if let cfgData = try? Data(contentsOf: pathCfgURL),
               let cfgJson = try? JSONSerialization.jsonObject(with: cfgData) as? [String: Any] {
                customSourceDir = cfgJson["source_dir"] as? String
                externalOutputDir = cfgJson["external_output_dir"] as? String
            }

            let mediaDir = mediaRoot.appendingPathComponent(name)
            let proxiesDir = dir.appendingPathComponent("proxies")
            let cacheDir = dir.appendingPathComponent("cache")
            let fcpDir = dir.appendingPathComponent("fcp")
            let transcriptsDir = dir.appendingPathComponent("transcripts")
            let geminiDir = dir.appendingPathComponent("gemini_scenes")
            let geminiAnalyzedCount = (try? fm.contentsOfDirectory(at: geminiDir, includingPropertiesForKeys: nil, options: [.skipsHiddenFiles]).filter { $0.pathExtension == "json" }.count) ?? 0

            let mediaBytes = directoryBytes(mediaDir)
            let proxiesBytes = directoryBytes(proxiesDir)
            let cacheBytes = directoryBytes(cacheDir)
            let preservedBytes = directoryBytes(fcpDir) + directoryBytes(transcriptsDir)

            let currentSourcePath = customSourceDir ?? manifestSource
            let isSourceAccessible = (mediaBytes > 0) || firstReachable || (customSourceDir != nil && fm.fileExists(atPath: customSourceDir!))

            // Collect FCP XMLs (excluding 왕복테스트)
            var allFcpXMLs: [URL] = []
            if let fcpFiles = try? fm.contentsOfDirectory(at: fcpDir, includingPropertiesForKeys: [.contentModificationDateKey], options: [.skipsHiddenFiles]) {
                allFcpXMLs = fcpFiles.filter {
                    let ext = $0.pathExtension.lowercased()
                    let fname = $0.lastPathComponent
                    return (ext == "fcpxml" || ext == "fcpxmld") && !fname.contains("왕복테스트")
                }.sorted(by: {
                    let d1 = (try? $0.resourceValues(forKeys: [.contentModificationDateKey]).contentModificationDate) ?? .distantPast
                    let d2 = (try? $1.resourceValues(forKeys: [.contentModificationDateKey]).contentModificationDate) ?? .distantPast
                    return d1 > d2
                })
            }

            // Collect builds from local output/{name} AND externalOutputDir (if set)
            var builds: [BuildOutputItem] = []
            let projOutDir = outRoot.appendingPathComponent(name)
            builds += collectBuilds(fromProjectOutRoot: projOutDir, isExternal: false)

            if let extOut = externalOutputDir {
                let extURL = URL(fileURLWithPath: extOut)
                if fm.fileExists(atPath: extURL.path) {
                    builds += collectBuilds(fromProjectOutRoot: extURL, isExternal: true)
                }
            }

            if name == "신혼여행" {
                let v2Dir = outRoot.appendingPathComponent("v2")
                if let bVlog = parseBuildDirectory(v2Dir, presetKind: .vlog, isExternal: false, filterKeyword: "vlog") {
                    builds.append(bVlog)
                }
                if let bPre = parseBuildDirectory(v2Dir, presetKind: .preWedding, isExternal: false, filterKeyword: "pre_wedding") {
                    builds.append(bPre)
                }
            }
            builds.sort(by: { $0.modifiedDate > $1.modifiedDate })

            // Storyboard items + snapshot comparison
            let snapURL = dir.appendingPathComponent(".storyboard_snapshot.json")
            var existingSnapshot: StoryboardSnapshotFile? = nil
            if let snapData = try? Data(contentsOf: snapURL),
               let decoded = try? JSONDecoder().decode(StoryboardSnapshotFile.self, from: snapData) {
                existingSnapshot = decoded
            }

            var storyboards: [StoryboardItem] = []
            var initialSnapEntries: [String: StoryboardSnapshotFile.Entry] = [:]

            if let wsFiles = try? fm.contentsOfDirectory(at: dir, includingPropertiesForKeys: [.contentModificationDateKey, .fileSizeKey], options: [.skipsHiddenFiles]) {
                let sbURLs = wsFiles.filter {
                    let n = $0.lastPathComponent
                    return (n.hasPrefix("storyboard_") || n.hasPrefix("장면시트_")) && $0.pathExtension.lowercased() == "jpg"
                }.sorted(by: { $0.lastPathComponent.localizedStandardCompare($1.lastPathComponent) == .orderedAscending })

                for u in sbURLs {
                    let fname = u.lastPathComponent
                    let vals = try? u.resourceValues(forKeys: [.contentModificationDateKey, .fileSizeKey])
                    let mtimeDate = vals?.contentModificationDate ?? Date.distantPast
                    let fsize = Int64(vals?.fileSize ?? 0)
                    initialSnapEntries[fname] = StoryboardSnapshotFile.Entry(size: fsize, mtime: mtimeDate.timeIntervalSince1970)

                    let changeKind: StoryboardChangeKind
                    if let snap = existingSnapshot {
                        if let prev = snap.entries[fname] {
                            if prev.size != fsize || abs(prev.mtime - mtimeDate.timeIntervalSince1970) > 1.0 {
                                changeKind = .modified
                            } else {
                                changeKind = .unchanged
                            }
                        } else {
                            changeKind = .newlyCreated
                        }
                    } else {
                        changeKind = .unchanged
                    }

                    storyboards.append(StoryboardItem(
                        name: fname,
                        url: u,
                        modifiedDate: mtimeDate,
                        fileSize: fsize,
                        changeKind: changeKind
                    ))
                }
            }

            if existingSnapshot == nil && !initialSnapEntries.isEmpty {
                let newSnap = StoryboardSnapshotFile(
                    entries: initialSnapEntries,
                    savedAt: ISO8601DateFormatter().string(from: Date())
                )
                if let data = try? JSONEncoder().encode(newSnap) {
                    try? data.write(to: snapURL, options: .atomic)
                }
            }

            // Build per-preset status
            var presetStates: [PresetKind: PresetWorkspaceStatus] = [:]
            var presetsUsed: Set<PresetKind> = []

            for pk in PresetKind.allCases {
                let ctxURL = dir.appendingPathComponent("context_\(pk.rawValue).md")
                let hasCtx = fm.fileExists(atPath: ctxURL.path)

                let edlURL = dir.appendingPathComponent("edl_\(pk.rawValue).json")
                let validEdlURL = fm.fileExists(atPath: edlURL.path) ? edlURL : nil
                let (cutCnt, curBgm) = inspectEdl(edlURL: validEdlURL)

                let lockedURL = fcpDir.appendingPathComponent("edl_\(pk.rawValue)_fcp.json")
                let validLockedURL = fm.fileExists(atPath: lockedURL.path) ? lockedURL : nil

                let diffURL = fcpDir.appendingPathComponent("변경요약.md")
                let validDiffURL = (validLockedURL != nil && fm.fileExists(atPath: diffURL.path)) ? diffURL : nil

                let matchingXMLs = allFcpXMLs.filter { u in
                    let n = u.lastPathComponent.lowercased()
                    switch pk {
                    case .highlight:
                        return n.contains("하이라이트") || n.contains("highlight")
                    case .wedding:
                        return (n.contains("웨딩") || n.contains("wedding")) && !n.contains("pre") && !n.contains("식전")
                    case .preWedding:
                        return n.contains("식전") || n.contains("pre_wedding") || n.contains("prewedding")
                    case .vlog:
                        return !n.contains("하이라이트") && !n.contains("highlight") && !n.contains("웨딩") && !n.contains("wedding") && !n.contains("식전")
                    }
                }

                let matchingSB = storyboards.filter { sb in
                    sb.name == "storyboard_\(pk.rawValue).jpg" || sb.name.hasPrefix("storyboard_\(pk.rawValue)_")
                }

                let matchingBuilds = builds.filter { b in
                    b.presetKind == pk
                }

                let st = PresetWorkspaceStatus(
                    preset: pk,
                    hasContext: hasCtx,
                    draftEdlURL: validEdlURL,
                    draftCutCount: cutCnt,
                    currentBgm: curBgm,
                    fcpProjectXMLs: matchingXMLs,
                    fcpLockedEdlURL: validLockedURL,
                    fcpDiffSummaryURL: validDiffURL,
                    storyboards: matchingSB,
                    builds: matchingBuilds
                )
                presetStates[pk] = st
                if st.hasDraft || st.hasFcpExport || st.hasRenderedVideo || st.hasContext {
                    presetsUsed.insert(pk)
                }
            }
            if presetsUsed.isEmpty {
                presetsUsed.insert(.vlog)
            }

            let hasMasterVideo = builds.contains(where: { $0.isMasterBuild })
            let stage: ProjectStage
            if (mediaBytes + proxiesBytes + cacheBytes) == 0 && !presetsUsed.isEmpty && !hasMasterVideo {
                stage = .cleaned
            } else if hasMasterVideo {
                stage = .rendered
            } else if presetStates.values.contains(where: { $0.hasFcpImported }) {
                stage = .fcpImported
            } else if presetStates.values.contains(where: { $0.hasDraft }) {
                stage = .drafted
            } else {
                stage = .scanned
            }

            let lastMsgURL = dir.appendingPathComponent(".last_ai_message.txt")
            let lastAiMsg = (try? String(contentsOf: lastMsgURL, encoding: .utf8).trimmingCharacters(in: .whitespacesAndNewlines)).flatMap { $0.isEmpty ? nil : $0 }

            result.append(ProjectInfo(
                name: name,
                workspaceURL: dir,
                clipCount: clipCount,
                geminiAnalyzedCount: geminiAnalyzedCount,
                stage: stage,
                presetsUsed: presetsUsed,
                presetStates: presetStates,
                hasLocalMedia: mediaBytes > 0,
                isSourceAccessible: isSourceAccessible,
                currentSourcePath: currentSourcePath,
                externalOutputPath: externalOutputDir,
                cleanableMediaBytes: mediaBytes,
                cleanableProxiesBytes: proxiesBytes,
                cleanableCacheBytes: cacheBytes,
                preservedBytes: preservedBytes,
                builds: builds,
                storyboards: storyboards,
                lastAiMessage: lastAiMsg
            ))
        }

        return result.sorted(by: { $0.name.localizedStandardCompare($1.name) == .orderedAscending })
    }

    nonisolated static func collectBuilds(fromProjectOutRoot projOutDir: URL, isExternal: Bool) -> [BuildOutputItem] {
        let fm = FileManager.default
        var list: [BuildOutputItem] = []
        guard let subDirs = try? fm.contentsOfDirectory(at: projOutDir, includingPropertiesForKeys: [.isDirectoryKey], options: [.skipsHiddenFiles]) else {
            return []
        }
        for sDir in subDirs {
            let folderName = sDir.lastPathComponent
            if let pk = PresetKind(rawValue: folderName) {
                if let verDirs = try? fm.contentsOfDirectory(at: sDir, includingPropertiesForKeys: [.isDirectoryKey, .contentModificationDateKey], options: [.skipsHiddenFiles]) {
                    for vDir in verDirs {
                        if let b = parseBuildDirectory(vDir, presetKind: pk, isExternal: isExternal) {
                            list.append(b)
                        }
                    }
                }
            } else {
                // Direct video folder on external drive
                let guessedPreset: PresetKind = folderName.contains("하이라이트") || folderName.contains("highlight") ? .highlight : .vlog
                if let b = parseBuildDirectory(sDir, presetKind: guessedPreset, isExternal: isExternal) {
                    list.append(b)
                }
            }
        }
        // Also check if MP4s are placed directly in projOutDir on external drive
        if let directBuild = parseBuildDirectory(projOutDir, presetKind: .vlog, isExternal: isExternal) {
            list.append(directBuild)
        }
        return list
    }

    nonisolated static func parseBuildDirectory(_ vDir: URL, presetKind: PresetKind, isExternal: Bool, filterKeyword: String? = nil) -> BuildOutputItem? {
        let fm = FileManager.default
        guard let files = try? fm.contentsOfDirectory(at: vDir, includingPropertiesForKeys: [.contentModificationDateKey, .fileSizeKey], options: [.skipsHiddenFiles]) else {
            return nil
        }
        var videos: [URL] = []
        var fcpxml: URL? = nil
        var cutList: URL? = nil
        var srt: URL? = nil

        for f in files.sorted(by: { $0.lastPathComponent < $1.lastPathComponent }) {
            let fname = f.lastPathComponent
            if let kw = filterKeyword, !fname.contains(kw) { continue }
            let ext = f.pathExtension.lowercased()
            if ext == "mp4" || ext == "mov" || ext == "m4v" {
                videos.append(f)
            } else if ext == "fcpxml" {
                fcpxml = f
            } else if fname == "cut_list.md" {
                cutList = f
            } else if ext == "srt" {
                srt = f
            }
        }
        // ★ 중요: 아직 렌더링 중이어서 완성된 영상 파일(.mp4/.mov)이 하나도 없는 빈 폴더는 결과물 목록에 띄우지 않음!
        if videos.isEmpty { return nil }
        let modDate = (try? videos.first?.resourceValues(forKeys: [.contentModificationDateKey]).contentModificationDate)
            ?? (try? vDir.resourceValues(forKeys: [.contentModificationDateKey]).contentModificationDate)
            ?? Date.distantPast
        let total = videos.reduce(Int64(0)) { acc, u in
            let sz = (try? u.resourceValues(forKeys: [.fileSizeKey]).fileSize) ?? 0
            return acc + Int64(sz)
        }
        return BuildOutputItem(
            id: "\(vDir.path)-\(presetKind.rawValue)-\(filterKeyword ?? "")",
            presetKind: presetKind,
            versionName: vDir.lastPathComponent,
            directoryURL: vDir,
            modifiedDate: modDate,
            videos: videos,
            fcpxmlURL: fcpxml,
            cutListURL: cutList,
            srtURL: srt,
            totalBytes: total,
            isExternalDrive: isExternal
        )
    }
}
