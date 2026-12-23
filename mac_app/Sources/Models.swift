import Foundation

let COPYRIGHT_NOTICE = "Copyright © 2026 이주승 (Juseung Lee). All rights reserved."
let COPYRIGHT_SHORT = "저작권자: 이주승"

enum PresetKind: String, CaseIterable, Identifiable {
    case vlog = "vlog"
    case highlight = "highlight"
    case wedding = "wedding"
    case preWedding = "pre_wedding"

    var id: String { rawValue }

    var title: String {
        switch self {
        case .vlog: return "브이로그 (Vlog)"
        case .highlight: return "하이라이트 (Highlight)"
        case .wedding: return "웨딩 본식 (Wedding)"
        case .preWedding: return "식전영상 (Pre-Wedding)"
        }
    }

    var shortBadge: String {
        switch self {
        case .vlog: return "브이로그"
        case .highlight: return "하이라이트"
        case .wedding: return "웨딩"
        case .preWedding: return "식전영상"
        }
    }

    var emojiTitle: String {
        switch self {
        case .vlog: return "🎬 브이로그 (Vlog)"
        case .highlight: return "✨ 하이라이트 (Highlight)"
        case .wedding: return "💍 웨딩 본식 (Wedding)"
        case .preWedding: return "💐 식전영상 (Pre-Wedding)"
        }
    }

    var subtitle: String {
        switch self {
        case .vlog: return "대화·현장음 중심, 전환 구간 음악 + 오프닝 박자 맞춤"
        case .highlight: return "음악 리듬에 맞춘 빠른 템포 하이라이트 (3분 안팎)"
        case .wedding: return "본식 흐름 중심 다큐멘터리 편집"
        case .preWedding: return "감성적인 웨딩 클립 모음"
        }
    }

    var icon: String {
        switch self {
        case .vlog: return "video.bubble.left.fill"
        case .highlight: return "sparkles.tv.fill"
        case .wedding: return "heart.circle.fill"
        case .preWedding: return "film.stack.fill"
        }
    }
}

enum PresetFilter: String, CaseIterable, Identifiable {
    case all = "all"
    case vlog = "vlog"
    case highlight = "highlight"
    case wedding = "wedding"

    var id: String { rawValue }

    var title: String {
        switch self {
        case .all: return "전체"
        case .vlog: return "브이로그만"
        case .highlight: return "하이라이트만"
        case .wedding: return "웨딩·식전만"
        }
    }
}

struct PresetWorkspaceStatus: Hashable {
    let preset: PresetKind
    let hasContext: Bool
    let draftEdlURL: URL?
    let draftCutCount: Int
    let currentBgm: String?
    let fcpProjectXMLs: [URL]
    let fcpLockedEdlURL: URL?
    let fcpDiffSummaryURL: URL?
    let storyboards: [StoryboardItem]
    let builds: [BuildOutputItem]

    var hasDraft: Bool { draftEdlURL != nil }
    var hasFcpExport: Bool { !fcpProjectXMLs.isEmpty }
    var hasFcpImported: Bool { fcpLockedEdlURL != nil }
    var hasRenderedVideo: Bool { !builds.isEmpty }

    var statusSummary: String {
        if let latest = builds.first, latest.isMasterBuild {
            return "최종 완성본 완료"
        } else if hasRenderedVideo {
            return "미리보기 영상 완료"
        } else if hasFcpImported {
            return "파컷 수정본 반영됨"
        } else if hasFcpExport {
            return "파컷 편집 파일 준비됨"
        } else if hasDraft {
            return "1차 초안 준비됨 (\(draftCutCount)컷)"
        } else if hasContext {
            return "컨텍스트 준비됨"
        } else {
            return "아직 시작 안 함"
        }
    }
}

enum CleanTarget: String, Identifiable {
    case proxies = "proxies"
    case cache = "cache"
    case media = "media"
    case all = "all"

    var id: String { rawValue }

    var title: String {
        switch self {
        case .proxies: return "이전 프록시(proxies/)만 비우기"
        case .cache: return "렌더·분석 캐시(cache/)만 비우기"
        case .media: return "로컬 원본 복사본(media/)만 비우기"
        case .all: return "임시 파일 3가지 한꺼번에 비우기"
        }
    }

    func alertTitle(projectName: String) -> String {
        switch self {
        case .proxies: return "[\(projectName)] 이전 프록시(proxies/)만 지울까요?"
        case .cache: return "[\(projectName)] 렌더·분석 캐시(cache/)만 지울까요?"
        case .media: return "[\(projectName)] 로컬 원본 복사본(media/)을 지울까요?"
        case .all: return "[\(projectName)] 모든 임시 파일(원본 복사본·프록시·캐시)을 지울까요?"
        }
    }

    func alertMessage(bytes: Int64) -> String {
        let sizeStr = formatBytes(bytes)
        let safeFooter = "\n\n🔒 안심하세요: Final Cut 편집 기록(fcp/), 컷 구성표(edl_*.json), 대본(transcripts/), 취향_프로필.md는 절대 지워지지 않고 영구 보존됩니다."
        switch self {
        case .proxies:
            return """
            삭제 용량: \(sizeStr) (workspace/프로젝트/proxies/)

            • 무엇인가요? 예전 방식에서 파이널컷 편집용으로 만들었던 저화질 사본입니다.
            • 지우면 어떻게 되나요? 이제 원본 직접 연결 방식(P-03)을 쓰므로, 지워도 재편집이나 최종 렌더에 아무런 지장이 없습니다.\(safeFooter)
            """
        case .cache:
            return """
            삭제 용량: \(sizeStr) (workspace/프로젝트/cache/)

            • 무엇인가요? 컷별 임시 렌더 조각 및 LUT 캐시 파일입니다.
            • 지우면 어떻게 되나요? 지워도 언제든 다시 편집·렌더할 수 있습니다. 단지 다음번 다시 렌더할 때 변경된 컷들의 캐시를 새로 만들면서 시간이 조금 더 걸릴 뿐입니다.\(safeFooter)
            """
        case .media:
            return """
            삭제 용량: \(sizeStr) (media/프로젝트/)

            • 무엇인가요? 빠른 작업을 위해 외장하드에서 맥 내부로 복사해 둔 촬영 원본 영상입니다.
            • ⚠️ 지우면 어떻게 되나요? 영상 완성 후 맥 용량을 확보할 때 지우세요. 지운 뒤에 이 프로젝트를 다시 파이널컷에서 열거나 재렌더하려면 원본이 담긴 외장하드를 맥에 연결해야 합니다.\(safeFooter)
            """
        case .all:
            return """
            총 삭제 용량: \(sizeStr)
            - 로컬 원본 복사본 (media/)
            - 렌더·분석 캐시 (cache/)
            - 이전 프록시 (proxies/)

            • ⚠️ 주의: 로컬 원본 복사본(media/)까지 함께 지워지므로, 촬영 원본이 외장하드에 안전하게 보관되어 있는지 먼저 확인하세요!\(safeFooter)
            """
        }
    }
}

struct CleanConfirmationRequest: Identifiable {
    var id: String { "\(project.name)-\(target.rawValue)" }
    let project: ProjectInfo
    let target: CleanTarget
    let bytes: Int64
}

enum SubtitleMode: String, CaseIterable, Identifiable {
    case burn = "burn"
    case embed = "embed"
    case none = "none"

    var id: String { rawValue }

    var title: String {
        switch self {
        case .burn: return "영상에 자막 굽기 (권장)"
        case .embed: return "자막 트랙만 넣기"
        case .none: return "자막 넣지 않음"
        }
    }
}

enum MasterHeight: String, CaseIterable, Identifiable {
    case p1440 = "1440"
    case p1080 = "1080"
    case p2160 = "2160"

    var id: String { rawValue }

    var title: String {
        switch self {
        case .p1440: return "1440p QHD (보관·유튜브 권장)"
        case .p1080: return "1080p FHD (빠른 렌더)"
        case .p2160: return "2160p 4K (원본 최고 화질)"
        }
    }
}

enum ProjectStage: String {
    case scanned = "1단계: 원본 분석됨"
    case drafted = "2단계: 초안 준비됨"
    case fcpImported = "3단계: 파컷 수정 반영됨"
    case rendered = "4단계: 완성본 렌더 완료"
    case cleaned = "정리 완료 (기록 보존)"
}

struct BuildOutputItem: Identifiable, Hashable {
    let id: String
    let presetKind: PresetKind
    let versionName: String
    let directoryURL: URL
    let modifiedDate: Date
    let videos: [URL]
    let fcpxmlURL: URL?
    let cutListURL: URL?
    let srtURL: URL?
    let totalBytes: Int64
    let isExternalDrive: Bool

    var isMasterBuild: Bool {
        videos.contains { $0.lastPathComponent.contains("master") || $0.lastPathComponent.contains("공유용") }
    }

    /// 암호 같은 v3_1029_01 대신 사람이 바로 읽을 수 있는 직관적인 한글 제목
    var humanReadableTitle: String {
        let kindStr = isMasterBuild ? "최종 완성본 (마스터·공유용)" : "1차 미리보기 영상 (리뷰본)"
        return "\(presetKind.emojiTitle) — \(kindStr)"
    }

    var dateString: String {
        let df = DateFormatter()
        df.dateFormat = "yyyy년 MM월 dd일 HH:mm"
        return df.string(from: modifiedDate)
    }

    var storageLocationLabel: String {
        isExternalDrive ? "외장하드 보관본" : "맥 내부 (output/)"
    }
}

struct DocItem: Identifiable, Hashable {
    let id: String
    let title: String
    let category: String
    let url: URL
}

enum StoryboardChangeKind: String {
    case unchanged = "기존"
    case newlyCreated = "NEW 새로 생성"
    case modified = "UPDATED 수정됨"
}

struct StoryboardItem: Identifiable, Hashable {
    var id: String { url.path }
    let name: String
    let url: URL
    let modifiedDate: Date
    let fileSize: Int64
    let changeKind: StoryboardChangeKind
}

struct ProjectGroupsFile: Codable {
    var groups: [String]
    var projectToGroup: [String: String]
}

struct StoryboardSnapshotFile: Codable {
    struct Entry: Codable {
        let size: Int64
        let mtime: Double
    }
    var entries: [String: Entry]
    var savedAt: String
}

struct StoryboardNotesFile: Codable {
    var sheetNotes: [String: String]
    var generalNote: String
}

struct ProjectInfo: Identifiable, Hashable {
    var id: String { name }
    let name: String
    let workspaceURL: URL
    let clipCount: Int
    let geminiAnalyzedCount: Int
    let stage: ProjectStage
    let presetsUsed: Set<PresetKind>
    let presetStates: [PresetKind: PresetWorkspaceStatus]
    let hasLocalMedia: Bool
    let isSourceAccessible: Bool
    let currentSourcePath: String
    let externalOutputPath: String?
    let cleanableMediaBytes: Int64
    let cleanableProxiesBytes: Int64
    let cleanableCacheBytes: Int64
    let preservedBytes: Int64
    let builds: [BuildOutputItem]
    let storyboards: [StoryboardItem]
    let lastAiMessage: String?

    var totalCleanableBytes: Int64 {
        cleanableMediaBytes + cleanableProxiesBytes + cleanableCacheBytes
    }

    var changedStoryboardCount: Int {
        storyboards.filter { $0.changeKind != .unchanged }.count
    }

    func status(for preset: PresetKind) -> PresetWorkspaceStatus {
        if let st = presetStates[preset] {
            return st
        }
        return PresetWorkspaceStatus(
            preset: preset,
            hasContext: false,
            draftEdlURL: nil,
            draftCutCount: 0,
            currentBgm: nil,
            fcpProjectXMLs: [],
            fcpLockedEdlURL: nil,
            fcpDiffSummaryURL: nil,
            storyboards: [],
            builds: []
        )
    }

    func matches(filter: PresetFilter) -> Bool {
        switch filter {
        case .all:
            return true
        case .vlog:
            return presetsUsed.contains(.vlog)
        case .highlight:
            return presetsUsed.contains(.highlight)
        case .wedding:
            return presetsUsed.contains(.wedding) || presetsUsed.contains(.preWedding)
        }
    }
}

func formatBytes(_ bytes: Int64) -> String {
    if bytes <= 0 { return "0 MB" }
    let gb = Double(bytes) / (1024.0 * 1024.0 * 1024.0)
    if gb >= 1.0 {
        return String(format: "%.2f GB", gb)
    }
    let mb = Double(bytes) / (1024.0 * 1024.0)
    if mb >= 1.0 {
        return String(format: "%.1f MB", mb)
    }
    let kb = Double(bytes) / 1024.0
    return String(format: "%.0f KB", kb)
}

struct BgmTrackItem: Identifiable, Hashable {
    var id: String { relativePath }
    let relativePath: String
    let title: String
    let folder: String
    let mood: String
    let bpm: Int
    let durationSec: Int
    let hasVocal: Bool?
    let fileURL: URL

    var moodKorean: String {
        switch mood.lowercased() {
        case "emotional": return "감성·잔잔 (emotional)"
        case "chill": return "편안·일상 (chill)"
        case "upbeat": return "신남·경쾌 (upbeat)"
        case "funny": return "귀여움·유쾌 (funny)"
        case "cinematic": return "영화 같은 (cinematic)"
        case "epic": return "웅장·하이라이트 (epic)"
        default: return mood
        }
    }

    var vocalLabel: String {
        if let v = hasVocal {
            return v ? "🎤 보컬 있음" : "🎹 연주곡(보컬 없음)"
        }
        return "🎵 보컬 미상"
    }

    var durationString: String {
        let m = durationSec / 60
        let s = durationSec % 60
        return String(format: "%d:%02d", m, s)
    }
}
