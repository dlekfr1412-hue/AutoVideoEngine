import SwiftUI
import AVKit
import AppKit
import UniformTypeIdentifiers

struct MainView: View {
    @EnvironmentObject var store: ProjectStore
    @EnvironmentObject var runner: PipelineRunner

    @State private var selectedTab: Int = 0
    @State private var showNewProjectSheet: Bool = false
    @State private var showCopyrightAlert: Bool = false
    @State private var quickDocItem: DocItem? = nil
    @State private var quickStoryboardSheet: Bool = false

    var body: some View {
        NavigationSplitView {
            SidebarView(showNewProjectSheet: $showNewProjectSheet, showCopyrightAlert: $showCopyrightAlert)
                .navigationSplitViewColumnWidth(min: 280, ideal: 310, max: 370)
        } detail: {
            VStack(spacing: 0) {
                TopHeaderBar(
                    selectedTab: $selectedTab,
                    showNewProjectSheet: $showNewProjectSheet,
                    showCopyrightAlert: $showCopyrightAlert
                )
                Divider()

                Group {
                    switch selectedTab {
                    case 0:
                        WorkflowTabView(
                            selectedTab: $selectedTab,
                            showNewProjectSheet: $showNewProjectSheet,
                            quickDocItem: $quickDocItem,
                            quickStoryboardSheet: $quickStoryboardSheet
                        )
                    case 1:
                        HistoryTabView()
                    case 2:
                        TasteTabView()
                    case 3:
                        CleanupTabView()
                    default:
                        WorkflowTabView(
                            selectedTab: $selectedTab,
                            showNewProjectSheet: $showNewProjectSheet,
                            quickDocItem: $quickDocItem,
                            quickStoryboardSheet: $quickStoryboardSheet
                        )
                    }
                }
                .frame(maxWidth: .infinity, maxHeight: .infinity)

                Divider()
                LogDrawerView()
            }
        }
        .sheet(isPresented: $showNewProjectSheet) {
            NewProjectSheet()
                .environmentObject(store)
                .environmentObject(runner)
        }
        .sheet(item: $quickDocItem) { doc in
            QuickDocModalView(doc: doc)
                .environmentObject(store)
        }
        .sheet(isPresented: $quickStoryboardSheet) {
            if let proj = store.selectedProject {
                VStack(spacing: 0) {
                    HStack {
                        Text("[\(proj.name) — \(store.selectedPreset.title)] 스토리보드 크게 보기 & 수정 메모")
                            .font(.title3.weight(.bold))
                        Spacer()
                        Button("창 닫기 (ESC)") {
                            quickStoryboardSheet = false
                        }
                        .buttonStyle(.borderedProminent)
                        .keyboardShortcut(.cancelAction)
                    }
                    .padding(14)
                    Divider()
                    StoryboardGalleryView(project: proj, initialPreset: store.selectedPreset)
                        .environmentObject(store)
                        .environmentObject(runner)
                }
                .frame(minWidth: 1320, idealWidth: 1420, minHeight: 820, idealHeight: 880)
            }
        }
        .alert("AutoVideoEngine 저작권 및 라이선스 정보", isPresented: $showCopyrightAlert) {
            Button("확인", role: .cancel) {}
        } message: {
            Text("""
            AutoVideoEngine — 개인 맞춤형 자동 영상 편집 스튜디오

            저작권자: 이주승 (Juseung Lee)
            \(COPYRIGHT_NOTICE)

            본 소프트웨어와 포함된 편집 파이프라인, 취향 프로필 구조 및 자동화 워크플로우의 모든 권리는 이주승에게 있습니다.
            """)
        }
    }
}

struct QuickDocModalView: View {
    @EnvironmentObject var store: ProjectStore
    @Environment(\.dismiss) var dismiss
    let doc: DocItem
    @State private var text: String = "불러오는 중…"

    var body: some View {
        VStack(spacing: 0) {
            HStack {
                VStack(alignment: .leading, spacing: 2) {
                    Text(doc.title)
                        .font(.title3.weight(.bold))
                    Text(doc.url.path)
                        .font(.caption)
                        .foregroundStyle(.secondary)
                }
                Spacer()
                Button("닫기") {
                    dismiss()
                }
                .buttonStyle(.borderedProminent)
            }
            .padding(14)
            Divider()
            FastReadOnlyTextView(text: text)
                .frame(maxWidth: .infinity, maxHeight: .infinity)
        }
        .frame(minWidth: 860, minHeight: 620)
        .onAppear {
            store.loadDocumentText(url: doc.url) { loaded in
                text = loaded
            }
        }
    }
}

// MARK: - Sidebar

struct SidebarView: View {
    @EnvironmentObject var store: ProjectStore
    @EnvironmentObject var runner: PipelineRunner
    @Binding var showNewProjectSheet: Bool
    @Binding var showCopyrightAlert: Bool

    @State private var showNewGroupPopover: Bool = false
    @State private var newGroupName: String = ""
    @State private var collapsedGroups: Set<String> = []

    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            HStack(alignment: .top) {
                VStack(alignment: .leading, spacing: 3) {
                    HStack(spacing: 6) {
                        Image(systemName: "sparkles.tv.fill")
                            .foregroundStyle(Color.accentColor)
                        Text("AutoVideoEngine")
                            .font(.headline.weight(.bold))
                    }
                    Text("개인 맞춤형 자동 편집 스튜디오")
                        .font(.caption)
                        .foregroundStyle(.secondary)
                    Text("© 저작권자: 이주승")
                        .font(.caption2.weight(.semibold))
                        .foregroundStyle(Color.accentColor)
                }
                Spacer()
                Button {
                    store.reloadAll()
                } label: {
                    Image(systemName: "arrow.clockwise")
                }
                .help("프로젝트 목록 새로고침 (⌘R)")
            }
            .padding(14)

            Button {
                showNewProjectSheet = true
            } label: {
                Label("새 촬영 폴더 가져와서 시작…", systemImage: "plus.circle.fill")
                    .frame(maxWidth: .infinity)
                    .padding(.vertical, 5)
            }
            .buttonStyle(.borderedProminent)
            .padding(.horizontal, 14)
            .padding(.bottom, 10)

            Divider()

            VStack(alignment: .leading, spacing: 6) {
                HStack {
                    Text("장르별 필터")
                        .font(.caption2.weight(.semibold))
                        .foregroundStyle(.secondary)
                    Spacer()
                    Button {
                        showNewGroupPopover = true
                    } label: {
                        Label("새 그룹 만들기", systemImage: "folder.badge.plus")
                            .font(.caption2.weight(.semibold))
                    }
                    .buttonStyle(.borderless)
                    .popover(isPresented: $showNewGroupPopover) {
                        VStack(alignment: .leading, spacing: 10) {
                            Text("새 그룹(폴더) 만들기")
                                .font(.headline)
                            TextField("그룹 이름 (예: 가족 여행, 웨딩)", text: $newGroupName)
                                .textFieldStyle(.roundedBorder)
                                .frame(width: 210)
                            HStack {
                                Spacer()
                                Button("취소") {
                                    showNewGroupPopover = false
                                }
                                Button("추가") {
                                    store.createGroup(newGroupName)
                                    newGroupName = ""
                                    showNewGroupPopover = false
                                }
                                .buttonStyle(.borderedProminent)
                            }
                        }
                        .padding(12)
                    }
                }

                HStack(spacing: 4) {
                    ForEach(PresetFilter.allCases) { pf in
                        let isSelected = (store.presetFilter == pf)
                        Button {
                            store.presetFilter = pf
                        } label: {
                            Text(pf.title)
                                .font(.caption2.weight(isSelected ? .bold : .medium))
                                .padding(.horizontal, 7)
                                .padding(.vertical, 4)
                                .frame(maxWidth: .infinity)
                                .background(
                                    RoundedRectangle(cornerRadius: 6)
                                        .fill(isSelected ? Color.accentColor : Color.secondary.opacity(0.12))
                                )
                                .foregroundStyle(isSelected ? Color.white : Color.primary)
                        }
                        .buttonStyle(.plain)
                    }
                }
            }
            .padding(.horizontal, 12)
            .padding(.vertical, 8)

            Divider()

            ScrollView {
                LazyVStack(alignment: .leading, spacing: 10) {
                    ForEach(store.groupsConfig.groups, id: \.self) { groupName in
                        let groupProjects = store.filteredProjects.filter { store.groupName(for: $0.name) == groupName }
                        VStack(alignment: .leading, spacing: 6) {
                            HStack(spacing: 6) {
                                Button {
                                    if collapsedGroups.contains(groupName) {
                                        collapsedGroups.remove(groupName)
                                    } else {
                                        collapsedGroups.insert(groupName)
                                    }
                                } label: {
                                    HStack(spacing: 5) {
                                        Image(systemName: collapsedGroups.contains(groupName) ? "chevron.right" : "chevron.down")
                                            .font(.caption2.weight(.bold))
                                        Image(systemName: "folder.fill")
                                            .foregroundStyle(Color.accentColor)
                                            .font(.caption)
                                        Text("\(groupName) (\(groupProjects.count))")
                                            .font(.caption.weight(.bold))
                                            .foregroundStyle(Color.primary)
                                    }
                                }
                                .buttonStyle(.plain)

                                Spacer()

                                if store.groupsConfig.groups.count > 1 && groupName != "기본 프로젝트" {
                                    Button {
                                        store.deleteGroup(groupName)
                                    } label: {
                                        Image(systemName: "xmark.circle")
                                            .font(.caption2)
                                            .foregroundStyle(.secondary)
                                    }
                                    .buttonStyle(.plain)
                                    .help("이 그룹 삭제")
                                }
                            }
                            .padding(.horizontal, 6)

                            if !collapsedGroups.contains(groupName) {
                                if groupProjects.isEmpty {
                                    Text("이 그룹에 프로젝트가 없습니다.")
                                        .font(.caption2)
                                        .foregroundStyle(.secondary)
                                        .padding(.leading, 22)
                                        .padding(.vertical, 2)
                                } else {
                                    ForEach(groupProjects) { proj in
                                        ProjectCardRow(
                                            project: proj,
                                            isSelected: store.selectedProject?.name == proj.name
                                        )
                                    }
                                }
                            }
                        }
                        .padding(.vertical, 2)
                    }
                }
                .padding(10)
            }

            Divider()

            HStack(spacing: 8) {
                Button {
                    NSWorkspace.shared.open(store.rootURL)
                } label: {
                    Label("전체 폴더", systemImage: "folder")
                        .font(.caption)
                }
                Spacer()
                Button {
                    NSWorkspace.shared.open(store.rootURL.appendingPathComponent("output"))
                } label: {
                    Label("완성본 폴더", systemImage: "film")
                        .font(.caption)
                }
                Spacer()
                Button {
                    showCopyrightAlert = true
                } label: {
                    Label("저작권", systemImage: "c.circle")
                        .font(.caption)
                }
            }
            .buttonStyle(.borderless)
            .padding(10)
        }
        .background(Color(NSColor.controlBackgroundColor))
    }
}

struct ProjectCardRow: View {
    @EnvironmentObject var store: ProjectStore
    let project: ProjectInfo
    let isSelected: Bool

    var stageColor: Color {
        switch project.stage {
        case .scanned: return .blue
        case .drafted: return .orange
        case .fcpImported: return .purple
        case .rendered: return .green
        case .cleaned: return .gray
        }
    }

    var body: some View {
        Button {
            store.selectedProjectName = project.name
        } label: {
            VStack(alignment: .leading, spacing: 6) {
                HStack(spacing: 6) {
                    Circle()
                        .fill(isSelected ? Color.accentColor : stageColor)
                        .frame(width: 8, height: 8)

                    Text(project.name)
                        .font(.subheadline.weight(.bold))
                        .foregroundStyle(Color.primary)
                        .lineLimit(1)

                    Spacer()

                    if project.clipCount > 0 {
                        Text("\(project.clipCount)클립")
                            .font(.caption2.weight(.semibold))
                            .foregroundStyle(Color.primary.opacity(0.75))
                    }

                    Menu {
                        Text("다른 그룹으로 이동")
                        ForEach(store.groupsConfig.groups, id: \.self) { g in
                            Button {
                                store.moveProject(project.name, toGroup: g)
                            } label: {
                                HStack {
                                    Text(g)
                                    if store.groupName(for: project.name) == g {
                                        Image(systemName: "checkmark")
                                    }
                                }
                            }
                        }
                    } label: {
                        Image(systemName: "folder.badge.gearshape")
                            .font(.caption)
                            .foregroundStyle(Color.primary.opacity(0.7))
                    }
                    .menuStyle(.borderlessButton)
                    .frame(width: 20)
                    .help("프로젝트 그룹 이동")
                }

                HStack(spacing: 5) {
                    ForEach(Array(project.presetsUsed).sorted(by: { $0.rawValue < $1.rawValue })) { pk in
                        Button {
                            store.selectedProjectName = project.name
                            store.selectedPreset = pk
                        } label: {
                            Text(pk.shortBadge)
                                .font(.system(size: 10, weight: .bold))
                                .padding(.horizontal, 6)
                                .padding(.vertical, 2)
                                .background(
                                    (isSelected && store.selectedPreset == pk)
                                    ? Color.accentColor
                                    : Color.primary.opacity(0.1)
                                )
                                .foregroundStyle(
                                    (isSelected && store.selectedPreset == pk)
                                    ? Color.white
                                    : Color.primary
                                )
                                .clipShape(RoundedRectangle(cornerRadius: 4))
                        }
                        .buttonStyle(.plain)
                    }

                    Spacer()

                    if !project.isSourceAccessible && project.clipCount > 0 {
                        Text("외장하드 미연결")
                            .font(.caption2.weight(.bold))
                            .foregroundStyle(.orange)
                    } else if project.totalCleanableBytes > 0 {
                        Text("임시 \(formatBytes(project.totalCleanableBytes))")
                            .font(.caption2.weight(.medium))
                            .foregroundStyle(Color.primary.opacity(0.75))
                    } else {
                        Text("정리됨")
                            .font(.caption2)
                            .foregroundStyle(Color.secondary)
                    }
                }
            }
            .padding(10)
            .background(
                RoundedRectangle(cornerRadius: 9)
                    .fill(isSelected ? Color.accentColor.opacity(0.16) : Color(NSColor.windowBackgroundColor))
            )
            .overlay(
                RoundedRectangle(cornerRadius: 9)
                    .stroke(isSelected ? Color.accentColor : Color.primary.opacity(0.1), lineWidth: isSelected ? 2.0 : 1.0)
            )
        }
        .buttonStyle(.plain)
        .contextMenu {
            Text("그룹 이동")
            ForEach(store.groupsConfig.groups, id: \.self) { g in
                Button("'\(g)' 그룹으로 옮기기") {
                    store.moveProject(project.name, toGroup: g)
                }
            }
            Divider()
            Button("Finder에서 프로젝트 폴더 열기") {
                NSWorkspace.shared.open(project.workspaceURL)
            }
        }
    }
}

// MARK: - Top Header Bar

struct TopHeaderBar: View {
    @EnvironmentObject var store: ProjectStore
    @EnvironmentObject var runner: PipelineRunner
    @Binding var selectedTab: Int
    @Binding var showNewProjectSheet: Bool
    @Binding var showCopyrightAlert: Bool

    var body: some View {
        HStack(spacing: 14) {
            if let proj = store.selectedProject {
                let st = proj.status(for: store.selectedPreset)
                VStack(alignment: .leading, spacing: 3) {
                    HStack(spacing: 8) {
                        Text(proj.name)
                            .font(.title3.weight(.bold))
                            .foregroundStyle(Color.primary)
                        Text("\(store.selectedPreset.shortBadge) — \(st.statusSummary)")
                            .font(.caption.weight(.bold))
                            .padding(.horizontal, 9)
                            .padding(.vertical, 3)
                            .background(Color.accentColor.opacity(0.16))
                            .foregroundStyle(Color.accentColor)
                            .clipShape(Capsule())
                        if !proj.isSourceAccessible && proj.clipCount > 0 {
                            Text("원본 외장하드 미연결 (재렌더 시 연결 필요)")
                                .font(.caption2.weight(.bold))
                                .padding(.horizontal, 8)
                                .padding(.vertical, 3)
                                .background(Color.orange.opacity(0.2))
                                .foregroundStyle(Color.orange)
                                .clipShape(Capsule())
                        }
                    }
                    Text("원본 클립 \(proj.clipCount)개 · 완성된 영상 \(proj.builds.count)개 · 임시 용량 \(formatBytes(proj.totalCleanableBytes))  |  \(COPYRIGHT_SHORT)")
                        .font(.caption)
                        .foregroundStyle(.secondary)
                }
            } else {
                Text("프로젝트를 선택하세요")
                    .font(.title3.weight(.bold))
            }

            Spacer()

            Picker("", selection: $selectedTab) {
                Label("영상 편집 작업실", systemImage: "wand.and.stars").tag(0)
                Label("완성본·미리보기 보관함", systemImage: "play.tv.fill").tag(1)
                Label("취향 프로필·단어장", systemImage: "heart.text.square").tag(2)
                Label("용량 정리·외장하드 연결", systemImage: "externaldrive.badge.checkmark").tag(3)
            }
            .pickerStyle(.segmented)
            .frame(maxWidth: 620)
        }
        .padding(.horizontal, 18)
        .padding(.vertical, 12)
    }
}

// MARK: - Tab 1: Intuitive End-to-End Preset Studio (No useless .md files!)

struct WorkflowTabView: View {
    @EnvironmentObject var store: ProjectStore
    @EnvironmentObject var runner: PipelineRunner
    @Binding var selectedTab: Int
    @Binding var showNewProjectSheet: Bool
    @Binding var quickDocItem: DocItem?
    @Binding var quickStoryboardSheet: Bool

    @State private var claudeNote: String = ""
    @State private var colorRefPath: String = ""
    @State private var selectedMasterHeight: MasterHeight = .p1440
    @State private var selectedSubs: SubtitleMode = .burn
    @State private var windAuto: Bool = true
    @State private var useFcpLockedIfAvailable: Bool = true
    @State private var showGeminiKeySheet: Bool = false
    @State private var geminiKeyInput: String = ""
    @State private var showBgmPickerSheet: Bool = false
    @State private var selectedBgmPath: String = ""
    @State private var aiReplyInput: String = ""

    var body: some View {
        ScrollView {
            if let proj = store.selectedProject {
                let preset = store.selectedPreset
                let st = proj.status(for: preset)

                VStack(alignment: .leading, spacing: 16) {
                    // 1. TOP PRESET SWITCHER
                    VStack(alignment: .leading, spacing: 8) {
                        HStack {
                            Text("어떤 영상을 편집할까요? (누르면 아래 화면이 해당 영상의 작업 상태로 바뀝니다)")
                                .font(.subheadline.weight(.bold))
                            Spacer()
                            Button {
                                selectedTab = 1
                            } label: {
                                Label("만들어진 영상 보관함 바로가기 (\(proj.builds.count)개)", systemImage: "play.tv")
                                    .font(.caption.weight(.semibold))
                            }
                        }

                        HStack(spacing: 10) {
                            ForEach(PresetKind.allCases) { pk in
                                let pkStatus = proj.status(for: pk)
                                let isChosen = (preset == pk)
                                Button {
                                    store.selectedPreset = pk
                                } label: {
                                    VStack(alignment: .leading, spacing: 5) {
                                        HStack {
                                            Image(systemName: pk.icon)
                                                .foregroundStyle(isChosen ? Color.accentColor : Color.primary)
                                            Text(pk.title)
                                                .font(.subheadline.weight(.bold))
                                                .foregroundStyle(Color.primary)
                                            Spacer()
                                            if isChosen {
                                                Image(systemName: "checkmark.circle.fill")
                                                    .foregroundStyle(Color.accentColor)
                                            }
                                        }

                                        HStack(spacing: 5) {
                                            Circle()
                                                .fill(pkStatus.hasDraft || pkStatus.hasFcpExport || pkStatus.hasRenderedVideo ? Color.green : Color.secondary)
                                                .frame(width: 7, height: 7)
                                            Text(pkStatus.statusSummary)
                                                .font(.caption.weight(.semibold))
                                                .foregroundStyle(pkStatus.hasDraft || pkStatus.hasFcpExport || pkStatus.hasRenderedVideo ? Color.primary : Color.secondary)
                                        }

                                        Text(pk.subtitle)
                                            .font(.caption2)
                                            .foregroundStyle(Color.secondary)
                                            .lineLimit(1)
                                    }
                                    .padding(11)
                                    .frame(maxWidth: .infinity, alignment: .leading)
                                    .background(
                                        RoundedRectangle(cornerRadius: 10)
                                            .fill(isChosen ? Color.accentColor.opacity(0.16) : Color(NSColor.controlBackgroundColor))
                                    )
                                    .overlay(
                                        RoundedRectangle(cornerRadius: 10)
                                            .stroke(isChosen ? Color.accentColor : Color.primary.opacity(0.1), lineWidth: isChosen ? 2.5 : 1.0)
                                    )
                                }
                                .buttonStyle(.plain)
                            }
                        }
                    }

                    // 2. VISUAL FLOW PROGRESS BANNER
                    FlowProgressBanner(clipCount: proj.clipCount, status: st)

                    // 3. STEP 1: ORIGINAL SCAN STATUS + GEMINI VISION UPGRADE
                    GroupBox {
                        VStack(alignment: .leading, spacing: 10) {
                            HStack(spacing: 14) {
                                Image(systemName: proj.clipCount > 0 ? "checkmark.circle.fill" : "1.circle.fill")
                                    .font(.title2)
                                    .foregroundStyle(proj.clipCount > 0 ? Color.green : Color.accentColor)

                                VStack(alignment: .leading, spacing: 3) {
                                    Text("1단계: 촬영 원본 분석 — \(proj.clipCount > 0 ? "완료됨 (\(proj.clipCount)개 클립 준비 완료)" : "분석 필요")")
                                        .font(.headline)
                                    Text(proj.clipCount > 0
                                         ? "로컬 AI(음성인식·웃는 표정/눈뜸 감지·웃음소리 분류) 데이터가 준비되어 있습니다. 다른 종류의 영상을 만들 때 다시 스캔할 필요가 없습니다."
                                         : "원본 영상 폴더를 가져와서 분석을 시작하세요.")
                                        .font(.caption)
                                        .foregroundStyle(.secondary)
                                }

                                Spacer()

                                if !proj.storyboards.isEmpty {
                                    Button {
                                        quickStoryboardSheet = true
                                    } label: {
                                        Label("전체 촬영 장면시트 크게 보기 (\(proj.storyboards.count)장)", systemImage: "photo.on.rectangle.angled")
                                    }
                                    .buttonStyle(.bordered)
                                }

                                if !st.hasContext && proj.clipCount > 0 {
                                    Button {
                                        runner.runPython(
                                            rootURL: store.rootURL,
                                            title: "[\(proj.name)] \(preset.shortBadge)용 컨텍스트 준비",
                                            args: ["2_extract_context.py", "--preset", preset.rawValue, "--project", proj.name]
                                        ) { _ in store.reloadAll() }
                                    } label: {
                                        Label("\(preset.shortBadge)용 데이터 준비", systemImage: "bolt.fill")
                                    }
                                    .buttonStyle(.borderedProminent)
                                    .disabled(runner.isRunning)
                                }
                            }

                            Divider()

                            // Gemini 2.5 Flash 시각·표정 분석 연동 바
                            HStack(spacing: 12) {
                                Image(systemName: "sparkles.tv.fill")
                                    .font(.title3)
                                    .foregroundStyle(proj.geminiAnalyzedCount > 0 ? Color.purple : Color.blue)

                                VStack(alignment: .leading, spacing: 2) {
                                    HStack(spacing: 8) {
                                        Text("Gemini 2.5 Flash 장면·표정 정밀 분석")
                                            .font(.subheadline.weight(.bold))
                                        Text(store.hasGeminiKey ? "API 키 연결됨" : "무료 API 키 필요")
                                            .font(.caption2.weight(.semibold))
                                            .padding(.horizontal, 6)
                                            .padding(.vertical, 2)
                                            .background(Capsule().fill(store.hasGeminiKey ? Color.green.opacity(0.18) : Color.orange.opacity(0.18)))
                                            .foregroundStyle(store.hasGeminiKey ? Color.green : Color.orange)

                                        if proj.geminiAnalyzedCount > 0 {
                                            Text("완료 (\(proj.geminiAnalyzedCount)/\(proj.clipCount) 클립 · Claude 크레딧 75% 절감 적용됨)")
                                                .font(.caption2.weight(.bold))
                                                .padding(.horizontal, 6)
                                                .padding(.vertical, 2)
                                                .background(Capsule().fill(Color.purple.opacity(0.15)))
                                                .foregroundStyle(Color.purple)
                                        }
                                    }
                                    Text("각 클립의 장면 내용·웃는 표정·하이라이트 별점(★1~5)을 미리 요약해 2단계 컷 선택 퀄리티를 높이고 Claude 이미지 토큰 소모를 대폭 줄입니다.")
                                        .font(.caption)
                                        .foregroundStyle(.secondary)
                                }

                                Spacer()

                                Button {
                                    geminiKeyInput = ""
                                    showGeminiKeySheet = true
                                } label: {
                                    Label(store.hasGeminiKey ? "API 키 변경" : "🔑 Gemini 무료 API 키 등록", systemImage: "key.fill")
                                }
                                .buttonStyle(.bordered)

                                if store.hasGeminiKey && proj.clipCount > 0 {
                                    Button {
                                        runner.runPython(
                                            rootURL: store.rootURL,
                                            title: "[\(proj.name)] Gemini 2.5 Flash 장면·표정 정밀 분석",
                                            args: ["gemini_vision.py", "--project", proj.name, "--preset", preset.rawValue]
                                        ) { _ in store.reloadAll() }
                                    } label: {
                                        Label(
                                            proj.geminiAnalyzedCount >= proj.clipCount ? "Gemini 분석 완료됨 (다시 실행)" : "✨ Gemini 장면 분석 실행",
                                            systemImage: "sparkles"
                                        )
                                    }
                                    .buttonStyle(.borderedProminent)
                                    .tint(.purple)
                                    .disabled(runner.isRunning)
                                }
                            }
                            .padding(8)
                            .background(RoundedRectangle(cornerRadius: 8).fill(Color.purple.opacity(0.06)))
                        }
                        .padding(8)
                    }

                    // 4. STEP 2: AI 1ST DRAFT + STORYBOARD + OPEN IN FINAL CUT PRO (No useless .md buttons!)
                    GroupBox {
                        VStack(alignment: .leading, spacing: 14) {
                            HStack(alignment: .top) {
                                StepBadge(num: "2", isDone: st.hasDraft || st.hasFcpExport)
                                VStack(alignment: .leading, spacing: 3) {
                                    Text("2단계: [\(preset.title)] 1차 자동 편집 & Final Cut Pro에서 열기")
                                        .font(.headline)
                                    Text("취향_프로필.md 기준으로 AI가 1차 컷을 고르고 파이널컷 타임라인과 스토리보드(장면 미리보기)를 만듭니다.")
                                        .font(.caption)
                                        .foregroundStyle(.secondary)
                                }
                                Spacer()
                            }

                            if st.hasDraft || st.hasFcpExport || !st.storyboards.isEmpty {
                                VStack(alignment: .leading, spacing: 10) {
                                    Label("준비된 [\(preset.shortBadge)] 1차 편집 결과 (클릭하면 바로 열립니다)", systemImage: "checkmark.seal.fill")
                                        .font(.subheadline.weight(.bold))
                                        .foregroundStyle(Color.green)

                                    HStack(spacing: 12) {
                                        // 1) Final Cut Pro에서 바로 열기 (가장 중요한 버튼!)
                                        ForEach(st.fcpProjectXMLs, id: \.path) { xmlURL in
                                            Button {
                                                NSWorkspace.shared.open(xmlURL)
                                            } label: {
                                                Label("Final Cut Pro로 열기 (\(xmlURL.lastPathComponent))", systemImage: "movieclapper.fill")
                                                    .font(.subheadline.weight(.bold))
                                                    .padding(.vertical, 6)
                                                    .padding(.horizontal, 6)
                                            }
                                            .buttonStyle(.borderedProminent)
                                            .tint(.green)

                                            Button {
                                                NSWorkspace.shared.activateFileViewerSelecting([xmlURL])
                                            } label: {
                                                Label("파컷 파일 위치", systemImage: "folder")
                                                    .padding(.vertical, 5)
                                            }
                                            .buttonStyle(.bordered)
                                        }

                                        // 2) 스토리보드 크게 보기 (앱 내 대형 연속 뷰어!)
                                        if !st.storyboards.isEmpty {
                                            Button {
                                                quickStoryboardSheet = true
                                            } label: {
                                                Label("스토리보드 크게 보기 & 메모 (\(st.storyboards.count)장 연속 뷰어)", systemImage: "photo.stack.fill")
                                                    .padding(.vertical, 5)
                                            }
                                            .buttonStyle(.borderedProminent)
                                            .tint(.indigo)
                                        }
                                    }

                                    // 3) Claude / Antigravity / Gemini 어디서든 수정한 EDL을 즉시 빌드·미리보기 렌더링하는 원클릭 도구 바
                                    if st.draftEdlURL != nil {
                                        HStack(spacing: 10) {
                                            Button {
                                                let bgmToUse = !selectedBgmPath.isEmpty ? selectedBgmPath : (st.currentBgm ?? "")
                                                runner.runStep2InApp(
                                                    rootURL: store.rootURL,
                                                    project: proj.name,
                                                    preset: preset,
                                                    chosenBgm: bgmToUse,
                                                    buildOnly: true
                                                ) { _ in store.reloadAll() }
                                            } label: {
                                                Label("🔄 파컷 파일(.fcpxml) + 스토리보드 다시 빌드", systemImage: "arrow.triangle.2.circlepath")
                                            }
                                            .buttonStyle(.bordered)
                                            .disabled(runner.isRunning)

                                            Button {
                                                runner.runPython(
                                                    rootURL: store.rootURL,
                                                    title: "[\(proj.name)] \(preset.shortBadge) 1차 미리보기 영상(리뷰본) 렌더링",
                                                    args: ["auto_edit.py", "--project", proj.name, "--preset", preset.rawValue, "--order-ok", "--fps-ok"]
                                                ) { _ in store.reloadAll() }
                                            } label: {
                                                Label("▶️ 1차 미리보기 영상(리뷰본) 렌더링", systemImage: "play.rectangle.fill")
                                            }
                                            .buttonStyle(.borderedProminent)
                                            .tint(.blue)
                                            .disabled(runner.isRunning)

                                            Text("← Claude·Antigravity·Gemini 어디서 작업했든 여기서 바로 빌드·렌더링할 수 있습니다")
                                                .font(.caption2)
                                                .foregroundStyle(.secondary)
                                        }
                                        .padding(.top, 2)
                                    }
                                }
                                .padding(12)
                                .frame(maxWidth: .infinity, alignment: .leading)
                                .background(RoundedRectangle(cornerRadius: 9).fill(Color.green.opacity(0.09)))
                                .overlay(RoundedRectangle(cornerRadius: 9).stroke(Color.green.opacity(0.35), lineWidth: 1.5))
                            } else {
                                HStack {
                                    Image(systemName: "info.circle.fill")
                                        .foregroundStyle(.orange)
                                    Text("아직 [\(preset.title)] 1차 편집본이 없습니다. 아래 [Claude로 1차 편집 + 파컷 파일 만들기] 버튼을 눌러 시작하세요.")
                                        .font(.subheadline.weight(.medium))
                                }
                                .padding(10)
                                .frame(maxWidth: .infinity, alignment: .leading)
                                .background(RoundedRectangle(cornerRadius: 8).fill(Color.orange.opacity(0.1)))
                            }

                            // 🎵 배경음악(BGM) 직접 선택 및 미리듣기 바
                            HStack(spacing: 10) {
                                Image(systemName: "music.note.list")
                                    .foregroundStyle(Color.pink)

                                let activeBgm = !selectedBgmPath.isEmpty ? selectedBgmPath : (st.currentBgm ?? "")
                                VStack(alignment: .leading, spacing: 2) {
                                    HStack(spacing: 6) {
                                        Text("배경음악(BGM):")
                                            .font(.caption.weight(.bold))
                                        Text(activeBgm.isEmpty ? "🤖 AI 자동 선곡 (분위기·대사에 맞춰 추천)" : "🎵 \(activeBgm)")
                                            .font(.subheadline.weight(.semibold))
                                            .foregroundStyle(activeBgm.isEmpty ? Color.secondary : Color.pink)
                                            .lineLimit(1)
                                    }
                                    Text("내 라이브러리(\(store.bgmTracks.count)곡)에서 미리 들어보고 원하는 곡을 직접 고정할 수 있습니다.")
                                        .font(.caption2)
                                        .foregroundStyle(.secondary)
                                }

                                Spacer()

                                if !activeBgm.isEmpty {
                                    Button("자동 선곡으로 초기화") {
                                        selectedBgmPath = ""
                                        if st.hasDraft {
                                            runner.runStep2InApp(
                                                rootURL: store.rootURL,
                                                project: proj.name,
                                                preset: preset,
                                                chosenBgm: "",
                                                applyBgmOnly: true
                                            ) { _ in store.reloadAll() }
                                        }
                                    }
                                    .buttonStyle(.bordered)
                                    .controlSize(.small)
                                }

                                Button {
                                    showBgmPickerSheet = true
                                } label: {
                                    Label("🎵 BGM 들어보고 고르기 (\(store.bgmTracks.count)곡)…", systemImage: "headphones")
                                }
                                .buttonStyle(.bordered)
                            }
                            .padding(10)
                            .background(RoundedRectangle(cornerRadius: 8).fill(Color.pink.opacity(0.06)))
                            .overlay(RoundedRectangle(cornerRadius: 8).stroke(Color.pink.opacity(0.22), lineWidth: 1))

                            HStack(spacing: 10) {
                                TextField("원하는 편집 방향 메모 (예: 신나는 곡으로, 아기 웃는 장면 위주, 3분 이내)", text: $claudeNote)
                                    .textFieldStyle(.roundedBorder)

                                Button {
                                    let bgmToUse = !selectedBgmPath.isEmpty ? selectedBgmPath : (st.currentBgm ?? "")
                                    runner.runStep2InApp(
                                        rootURL: store.rootURL,
                                        project: proj.name,
                                        preset: preset,
                                        engine: "claude",
                                        userNote: claudeNote,
                                        chosenBgm: bgmToUse
                                    ) { _ in store.reloadAll() }
                                } label: {
                                    Label(
                                        st.hasDraft ? "앱에서 다시 1차 편집 (Claude)" : "✨ 앱에서 바로 1차 편집 + 파컷 파일 만들기",
                                        systemImage: "sparkles"
                                    )
                                }
                                .buttonStyle(.borderedProminent)
                                .disabled(runner.isRunning)

                                if store.hasGeminiKey {
                                    Button {
                                        let bgmToUse = !selectedBgmPath.isEmpty ? selectedBgmPath : (st.currentBgm ?? "")
                                        runner.runStep2InApp(
                                            rootURL: store.rootURL,
                                            project: proj.name,
                                            preset: preset,
                                            engine: "gemini",
                                            userNote: claudeNote,
                                            chosenBgm: bgmToUse
                                        ) { _ in store.reloadAll() }
                                    } label: {
                                        Label("⚡ Gemini 무료 1차 편집 (크레딧 0원)", systemImage: "bolt.badge.sparkles.fill")
                                    }
                                    .buttonStyle(.borderedProminent)
                                    .tint(.purple)
                                    .disabled(runner.isRunning)
                                }

                                Button {
                                    let bgmToUse = !selectedBgmPath.isEmpty ? selectedBgmPath : (st.currentBgm ?? "")
                                    runner.runStep2InApp(
                                        rootURL: store.rootURL,
                                        project: proj.name,
                                        preset: preset,
                                        engine: "antigravity",
                                        userNote: claudeNote,
                                        chosenBgm: bgmToUse
                                    ) { _ in store.reloadAll() }
                                } label: {
                                    Label("🚀 Antigravity로 작업 전달 (복사)", systemImage: "arrow.up.right.square.fill")
                                }
                                .buttonStyle(.borderedProminent)
                                .tint(.teal)
                                .disabled(runner.isRunning)

                                Menu {
                                    Button {
                                        runner.openClaudeInTerminal(
                                            rootURL: store.rootURL,
                                            project: proj.name,
                                            preset: preset,
                                            userNote: claudeNote
                                        )
                                    } label: {
                                        Label("외부 Terminal 대화창에서 Claude 열기", systemImage: "terminal")
                                    }

                                    if st.draftEdlURL != nil {
                                        Button {
                                            let suffix = preset == .vlog ? "" : "_\(preset.shortBadge)"
                                            let fcpOut = "workspace/\(proj.name)/fcp/\(proj.name)\(suffix).fcpxml"
                                            runner.runPython(
                                                rootURL: store.rootURL,
                                                title: "[\(proj.name)] \(preset.shortBadge) 파컷 편집용 XML 생성",
                                                args: [
                                                    "auto_edit.py", "--project", proj.name,
                                                    "--preset", preset.rawValue,
                                                    "--drop-preview",
                                                    "--fcp", fcpOut,
                                                    "--fcp-name", "\(proj.name)_\(preset.shortBadge)"
                                                ]
                                            ) { _ in store.reloadAll() }
                                        } label: {
                                            Label("파컷 파일(.fcpxml)만 다시 생성", systemImage: "arrow.triangle.2.circlepath")
                                        }

                                        Button {
                                            runner.runPython(
                                                rootURL: store.rootURL,
                                                title: "[\(proj.name)] \(preset.shortBadge) 1차 미리보기 영상(리뷰본) 만들기",
                                                args: ["auto_edit.py", "--project", proj.name, "--preset", preset.rawValue]
                                            ) { _ in store.reloadAll() }
                                        } label: {
                                            Label("1차 미리보기 영상(리뷰본) 렌더링", systemImage: "play.rectangle")
                                        }
                                    }
                                } label: {
                                    Label("추가 도구", systemImage: "ellipsis.circle")
                                }
                                .frame(width: 95)
                                .disabled(runner.isRunning)
                            }

                            // 앱 내부 실시간 작업 진행 상황 콘솔 (외부 터미널로 화면이 넘어가지 않고 바로 이 자리에 표시됨!)
                            if runner.isRunning || !runner.recentLines.isEmpty {
                                VStack(alignment: .leading, spacing: 8) {
                                    HStack(spacing: 10) {
                                        if runner.isRunning {
                                            ProgressView()
                                                .controlSize(.small)
                                        } else {
                                            Image(systemName: runner.lastExitCode == 0 ? "checkmark.circle.fill" : "info.circle.fill")
                                                .foregroundStyle(runner.lastExitCode == 0 ? Color.green : Color.orange)
                                        }

                                        Text(runner.isRunning ? "진행 중: \(runner.currentTaskTitle)" : "최근 작업: \(runner.currentTaskTitle)")
                                            .font(.subheadline.weight(.bold))
                                            .foregroundStyle(runner.isRunning ? Color.accentColor : Color.primary)

                                        if let frac = runner.progressFraction, runner.isRunning {
                                            Text("\(Int(frac * 100))%")
                                                .font(.caption.weight(.bold))
                                                .padding(.horizontal, 7)
                                                .padding(.vertical, 2)
                                                .background(Capsule().fill(Color.accentColor.opacity(0.18)))
                                        }

                                        Spacer()

                                        if runner.isRunning {
                                            Button {
                                                runner.stopCurrentTask()
                                            } label: {
                                                Label("작업 중단", systemImage: "stop.fill")
                                                    .font(.caption.weight(.bold))
                                            }
                                            .buttonStyle(.borderedProminent)
                                            .tint(.red)
                                            .controlSize(.small)
                                        }
                                    }

                                    if runner.isRunning {
                                        if let frac = runner.progressFraction {
                                            ProgressView(value: frac, total: 1.0)
                                                .tint(.accentColor)
                                        } else {
                                            ProgressView()
                                                .progressViewStyle(.linear)
                                        }
                                    }

                                    // 최근 로그 8줄을 앱 안의 카드 내부에 바로 표시
                                    VStack(alignment: .leading, spacing: 3) {
                                        ForEach(Array(runner.recentLines.suffix(8).enumerated()), id: \.offset) { _, ln in
                                            Text(ln)
                                                .font(.system(size: 12, design: .monospaced))
                                                .foregroundStyle(Color(red: 0.55, green: 0.95, blue: 0.65))
                                                .lineLimit(1)
                                                .frame(maxWidth: .infinity, alignment: .leading)
                                        }
                                    }
                                    .padding(10)
                                    .background(RoundedRectangle(cornerRadius: 7).fill(Color.black.opacity(0.88)))
                                }
                                .padding(10)
                                .background(RoundedRectangle(cornerRadius: 9).fill(Color.accentColor.opacity(0.07)))
                                .overlay(RoundedRectangle(cornerRadius: 9).stroke(Color.accentColor.opacity(0.25), lineWidth: 1))
                            }

                            // 💬 AI(Claude/Gemini) 코멘트·질문 확인 및 앱 안에서 바로 답변/추가 지시 보내기
                            VStack(alignment: .leading, spacing: 8) {
                                if let aiMsg = proj.lastAiMessage {
                                    HStack(alignment: .top, spacing: 8) {
                                        Image(systemName: "bubble.left.and.bubble.right.fill")
                                            .foregroundStyle(Color.accentColor)
                                            .padding(.top, 2)
                                        VStack(alignment: .leading, spacing: 3) {
                                            Text("AI 편집 코멘트 / 질문")
                                                .font(.caption.weight(.bold))
                                                .foregroundStyle(Color.accentColor)
                                            Text(aiMsg)
                                                .font(.callout)
                                                .foregroundStyle(Color.primary)
                                                .textSelection(.enabled)
                                        }
                                    }
                                    .padding(10)
                                    .frame(maxWidth: .infinity, alignment: .leading)
                                    .background(RoundedRectangle(cornerRadius: 8).fill(Color.accentColor.opacity(0.08)))
                                }

                                HStack(spacing: 8) {
                                    Image(systemName: "arrowshape.turn.up.left.fill")
                                        .foregroundStyle(.secondary)
                                    TextField("AI가 물어본 내용에 답하거나 추가 지시 입력 (예: '응 그 곡으로 해줘', '3번 컷은 빼고 오프닝 25초로 해줘')", text: $aiReplyInput)
                                        .textFieldStyle(.roundedBorder)
                                        .onSubmit {
                                            guard !aiReplyInput.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty, !runner.isRunning else { return }
                                            let msg = aiReplyInput
                                            aiReplyInput = ""
                                            let bgmToUse = !selectedBgmPath.isEmpty ? selectedBgmPath : (st.currentBgm ?? "")
                                            runner.runStep2InApp(
                                                rootURL: store.rootURL,
                                                project: proj.name,
                                                preset: preset,
                                                engine: "claude",
                                                chosenBgm: bgmToUse,
                                                continueChat: msg
                                            ) { _ in store.reloadAll() }
                                        }

                                    Button {
                                        let msg = aiReplyInput
                                        aiReplyInput = ""
                                        let bgmToUse = !selectedBgmPath.isEmpty ? selectedBgmPath : (st.currentBgm ?? "")
                                        runner.runStep2InApp(
                                            rootURL: store.rootURL,
                                            project: proj.name,
                                            preset: preset,
                                            engine: "claude",
                                            chosenBgm: bgmToUse,
                                            continueChat: msg
                                        ) { _ in store.reloadAll() }
                                    } label: {
                                        Label("Claude에게 답장 보내서 이어하기", systemImage: "paperplane.fill")
                                    }
                                    .buttonStyle(.borderedProminent)
                                    .disabled(runner.isRunning || aiReplyInput.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty)

                                    if store.hasGeminiKey {
                                        Button {
                                            let msg = aiReplyInput
                                            aiReplyInput = ""
                                            let bgmToUse = !selectedBgmPath.isEmpty ? selectedBgmPath : (st.currentBgm ?? "")
                                            runner.runStep2InApp(
                                                rootURL: store.rootURL,
                                                project: proj.name,
                                                preset: preset,
                                                engine: "gemini",
                                                chosenBgm: bgmToUse,
                                                continueChat: msg
                                            ) { _ in store.reloadAll() }
                                        } label: {
                                            Label("Gemini로 반영", systemImage: "bolt.fill")
                                        }
                                        .buttonStyle(.bordered)
                                        .disabled(runner.isRunning || aiReplyInput.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty)
                                    }

                                    Button {
                                        let msg = aiReplyInput
                                        aiReplyInput = ""
                                        let bgmToUse = !selectedBgmPath.isEmpty ? selectedBgmPath : (st.currentBgm ?? "")
                                        runner.runStep2InApp(
                                            rootURL: store.rootURL,
                                            project: proj.name,
                                            preset: preset,
                                            engine: "antigravity",
                                            chosenBgm: bgmToUse,
                                            continueChat: msg
                                        ) { _ in store.reloadAll() }
                                    } label: {
                                        Label("🚀 Antigravity로 전달", systemImage: "arrow.up.right.square")
                                    }
                                    .buttonStyle(.bordered)
                                    .tint(.teal)
                                    .disabled(runner.isRunning || aiReplyInput.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty)
                                }
                            }
                        }
                        .padding(10)
                    }

                    // 5. STEP 3: IMPORT EDITED XML BACK FROM FINAL CUT PRO
                    GroupBox {
                        VStack(alignment: .leading, spacing: 12) {
                            HStack(alignment: .top) {
                                StepBadge(num: "3", isDone: st.hasFcpImported)
                                VStack(alignment: .leading, spacing: 3) {
                                    Text("3단계: Final Cut Pro에서 내가 수정한 뒤 다시 불러오기 (선택 사항)")
                                        .font(.headline)
                                    Text("파이널컷에서 컷 위치·길이·자막·색감을 다듬은 뒤 [파일 → XML 내보내기]로 저장한 .fcpxml 파일을 불러오세요. (수정할 게 없으면 바로 4단계로 가도 됩니다)")
                                        .font(.caption)
                                        .foregroundStyle(.secondary)
                                }
                                Spacer()
                            }

                            HStack(spacing: 12) {
                                Button {
                                    pickAndImportFcpXML(project: proj, preset: preset)
                                } label: {
                                    Label("파컷에서 내보낸 수정본(.fcpxml) 불러와서 반영하기…", systemImage: "square.and.arrow.down.fill")
                                        .padding(.vertical, 4)
                                }
                                .buttonStyle(.borderedProminent)
                                .tint(.purple)
                                .disabled(runner.isRunning)

                                if let lockedURL = st.fcpLockedEdlURL {
                                    HStack(spacing: 6) {
                                        Image(systemName: "checkmark.seal.fill")
                                            .foregroundStyle(.purple)
                                        Text("내 파컷 수정본 반영 완료 (\(lockedURL.lastPathComponent))")
                                            .font(.subheadline.weight(.bold))
                                            .foregroundStyle(.purple)
                                    }

                                    if let diffURL = st.fcpDiffSummaryURL {
                                        Button {
                                            quickDocItem = DocItem(
                                                id: diffURL.path,
                                                title: "\(proj.name) — 내가 파컷에서 고친 내역 요약",
                                                category: "Final Cut 왕복",
                                                url: diffURL
                                            )
                                        } label: {
                                            Label("내가 고친 내역 보기", systemImage: "list.bullet.clipboard")
                                        }
                                        .buttonStyle(.bordered)
                                    }
                                } else {
                                    Text("아직 불러온 파컷 수정본이 없습니다 (그대로 4단계를 누르면 2단계 초안으로 완성본을 만듭니다)")
                                        .font(.caption)
                                        .foregroundStyle(.secondary)
                                }
                            }
                        }
                        .padding(10)
                    }

                    // 6. STEP 4: FINAL MASTER RENDER & PLAYBACK
                    GroupBox {
                        VStack(alignment: .leading, spacing: 12) {
                            HStack(alignment: .top) {
                                StepBadge(num: "4", isDone: st.hasRenderedVideo)
                                VStack(alignment: .leading, spacing: 3) {
                                    Text("4단계: 색감(LUT)·사운드 보정 & 최종 완성본 영상 만들기")
                                        .font(.headline)
                                    if st.hasFcpImported && useFcpLockedIfAvailable {
                                        Text("현재 기준: 3단계에서 불러온 [내 파컷 수정본(\(st.fcpLockedEdlURL?.lastPathComponent ?? ""))]으로 최종 완성본을 만듭니다.")
                                            .font(.caption.weight(.bold))
                                            .foregroundStyle(.purple)
                                    } else if let draft = st.draftEdlURL {
                                        Text("현재 기준: 2단계에서 만든 [1차 초안(\(draft.lastPathComponent), \(st.draftCutCount)컷)]으로 바로 최종 완성본을 만듭니다.")
                                            .font(.caption.weight(.bold))
                                            .foregroundStyle(Color.accentColor)
                                    } else {
                                        Text("2단계에서 먼저 1차 초안을 만들면 활성화됩니다.")
                                            .font(.caption)
                                            .foregroundStyle(.secondary)
                                    }
                                }
                                Spacer()
                            }

                            HStack(spacing: 16) {
                                if st.hasFcpImported {
                                    Toggle("내 파컷 수정본 기준 사용", isOn: $useFcpLockedIfAvailable)
                                        .font(.caption.weight(.semibold))
                                }

                                Picker("화질", selection: $selectedMasterHeight) {
                                    ForEach(MasterHeight.allCases) { h in
                                        Text(h.title).tag(h)
                                    }
                                }
                                .frame(maxWidth: 260)

                                Picker("자막", selection: $selectedSubs) {
                                    ForEach(SubtitleMode.allCases) { s in
                                        Text(s.title).tag(s)
                                    }
                                }
                                .frame(maxWidth: 240)

                                Toggle("바람 소리 자동 감소", isOn: $windAuto)
                                    .font(.caption)
                            }

                            HStack(spacing: 8) {
                                Text("따라할 영상 색감 레퍼런스(선택):")
                                    .font(.caption.weight(.medium))
                                TextField("비워두면 기본 warm_film LUT 적용", text: $colorRefPath)
                                    .textFieldStyle(.roundedBorder)
                                    .font(.caption)
                                Button("영상/사진 선택…") {
                                    pickColorReferenceFile()
                                }
                                .font(.caption)
                                if !colorRefPath.isEmpty {
                                    Button("초기화") { colorRefPath = "" }
                                        .font(.caption)
                                }
                            }

                            HStack(spacing: 12) {
                                Button {
                                    var args = [
                                        "auto_edit.py",
                                        "--project", proj.name,
                                        "--preset", preset.rawValue,
                                        "--final",
                                        "--master-height", selectedMasterHeight.rawValue,
                                        "--subs", selectedSubs.rawValue,
                                        "--fps-ok"
                                    ]
                                    if st.hasFcpImported && useFcpLockedIfAvailable, let fcpEdl = st.fcpLockedEdlURL {
                                        args += ["--edl", fcpEdl.path]
                                    }
                                    if !colorRefPath.trimmingCharacters(in: .whitespaces).isEmpty {
                                        args += ["--color-ref", colorRefPath.trimmingCharacters(in: .whitespaces)]
                                    }
                                    if !windAuto {
                                        args += ["--wind", "off"]
                                    }
                                    runner.runPython(
                                        rootURL: store.rootURL,
                                        title: "[\(proj.name)] \(preset.shortBadge) 최종 완성본(마스터 + 카톡 공유용) 렌더링",
                                        args: args
                                    ) { _ in store.reloadAll() }
                                } label: {
                                    Label("최종 완성본(마스터 + 카톡 공유용) 만들기 시작", systemImage: "sparkles.rectangle.stack.fill")
                                        .padding(.vertical, 5)
                                }
                                .buttonStyle(.borderedProminent)
                                .tint(.green)
                                .disabled(runner.isRunning || (!st.hasDraft && !st.hasFcpImported))

                                if let latestBuild = st.builds.first {
                                    Divider().frame(height: 24)
                                    Button {
                                        selectedTab = 1
                                    } label: {
                                        Label("완성된 [\(preset.shortBadge)] 영상 재생하러 가기", systemImage: "play.tv.fill")
                                    }
                                    .buttonStyle(.borderedProminent)
                                    .tint(.blue)

                                    Button {
                                        NSWorkspace.shared.open(latestBuild.directoryURL)
                                    } label: {
                                        Label("완성본 폴더 열기", systemImage: "folder")
                                    }
                                    .buttonStyle(.bordered)
                                }
                            }
                        }
                        .padding(10)
                    }
                }
                .padding(18)
            }
        }
        .sheet(isPresented: $showGeminiKeySheet) {
            VStack(alignment: .leading, spacing: 14) {
                HStack {
                    Label("Gemini 2.5 Flash 무료 API 키 설정", systemImage: "key.fill")
                        .font(.title3.weight(.bold))
                    Spacer()
                    Button("닫기") {
                        showGeminiKeySheet = false
                    }
                }

                Text("Google AI Studio에서 발급받은 Gemini API 키를 입력하면 `~/.env` 파일에 안전하게 저장(권한 600)되며, 이후 모든 프로젝트의 1단계 장면·표정 분석에 자동으로 사용됩니다.")
                    .font(.callout)
                    .foregroundStyle(.secondary)

                Button {
                    if let u = URL(string: "https://aistudio.google.com/apikey") {
                        NSWorkspace.shared.open(u)
                    }
                } label: {
                    Label("Google AI Studio에서 무료 API 키 발급받기 (브라우저 열기)", systemImage: "safari.fill")
                }
                .buttonStyle(.bordered)

                SecureField("여기에 AIza... 로 시작하는 Gemini API 키를 붙여넣으세요", text: $geminiKeyInput)
                    .textFieldStyle(.roundedBorder)

                HStack {
                    Spacer()
                    Button("취소") {
                        showGeminiKeySheet = false
                    }
                    Button("안전하게 저장") {
                        store.saveGeminiKey(geminiKeyInput)
                        geminiKeyInput = ""
                        showGeminiKeySheet = false
                    }
                    .buttonStyle(.borderedProminent)
                    .disabled(geminiKeyInput.trimmingCharacters(in: .whitespacesAndNewlines).count < 15)
                }
            }
            .padding(22)
            .frame(width: 520)
        }
        .sheet(isPresented: $showBgmPickerSheet, onDismiss: {
            store.stopBgmPreview()
        }) {
            if let proj = store.selectedProject {
                let preset = store.selectedPreset
                let st = proj.status(for: preset)
                BgmPickerSheetView(
                    selectedBgmPath: $selectedBgmPath,
                    currentAppliedBgm: st.currentBgm,
                    hasExistingDraft: st.hasDraft,
                    onApplyImmediately: { chosen in
                        selectedBgmPath = chosen
                        if st.hasDraft {
                            runner.runStep2InApp(
                                rootURL: store.rootURL,
                                project: proj.name,
                                preset: preset,
                                chosenBgm: chosen,
                                applyBgmOnly: true
                            ) { _ in store.reloadAll() }
                        }
                    }
                )
                .environmentObject(store)
                .environmentObject(runner)
            }
        }
    }

    private func pickAndImportFcpXML(project: ProjectInfo, preset: PresetKind) {
        let panel = NSOpenPanel()
        panel.title = "Final Cut에서 내보낸 수정본(.fcpxml) 선택 (오프닝·본편 함께 선택 가능)"
        panel.canChooseFiles = true
        panel.canChooseDirectories = true
        panel.allowsMultipleSelection = true
        let fcpDir = project.workspaceURL.appendingPathComponent("fcp")
        if FileManager.default.fileExists(atPath: fcpDir.path) {
            panel.directoryURL = fcpDir
        }
        guard panel.runModal() == .OK else { return }
        let chosen = panel.urls.filter {
            let ext = $0.pathExtension.lowercased()
            return ext == "fcpxml" || ext == "fcpxmld"
        }
        guard !chosen.isEmpty else { return }
        let xmlPaths = chosen.map { $0.path }
        runner.runPython(
            rootURL: store.rootURL,
            title: "[\(project.name)] 파컷 수정본 불러오기 (\(preset.shortBadge))",
            args: ["tools/fcp_import.py", "--project", project.name, "--preset", preset.rawValue] + xmlPaths
        ) { ok in
            store.reloadAll()
            if ok {
                runner.runPython(
                    rootURL: store.rootURL,
                    title: "[\(project.name)] 내 파컷 편집 취향 자동 측정",
                    args: ["tools/taste_measure.py", "fcp", "--project", project.name] + xmlPaths
                ) { _ in store.reloadAll() }
            }
        }
    }

    private func pickColorReferenceFile() {
        let panel = NSOpenPanel()
        panel.title = "색감을 따라할 레퍼런스 영상 또는 이미지 선택"
        panel.canChooseFiles = true
        panel.canChooseDirectories = false
        panel.allowsMultipleSelection = false
        if panel.runModal() == .OK, let u = panel.url {
            colorRefPath = u.path
        }
    }
}

struct FlowProgressBanner: View {
    let clipCount: Int
    let status: PresetWorkspaceStatus

    var body: some View {
        HStack(spacing: 8) {
            FlowStepPill(
                step: "1. 원본 분석",
                detail: clipCount > 0 ? "\(clipCount)클립 완료" : "대기 중",
                done: clipCount > 0,
                active: clipCount == 0
            )
            Image(systemName: "arrow.right")
                .font(.caption.weight(.bold))
                .foregroundStyle(.secondary)
            FlowStepPill(
                step: "2. 1차 초안 · 파컷 파일",
                detail: status.hasFcpExport ? "파컷 파일 준비됨" : (status.hasDraft ? "초안 준비됨" : "생성 필요"),
                done: status.hasDraft || status.hasFcpExport,
                active: clipCount > 0 && !status.hasDraft && !status.hasFcpExport
            )
            Image(systemName: "arrow.right")
                .font(.caption.weight(.bold))
                .foregroundStyle(.secondary)
            FlowStepPill(
                step: "3. 파컷 수정본 불러오기",
                detail: status.hasFcpImported ? "수정본 반영됨" : "선택 사항",
                done: status.hasFcpImported,
                active: status.hasFcpExport && !status.hasFcpImported
            )
            Image(systemName: "arrow.right")
                .font(.caption.weight(.bold))
                .foregroundStyle(.secondary)
            FlowStepPill(
                step: "4. 최종 완성본 렌더",
                detail: status.hasRenderedVideo ? "영상 완성 (\(status.builds.count)개)" : "대기 중",
                done: status.hasRenderedVideo,
                active: (status.hasDraft || status.hasFcpImported) && !status.hasRenderedVideo
            )
        }
        .padding(10)
        .background(RoundedRectangle(cornerRadius: 10).fill(Color(NSColor.controlBackgroundColor)))
    }
}

struct FlowStepPill: View {
    let step: String
    let detail: String
    let done: Bool
    let active: Bool

    var body: some View {
        HStack(spacing: 8) {
            Image(systemName: done ? "checkmark.circle.fill" : (active ? "play.circle.fill" : "circle"))
                .foregroundStyle(done ? Color.green : (active ? Color.accentColor : Color.secondary))
                .font(.title3)
            VStack(alignment: .leading, spacing: 1) {
                Text(step)
                    .font(.caption.weight(.bold))
                    .foregroundStyle(Color.primary)
                Text(detail)
                    .font(.caption2)
                    .foregroundStyle(done ? Color.green : (active ? Color.accentColor : Color.secondary))
            }
            Spacer()
        }
        .padding(8)
        .frame(maxWidth: .infinity)
        .background(
            RoundedRectangle(cornerRadius: 8)
                .fill(done ? Color.green.opacity(0.08) : (active ? Color.accentColor.opacity(0.12) : Color.clear))
        )
        .overlay(
            RoundedRectangle(cornerRadius: 8)
                .stroke(active ? Color.accentColor : Color.primary.opacity(0.08), lineWidth: active ? 1.5 : 1.0)
        )
    }
}

struct StepBadge: View {
    let num: String
    let isDone: Bool

    var body: some View {
        ZStack {
            Circle()
                .fill(isDone ? Color.green : Color.accentColor)
                .frame(width: 28, height: 28)
            if isDone {
                Image(systemName: "checkmark")
                    .font(.caption.weight(.bold))
                    .foregroundStyle(.white)
            } else {
                Text(num)
                    .font(.headline.weight(.bold))
                    .foregroundStyle(.white)
            }
        }
    }
}

// MARK: - Tab 2: Video Archive & Full-Width Storyboard Viewer (Fixes Problem #1, #2, #3!)

struct HistoryTabView: View {
    @EnvironmentObject var store: ProjectStore
    @EnvironmentObject var runner: PipelineRunner
    @State private var subTab: Int = 0

    var body: some View {
        VStack(spacing: 0) {
            HStack {
                Picker("보관함 종류", selection: $subTab) {
                    Text("🎬 완성본 · 미리보기 영상 (\(store.selectedProject?.builds.count ?? 0))").tag(0)
                    Text("🖼 스토리보드 · 장면시트 크게 보기 & 수정 메모 (\(store.selectedProject?.storyboards.count ?? 0))").tag(1)
                }
                .pickerStyle(.segmented)
                .frame(maxWidth: 620)
                Spacer()
            }
            .padding(12)

            Divider()

            if let proj = store.selectedProject {
                switch subTab {
                case 0:
                    BuildsBrowserView(project: proj)
                case 1:
                    StoryboardGalleryView(project: proj, initialPreset: store.selectedPreset)
                default:
                    EmptyView()
                }
            } else {
                ContentUnavailableView("선택된 프로젝트가 없습니다", systemImage: "film")
            }
        }
    }
}

/// Problem #3 Fixed: Clear human-readable titles & genre filter tabs for videos!
struct BuildsBrowserView: View {
    let project: ProjectInfo
    @StateObject private var playback = VideoPlaybackController()
    @State private var filterPreset: PresetFilter = .all

    var filteredBuilds: [BuildOutputItem] {
        project.builds.filter { b in
            switch filterPreset {
            case .all: return true
            case .vlog: return b.presetKind == .vlog
            case .highlight: return b.presetKind == .highlight
            case .wedding: return b.presetKind == .wedding || b.presetKind == .preWedding
            }
        }
    }

    var body: some View {
        HSplitView {
            VStack(alignment: .leading, spacing: 0) {
                // Genre Filter Bar at top of video list
                HStack(spacing: 6) {
                    ForEach(PresetFilter.allCases) { pf in
                        let isChosen = (filterPreset == pf)
                        Button {
                            filterPreset = pf
                        } label: {
                            Text(pf.title)
                                .font(.caption.weight(isChosen ? .bold : .medium))
                                .padding(.horizontal, 10)
                                .padding(.vertical, 5)
                                .background(
                                    RoundedRectangle(cornerRadius: 6)
                                        .fill(isChosen ? Color.accentColor : Color.secondary.opacity(0.12))
                                )
                                .foregroundStyle(isChosen ? Color.white : Color.primary)
                        }
                        .buttonStyle(.plain)
                    }
                    Spacer()
                }
                .padding(10)

                Divider()

                ScrollView {
                    LazyVStack(alignment: .leading, spacing: 12) {
                        if filteredBuilds.isEmpty {
                            VStack(alignment: .leading, spacing: 6) {
                                Text("표시할 완성 영상이 없습니다.")
                                    .font(.headline)
                                Text("렌더링이 진행 중이면 완료된 뒤에 이곳에 자동으로 나타납니다.")
                                    .font(.caption)
                                    .foregroundStyle(.secondary)
                            }
                            .padding(20)
                        }

                        ForEach(filteredBuilds) { b in
                            let badgeColor: Color = (b.presetKind == .highlight) ? .orange : (b.presetKind == .vlog ? .blue : .purple)
                            VStack(alignment: .leading, spacing: 9) {
                                // Clear Human-Readable Header!
                                HStack(alignment: .top) {
                                    VStack(alignment: .leading, spacing: 3) {
                                        Text(b.humanReadableTitle)
                                            .font(.subheadline.weight(.bold))
                                            .foregroundStyle(Color.primary)
                                        HStack(spacing: 8) {
                                            Text(b.dateString)
                                                .font(.caption2)
                                                .foregroundStyle(.secondary)
                                            Text("·")
                                                .foregroundStyle(.secondary)
                                            Text(formatBytes(b.totalBytes))
                                                .font(.caption2.weight(.semibold))
                                                .foregroundStyle(.secondary)
                                            Text(b.storageLocationLabel)
                                                .font(.system(size: 10, weight: .bold))
                                                .padding(.horizontal, 6)
                                                .padding(.vertical, 1)
                                                .background(b.isExternalDrive ? Color.purple.opacity(0.18) : Color.green.opacity(0.15))
                                                .foregroundStyle(b.isExternalDrive ? Color.purple : Color.green)
                                                .clipShape(Capsule())
                                        }
                                    }
                                    Spacer()
                                    Text(b.versionName)
                                        .font(.caption2)
                                        .foregroundStyle(.secondary)
                                }

                                Divider()

                                ForEach(b.videos, id: \.path) { v in
                                    let isPlayingThis = (playback.currentURL == v)
                                    let roleLabel: String = {
                                        let n = v.lastPathComponent
                                        if n.contains("master") { return "보관용 고화질 마스터 (\(n))" }
                                        if n.contains("공유용") { return "카톡·공유용 가벼운 버전 (\(n))" }
                                        if n.contains("review") || n.contains("preview") { return "컷 번호 표시 1차 미리보기 (\(n))" }
                                        return n
                                    }()

                                    HStack(spacing: 8) {
                                        Image(systemName: v.lastPathComponent.contains("master") ? "star.circle.fill" : "play.circle.fill")
                                            .foregroundStyle(v.lastPathComponent.contains("master") ? .orange : badgeColor)
                                            .font(.title3)
                                        Text(roleLabel)
                                            .font(.subheadline.weight(isPlayingThis ? .bold : .medium))
                                            .foregroundStyle(Color.primary)
                                            .lineLimit(1)
                                        Spacer()
                                        Button {
                                            playback.play(url: v)
                                        } label: {
                                            Label(isPlayingThis ? "재생 중" : "앱에서 재생", systemImage: "play.fill")
                                        }
                                        .buttonStyle(.borderedProminent)
                                        .tint(isPlayingThis ? .green : .accentColor)
                                        .controlSize(.small)

                                        Button("QuickTime") {
                                            NSWorkspace.shared.open(v)
                                        }
                                        .buttonStyle(.bordered)
                                        .controlSize(.small)
                                    }
                                    .padding(7)
                                    .background(
                                        RoundedRectangle(cornerRadius: 7)
                                            .fill(isPlayingThis ? Color.green.opacity(0.14) : Color.primary.opacity(0.04))
                                    )
                                }

                                HStack(spacing: 14) {
                                    Button {
                                        NSWorkspace.shared.open(b.directoryURL)
                                    } label: {
                                        Label("이 영상 폴더 열기", systemImage: "folder")
                                    }
                                    if let fcp = b.fcpxmlURL {
                                        Button {
                                            NSWorkspace.shared.open(fcp)
                                        } label: {
                                            Label("Final Cut Pro로 열기", systemImage: "movieclapper")
                                        }
                                    }
                                }
                                .font(.caption.weight(.semibold))
                                .buttonStyle(.borderless)
                            }
                            .padding(12)
                            .background(
                                RoundedRectangle(cornerRadius: 10)
                                    .fill(Color(NSColor.controlBackgroundColor))
                            )
                            .overlay(
                                RoundedRectangle(cornerRadius: 10)
                                    .stroke(badgeColor.opacity(0.35), lineWidth: 1.5)
                            )
                        }
                    }
                    .padding(12)
                }
            }
            .frame(minWidth: 430, maxWidth: 520)

            VStack(spacing: 0) {
                if let videoURL = playback.currentURL {
                    HStack {
                        Image(systemName: "film.fill")
                            .foregroundStyle(Color.accentColor)
                        Text(videoURL.lastPathComponent)
                            .font(.headline)
                        Spacer()
                        Button("재생 정지") {
                            playback.stop()
                        }
                        .buttonStyle(.bordered)
                        .controlSize(.small)

                        Button("QuickTime으로 크게 열기") {
                            NSWorkspace.shared.open(videoURL)
                        }
                        .buttonStyle(.bordered)
                        .controlSize(.small)

                        Button("Finder에서 위치 보기") {
                            NSWorkspace.shared.activateFileViewerSelecting([videoURL])
                        }
                        .buttonStyle(.bordered)
                        .controlSize(.small)
                    }
                    .padding(12)

                    Divider()

                    NativeAVPlayerView(player: playback.player)
                        .frame(maxWidth: .infinity, maxHeight: .infinity)
                        .padding(10)
                } else {
                    VStack(spacing: 12) {
                        Image(systemName: "play.tv")
                            .font(.system(size: 46))
                            .foregroundStyle(.secondary)
                        Text("왼쪽 목록에서 [앱에서 재생]을 누르면 이곳에서 바로 재생됩니다.")
                            .font(.subheadline)
                            .foregroundStyle(.secondary)
                    }
                    .frame(maxWidth: .infinity, maxHeight: .infinity)
                }
            }
        }
        .onDisappear {
            playback.stop()
        }
    }
}

/// Problem #1 Fixed: Full-Width Continuous Scroll / Large Page Viewer with Zoom & Collapsible Memo!
enum StoryboardCategoryFilter: String, CaseIterable, Identifiable {
    case highlight = "하이라이트 스토리보드"
    case vlog = "브이로그 스토리보드"
    case sceneSheets = "전체 촬영 장면시트"

    var id: String { rawValue }
}

struct StoryboardGalleryView: View {
    @EnvironmentObject var store: ProjectStore
    @EnvironmentObject var runner: PipelineRunner
    let project: ProjectInfo
    let initialPreset: PresetKind?

    @State private var category: StoryboardCategoryFilter = .highlight
    @State private var continuousScrollMode: Bool = true
    @State private var currentIndex: Int = 0
    @State private var zoomScale: Double = 1.0
    @State private var showMemoPanel: Bool = true
    @State private var notesFile: StoryboardNotesFile = StoryboardNotesFile(sheetNotes: [:], generalNote: "")
    @State private var saveStatusText: String = ""

    var filteredItems: [StoryboardItem] {
        project.storyboards.filter { item in
            switch category {
            case .highlight:
                return item.name == "storyboard_highlight.jpg" || item.name.hasPrefix("storyboard_highlight_")
            case .vlog:
                return item.name == "storyboard_vlog.jpg" || item.name.hasPrefix("storyboard_vlog_")
            case .sceneSheets:
                return item.name.hasPrefix("장면시트_")
            }
        }
    }

    var currentItem: StoryboardItem? {
        let items = filteredItems
        guard !items.isEmpty else { return nil }
        let safeIdx = min(max(0, currentIndex), items.count - 1)
        return items[safeIdx]
    }

    var body: some View {
        VStack(spacing: 0) {
            // Top Control Bar (Full width — no narrow left sidebar eating up space!)
            HStack(spacing: 14) {
                Picker("시트 종류", selection: $category) {
                    ForEach(StoryboardCategoryFilter.allCases) { cat in
                        Text(cat.rawValue).tag(cat)
                    }
                }
                .pickerStyle(.segmented)
                .frame(maxWidth: 420)
                .onChange(of: category) { _, _ in
                    currentIndex = 0
                }

                Divider().frame(height: 20)

                Picker("보기 방식", selection: $continuousScrollMode) {
                    Text("위아래 연속 스크롤 (한 번에 쭉 보기)").tag(true)
                    Text("한 장씩 넘겨 보기 (◀ / ▶)").tag(false)
                }
                .pickerStyle(.segmented)
                .frame(maxWidth: 320)

                if !continuousScrollMode && !filteredItems.isEmpty {
                    HStack(spacing: 6) {
                        Button {
                            if currentIndex > 0 { currentIndex -= 1 }
                        } label: {
                            Label("이전 장", systemImage: "chevron.left")
                        }
                        .disabled(currentIndex <= 0)

                        Text("\(min(currentIndex + 1, filteredItems.count)) / \(filteredItems.count)")
                            .font(.subheadline.weight(.bold))
                            .frame(minWidth: 55)

                        Button {
                            if currentIndex + 1 < filteredItems.count { currentIndex += 1 }
                        } label: {
                            Label("다음 장", systemImage: "chevron.right")
                        }
                        .disabled(currentIndex + 1 >= filteredItems.count)
                    }
                }

                Spacer()

                HStack(spacing: 6) {
                    Image(systemName: "magnifyingglass")
                        .font(.caption)
                    Slider(value: $zoomScale, in: 0.9...2.2, step: 0.1)
                        .frame(width: 110)
                    Text("\(Int(zoomScale * 100))%")
                        .font(.caption.weight(.bold))
                        .frame(width: 42)
                }

                Button {
                    showMemoPanel.toggle()
                } label: {
                    Label(showMemoPanel ? "메모장 접기" : "수정 메모장 열기", systemImage: "sidebar.right")
                }
                .buttonStyle(.bordered)
            }
            .padding(.horizontal, 14)
            .padding(.vertical, 10)
            .background(Color(NSColor.controlBackgroundColor))

            Divider()

            HSplitView {
                // Main Large Image Area (Takes 75~100% of window width!)
                Group {
                    if filteredItems.isEmpty {
                        VStack(spacing: 10) {
                            Image(systemName: "photo.on.rectangle.angled")
                                .font(.system(size: 44))
                                .foregroundStyle(.secondary)
                            Text("이 카테고리에 생성된 시트가 없습니다.")
                                .font(.headline)
                                .foregroundStyle(.secondary)
                        }
                        .frame(maxWidth: .infinity, maxHeight: .infinity)
                    } else if continuousScrollMode {
                        // Continuous Webtoon-style Scroll View!
                        ScrollView([.vertical, .horizontal]) {
                            LazyVStack(alignment: .center, spacing: 24) {
                                ForEach(Array(filteredItems.enumerated()), id: \.element.id) { idx, item in
                                    StoryboardSheetLargeCard(
                                        item: item,
                                        index: idx + 1,
                                        total: filteredItems.count,
                                        zoomScale: zoomScale,
                                        sheetNote: Binding(
                                            get: { notesFile.sheetNotes[item.name] ?? "" },
                                            set: { newVal in
                                                notesFile.sheetNotes[item.name] = newVal
                                            }
                                        ),
                                        onSaveNote: {
                                            saveAllNotes()
                                        }
                                    )
                                }
                            }
                            .padding(20)
                        }
                        .background(Color.black.opacity(0.85))
                    } else if let item = currentItem {
                        // Single Sheet Large Mode with Left/Right navigation
                        ScrollView([.vertical, .horizontal]) {
                            StoryboardSheetLargeCard(
                                item: item,
                                index: currentIndex + 1,
                                total: filteredItems.count,
                                zoomScale: zoomScale,
                                sheetNote: Binding(
                                    get: { notesFile.sheetNotes[item.name] ?? "" },
                                    set: { newVal in
                                        notesFile.sheetNotes[item.name] = newVal
                                    }
                                ),
                                onSaveNote: {
                                    saveAllNotes()
                                }
                            )
                            .padding(20)
                        }
                        .background(Color.black.opacity(0.85))
                    }
                }
                .frame(minWidth: 780, maxWidth: .infinity, maxHeight: .infinity)

                // Collapsible Right Memo Panel
                if showMemoPanel {
                    VStack(alignment: .leading, spacing: 10) {
                        HStack {
                            Label("전체 수정 메모장", systemImage: "square.and.pencil")
                                .font(.headline)
                            Spacer()
                            if !saveStatusText.isEmpty {
                                Text(saveStatusText)
                                    .font(.caption2.weight(.bold))
                                    .foregroundStyle(.green)
                            }
                        }

                        Text("시트를 보면서 바꿀 컷 번호(#12 등)나 수정할 내용을 자유롭게 적으세요:")
                            .font(.caption)
                            .foregroundStyle(.secondary)

                        TextEditor(text: $notesFile.generalNote)
                            .font(.system(size: 13))
                            .frame(maxHeight: .infinity)
                            .overlay(RoundedRectangle(cornerRadius: 6).stroke(Color.primary.opacity(0.15)))

                        VStack(spacing: 8) {
                            Button {
                                saveAllNotes()
                            } label: {
                                Label("메모 저장하기", systemImage: "checkmark.circle.fill")
                                    .frame(maxWidth: .infinity)
                            }
                            .buttonStyle(.borderedProminent)

                            Button {
                                saveAllNotes()
                                let memoSummary = buildCombinedMemoSummary()
                                runner.runStep2InApp(
                                    rootURL: store.rootURL,
                                    project: project.name,
                                    preset: initialPreset ?? store.selectedPreset,
                                    engine: "claude",
                                    userNote: "스토리보드_수정메모.md 에 적은 수정 요청을 반영해 줘: \(memoSummary)"
                                ) { _ in store.reloadAll() }
                            } label: {
                                Label("✨ 이 메모대로 재편집 (Claude)", systemImage: "sparkles")
                                    .frame(maxWidth: .infinity)
                            }
                            .buttonStyle(.bordered)
                            .disabled(runner.isRunning)

                            if store.hasGeminiKey {
                                Button {
                                    saveAllNotes()
                                    let memoSummary = buildCombinedMemoSummary()
                                    runner.runStep2InApp(
                                        rootURL: store.rootURL,
                                        project: project.name,
                                        preset: initialPreset ?? store.selectedPreset,
                                        engine: "gemini",
                                        userNote: "스토리보드_수정메모.md 에 적은 수정 요청을 반영해 줘: \(memoSummary)"
                                    ) { _ in store.reloadAll() }
                                } label: {
                                    Label("⚡ 이 메모대로 재편집 (Gemini 무료)", systemImage: "bolt.fill")
                                        .frame(maxWidth: .infinity)
                                }
                                .buttonStyle(.bordered)
                                .tint(.purple)
                                .disabled(runner.isRunning)
                            }

                            Button {
                                saveAllNotes()
                                let memoSummary = buildCombinedMemoSummary()
                                runner.runStep2InApp(
                                    rootURL: store.rootURL,
                                    project: project.name,
                                    preset: initialPreset ?? store.selectedPreset,
                                    engine: "antigravity",
                                    userNote: "스토리보드_수정메모.md 에 적은 수정 요청을 반영해 줘: \(memoSummary)"
                                ) { _ in store.reloadAll() }
                            } label: {
                                Label("🚀 Antigravity로 메모 전달 (복사)", systemImage: "arrow.up.right.square")
                                    .frame(maxWidth: .infinity)
                            }
                            .buttonStyle(.bordered)
                            .tint(.teal)
                            .disabled(runner.isRunning)
                        }
                    }
                    .padding(14)
                    .frame(minWidth: 260, maxWidth: 320)
                    .background(Color(NSColor.controlBackgroundColor))
                }
            }
        }
        .onAppear {
            if let initP = initialPreset {
                if initP == .highlight && project.storyboards.contains(where: { $0.name == "storyboard_highlight.jpg" || $0.name.hasPrefix("storyboard_highlight_") }) {
                    category = .highlight
                } else if project.storyboards.contains(where: { $0.name == "storyboard_vlog.jpg" || $0.name.hasPrefix("storyboard_vlog_") }) {
                    category = .vlog
                } else {
                    category = .sceneSheets
                }
            }
            notesFile = store.loadStoryboardNotes(for: project.name)
        }
    }

    private func saveAllNotes() {
        store.saveStoryboardNotes(notesFile, for: project.name)
        saveStatusText = "✓ 저장됨"
    }

    private func buildCombinedMemoSummary() -> String {
        var parts: [String] = []
        if !notesFile.generalNote.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty {
            parts.append("[전체] \(notesFile.generalNote.trimmingCharacters(in: .whitespacesAndNewlines))")
        }
        for (k, v) in notesFile.sheetNotes.sorted(by: { $0.key < $1.key }) {
            let t = v.trimmingCharacters(in: .whitespacesAndNewlines)
            if !t.isEmpty {
                parts.append("[\(k)] \(t)")
            }
        }
        return parts.joined(separator: " / ")
    }
}

struct StoryboardSheetLargeCard: View {
    @EnvironmentObject var store: ProjectStore
    let item: StoryboardItem
    let index: Int
    let total: Int
    let zoomScale: Double
    @Binding var sheetNote: String
    let onSaveNote: () -> Void

    @State private var loadedImage: NSImage? = nil

    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            HStack {
                Text("[\(index) / \(total)장]  \(item.name)")
                    .font(.headline.weight(.bold))
                    .foregroundStyle(.white)

                if item.changeKind != .unchanged {
                    Text(item.changeKind.rawValue)
                        .font(.caption.weight(.bold))
                        .padding(.horizontal, 8)
                        .padding(.vertical, 2)
                        .background(Color.orange)
                        .foregroundStyle(.white)
                        .clipShape(Capsule())
                }

                Spacer()

                TextField("이 장(\(item.name))에 대한 한 줄 수정 메모 입력…", text: $sheetNote)
                    .textFieldStyle(.roundedBorder)
                    .frame(maxWidth: 420)
                    .onSubmit {
                        onSaveNote()
                    }

                Button("메모 저장") {
                    onSaveNote()
                }
                .buttonStyle(.borderedProminent)
                .controlSize(.small)
            }
            .padding(.horizontal, 12)
            .padding(.vertical, 8)
            .background(Color.white.opacity(0.1))
            .clipShape(RoundedRectangle(cornerRadius: 8))

            if let img = loadedImage {
                Image(nsImage: img)
                    .resizable()
                    .scaledToFit()
                    .frame(width: 1020 * zoomScale)
                    .clipShape(RoundedRectangle(cornerRadius: 8))
            } else {
                ProgressView("시트 불러오는 중…")
                    .frame(width: 960, height: 600)
            }
        }
        .onAppear {
            store.loadThumbnailImage(url: item.url, maxPixelSize: 2400) { img in
                loadedImage = img
            }
        }
    }
}

// MARK: - Tab 3: Taste Profile & Glossary

struct TasteTabView: View {
    @EnvironmentObject var store: ProjectStore
    @State private var tasteDraft: String = ""
    @State private var glossaryDraft: String = ""
    @State private var savedBanner: String = ""

    var body: some View {
        HSplitView {
            VStack(alignment: .leading, spacing: 8) {
                HStack {
                    VStack(alignment: .leading, spacing: 2) {
                        Text("내 편집 취향 프로필 (취향_프로필.md)")
                            .font(.headline)
                        Text("모든 영상 작업 전에 파이프라인과 Claude가 가장 먼저 읽는 단일 기준입니다.")
                            .font(.caption)
                            .foregroundStyle(.secondary)
                    }
                    Spacer()
                    if !savedBanner.isEmpty {
                        Text(savedBanner)
                            .font(.caption.weight(.bold))
                            .foregroundStyle(.green)
                    }
                    Button("저장하기") {
                        store.saveTasteProfile(tasteDraft)
                        savedBanner = "✓ 취향 프로필 저장됨"
                    }
                    .buttonStyle(.borderedProminent)
                }
                .padding(.horizontal, 14)
                .padding(.top, 12)

                TextEditor(text: $tasteDraft)
                    .font(.system(.body, design: .monospaced))
                    .padding(8)
            }
            .frame(minWidth: 480)

            VStack(alignment: .leading, spacing: 8) {
                HStack {
                    VStack(alignment: .leading, spacing: 2) {
                        Text("자막 고유명사 사전 (glossary.txt)")
                            .font(.headline)
                        Text("형식: 정답 = 오인식1, 오인식2 (파컷에서 2번 이상 고친 단어도 자동 등록됨)")
                            .font(.caption)
                            .foregroundStyle(.secondary)
                    }
                    Spacer()
                    if let proj = store.selectedProject {
                        Button("사전 저장") {
                            store.saveGlossary(glossaryDraft, for: proj.name)
                            savedBanner = "✓ \(proj.name) 사전 저장됨"
                        }
                        .buttonStyle(.bordered)
                    }
                }
                .padding(.horizontal, 14)
                .padding(.top, 12)

                TextEditor(text: $glossaryDraft)
                    .font(.system(.body, design: .monospaced))
                    .padding(8)
            }
            .frame(minWidth: 320)
        }
        .onAppear {
            tasteDraft = store.tasteProfileText
            if let proj = store.selectedProject {
                glossaryDraft = store.loadGlossary(for: proj.name)
            }
        }
        .onChange(of: store.selectedProjectName) { _, newName in
            if let name = newName {
                glossaryDraft = store.loadGlossary(for: name)
            }
        }
    }
}

// MARK: - Tab 4: Granular Cleanup & External Hard Drive Path Relinking (Problem #4 Fixed!)

struct CleanupTabView: View {
    @EnvironmentObject var store: ProjectStore
    @EnvironmentObject var runner: PipelineRunner
    @State private var confirmationRequest: CleanConfirmationRequest? = nil

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 18) {
                GroupBox {
                    VStack(alignment: .leading, spacing: 8) {
                        Label("외장하드 이동 & 안전한 맥 용량 정리 가이드", systemImage: "externaldrive.fill.badge.checkmark")
                            .font(.headline)
                        Text("""
                        • 영상 작업이 끝나서 [촬영 원본]이나 [완성된 결과물 영상]을 외장하드로 옮기셨다면, 아래 [외장하드 폴더 위치 연결] 버튼으로 옮긴 폴더만 한 번 찍어주세요.
                        • 경로를 연결해 두면 맥 내부에서 용량을 비운 뒤에도 외장하드만 꽂으면 [앱에서 재생], [QuickTime 재생], [Final Cut 열기], [재렌더링]이 모두 100% 정상 작동합니다!
                        """)
                        .font(.caption)
                        .foregroundStyle(.secondary)
                    }
                    .padding(8)
                    .frame(maxWidth: .infinity, alignment: .leading)
                }

                ForEach(store.projects) { proj in
                    GroupBox {
                        VStack(alignment: .leading, spacing: 14) {
                            HStack {
                                Text(proj.name)
                                    .font(.title3.weight(.bold))
                                Text(proj.stage.rawValue)
                                    .font(.caption.weight(.bold))
                                    .padding(.horizontal, 8)
                                    .padding(.vertical, 3)
                                    .background(Color.accentColor.opacity(0.15))
                                    .foregroundStyle(Color.accentColor)
                                    .clipShape(Capsule())
                                Spacer()
                                Text("비울 수 있는 총 임시 용량: \(formatBytes(proj.totalCleanableBytes))")
                                    .font(.subheadline.weight(.bold))
                                    .foregroundStyle(proj.totalCleanableBytes > 0 ? Color.orange : Color.secondary)

                                Button(role: .destructive) {
                                    confirmationRequest = CleanConfirmationRequest(
                                        project: proj,
                                        target: .all,
                                        bytes: proj.totalCleanableBytes
                                    )
                                } label: {
                                    Label("3가지 임시 파일 한꺼번에 비우기…", systemImage: "trash.slash.fill")
                                }
                                .buttonStyle(.borderedProminent)
                                .disabled(runner.isRunning || proj.totalCleanableBytes == 0)
                            }

                            // ★ Problem #4 Solution: External Drive Source & Output Relinking Box!
                            VStack(alignment: .leading, spacing: 8) {
                                HStack(spacing: 10) {
                                    Image(systemName: proj.isSourceAccessible ? "checkmark.circle.fill" : "exclamationmark.triangle.fill")
                                        .foregroundStyle(proj.isSourceAccessible ? .green : .orange)
                                    VStack(alignment: .leading, spacing: 2) {
                                        Text("촬영 원본 폴더 경로: \(proj.currentSourcePath.isEmpty ? "미지정" : proj.currentSourcePath)")
                                            .font(.caption.weight(.bold))
                                        Text(proj.isSourceAccessible
                                             ? "✓ 현재 원본 영상에 정상 연결되어 있습니다 (재렌더링·파컷 편집 가능)"
                                             : "⚠️ 원본 외장하드가 연결되어 있지 않거나 폴더 위치가 바뀌었습니다. 폴더를 옮겼다면 오른쪽 버튼으로 새 위치를 지정하세요.")
                                            .font(.caption2)
                                            .foregroundStyle(proj.isSourceAccessible ? Color.secondary : Color.orange)
                                    }
                                    Spacer()
                                    Button {
                                        pickAndRelinkSource(for: proj)
                                    } label: {
                                        Label("옮긴 원본 폴더 위치 다시 지정…", systemImage: "folder.badge.gearshape")
                                    }
                                    .buttonStyle(.bordered)
                                    .controlSize(.small)
                                }

                                Divider()

                                HStack(spacing: 10) {
                                    Image(systemName: "externaldrive.fill")
                                        .foregroundStyle(.purple)
                                    VStack(alignment: .leading, spacing: 2) {
                                        Text("외장하드 완성본 보관 폴더: \(proj.externalOutputPath ?? "아직 지정 안 함 (현재 맥 output/ 폴더 사용 중)")")
                                            .font(.caption.weight(.bold))
                                        Text("완성된 영상을 외장하드로 옮긴 뒤 이 버튼으로 폴더를 지정하면, 맥에서 지워도 [보관함]에서 그대로 재생됩니다.")
                                            .font(.caption2)
                                            .foregroundStyle(.secondary)
                                    }
                                    Spacer()
                                    Button {
                                        NSWorkspace.shared.open(store.rootURL.appendingPathComponent("output/\(proj.name)"))
                                    } label: {
                                        Label("맥 완성본 폴더 열기", systemImage: "folder")
                                    }
                                    .buttonStyle(.bordered)
                                    .controlSize(.small)

                                    Button {
                                        pickAndRelinkOutput(for: proj)
                                    } label: {
                                        Label("외장하드로 옮긴 완성본 폴더 연결…", systemImage: "externaldrive.badge.plus")
                                    }
                                    .buttonStyle(.borderedProminent)
                                    .tint(.purple)
                                    .controlSize(.small)
                                }
                            }
                            .padding(10)
                            .background(RoundedRectangle(cornerRadius: 8).fill(Color.primary.opacity(0.04)))

                            // 3 Granular Cleanup Cards + 1 Preserved Info Card
                            HStack(alignment: .top, spacing: 12) {
                                CleanupTargetCard(
                                    title: "① 이전 프록시 (proxies/)",
                                    bytes: proj.cleanableProxiesBytes,
                                    description: "예전 저화질 편집 사본입니다. 이제 원본 직접 연결(P-03)을 쓰므로 지워도 파컷 작업·재렌더에 아무 지장이 없습니다.",
                                    buttonTitle: "프록시만 비우기…",
                                    isDisabled: runner.isRunning || proj.cleanableProxiesBytes == 0
                                ) {
                                    confirmationRequest = CleanConfirmationRequest(
                                        project: proj,
                                        target: .proxies,
                                        bytes: proj.cleanableProxiesBytes
                                    )
                                }

                                CleanupTargetCard(
                                    title: "② 렌더·분석 캐시 (cache/)",
                                    bytes: proj.cleanableCacheBytes,
                                    description: "컷별 임시 렌더 조각입니다. 지워도 언제든 재편집·재렌더가 가능하며, 다음 렌더 때 자동으로 다시 생성됩니다.",
                                    buttonTitle: "렌더 캐시만 비우기…",
                                    isDisabled: runner.isRunning || proj.cleanableCacheBytes == 0
                                ) {
                                    confirmationRequest = CleanConfirmationRequest(
                                        project: proj,
                                        target: .cache,
                                        bytes: proj.cleanableCacheBytes
                                    )
                                }

                                CleanupTargetCard(
                                    title: "③ 로컬 원본 복사본 (media/)",
                                    bytes: proj.cleanableMediaBytes,
                                    description: "맥으로 복사해 온 촬영 원본입니다. ⚠️ 외장하드에 원본이 보관되어 있을 때만 지우세요 (재편집 시 외장하드 필요).",
                                    buttonTitle: "로컬 원본만 비우기…",
                                    isDisabled: runner.isRunning || proj.cleanableMediaBytes == 0
                                ) {
                                    confirmationRequest = CleanConfirmationRequest(
                                        project: proj,
                                        target: .media,
                                        bytes: proj.cleanableMediaBytes
                                    )
                                }

                                VStack(alignment: .leading, spacing: 6) {
                                    HStack {
                                        Image(systemName: "lock.shield.fill")
                                            .foregroundStyle(.green)
                                        Text("영구 보존 기록")
                                            .font(.subheadline.weight(.bold))
                                    }
                                    Text(formatBytes(proj.preservedBytes))
                                        .font(.title3.weight(.bold))
                                        .foregroundStyle(Color.green)
                                    Text("파컷 편집 기록(fcp/), 컷 구성표(edl_*.json), 대본(transcripts/), 취향 기록은 어떤 정리 버튼을 눌러도 절대 지워지지 않습니다.")
                                        .font(.caption2)
                                        .foregroundStyle(.secondary)
                                    Spacer()
                                }
                                .padding(10)
                                .frame(maxWidth: .infinity, alignment: .leading)
                                .background(RoundedRectangle(cornerRadius: 8).fill(Color.green.opacity(0.08)))
                                .overlay(RoundedRectangle(cornerRadius: 8).stroke(Color.green.opacity(0.3), lineWidth: 1))
                            }
                        }
                        .padding(10)
                    }
                }
            }
            .padding(18)
        }
        .alert(item: $confirmationRequest) { req in
            Alert(
                title: Text(req.target.alertTitle(projectName: req.project.name)),
                message: Text(req.target.alertMessage(bytes: req.bytes)),
                primaryButton: .destructive(Text("네, 안내를 확인했고 비우겠습니다")) {
                    runner.runPython(
                        rootURL: store.rootURL,
                        title: "[\(req.project.name)] \(req.target.title)",
                        args: ["0_import_media.py", "--clean", "--clean-target", req.target.rawValue, "--project", req.project.name]
                    ) { _ in
                        store.reloadAll()
                    }
                },
                secondaryButton: .cancel(Text("취소"))
            )
        }
    }

    private func pickAndRelinkSource(for proj: ProjectInfo) {
        let panel = NSOpenPanel()
        panel.title = "[\(proj.name)] 새로 옮긴 촬영 원본 폴더를 선택하세요"
        panel.canChooseDirectories = true
        panel.canChooseFiles = false
        panel.allowsMultipleSelection = false
        guard panel.runModal() == .OK, let u = panel.url else { return }
        runner.runPython(
            rootURL: store.rootURL,
            title: "[\(proj.name)] 촬영 원본 폴더 새 위치 연결 (\(u.path))",
            args: ["tools/relocate_project.py", "--project", proj.name, "--source", u.path]
        ) { _ in
            store.reloadAll()
        }
    }

    private func pickAndRelinkOutput(for proj: ProjectInfo) {
        let panel = NSOpenPanel()
        panel.title = "[\(proj.name)] 외장하드로 옮긴 완성본 영상 폴더를 선택하세요"
        panel.canChooseDirectories = true
        panel.canChooseFiles = false
        panel.allowsMultipleSelection = false
        guard panel.runModal() == .OK, let u = panel.url else { return }
        runner.runPython(
            rootURL: store.rootURL,
            title: "[\(proj.name)] 외장하드 완성본 보관 폴더 연결 (\(u.path))",
            args: ["tools/relocate_project.py", "--project", proj.name, "--output", u.path]
        ) { _ in
            store.reloadAll()
        }
    }
}

struct CleanupTargetCard: View {
    let title: String
    let bytes: Int64
    let description: String
    let buttonTitle: String
    let isDisabled: Bool
    let action: () -> Void

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            Text(title)
                .font(.subheadline.weight(.bold))
                .foregroundStyle(Color.primary)

            Text(formatBytes(bytes))
                .font(.title3.weight(.bold))
                .foregroundStyle(bytes > 0 ? Color.orange : Color.secondary)

            Text(description)
                .font(.caption2)
                .foregroundStyle(.secondary)
                .fixedSize(horizontal: false, vertical: true)

            Spacer()

            Button(role: .destructive, action: action) {
                Text(buttonTitle)
                    .frame(maxWidth: .infinity)
            }
            .buttonStyle(.bordered)
            .controlSize(.small)
            .disabled(isDisabled)
        }
        .padding(10)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(RoundedRectangle(cornerRadius: 8).fill(Color(NSColor.controlBackgroundColor)))
        .overlay(RoundedRectangle(cornerRadius: 8).stroke(Color.primary.opacity(0.1), lineWidth: 1))
    }
}

// MARK: - Bottom Log Drawer + Copyright Bar

struct LogDrawerView: View {
    @EnvironmentObject var runner: PipelineRunner

    var body: some View {
        VStack(spacing: 0) {
            HStack(spacing: 12) {
                if runner.isRunning {
                    ProgressView()
                        .controlSize(.small)
                    Text("실행 중: \(runner.currentTaskTitle)")
                        .font(.caption.weight(.bold))
                        .foregroundStyle(.orange)
                } else {
                    Image(systemName: "terminal")
                        .foregroundStyle(.secondary)
                    Text(runner.currentTaskTitle.isEmpty ? "작업 진행 로그" : "최근 작업: \(runner.currentTaskTitle)")
                        .font(.caption.weight(.semibold))
                }

                Spacer()

                Text(COPYRIGHT_NOTICE)
                    .font(.caption2.weight(.medium))
                    .foregroundStyle(.secondary)

                if runner.isRunning {
                    Button(role: .destructive) {
                        runner.stopCurrentTask()
                    } label: {
                        Label("작업 중단", systemImage: "stop.circle.fill")
                            .font(.caption)
                    }
                    .buttonStyle(.borderedProminent)
                    .controlSize(.small)
                }

                Button("로그 지우기") {
                    runner.clearLog()
                }
                .font(.caption)
                .buttonStyle(.borderless)

                Button {
                    runner.showLogDrawer.toggle()
                } label: {
                    Label(runner.showLogDrawer ? "접기" : "펼치기", systemImage: runner.showLogDrawer ? "chevron.down" : "chevron.up")
                        .font(.caption)
                }
                .buttonStyle(.borderless)
            }
            .padding(.horizontal, 14)
            .padding(.vertical, 6)
            .background(Color(NSColor.windowBackgroundColor))

            if runner.showLogDrawer {
                ScrollViewReader { proxy in
                    ScrollView {
                        Text(runner.logText)
                            .font(.system(size: 11, design: .monospaced))
                            .textSelection(.enabled)
                            .frame(maxWidth: .infinity, alignment: .leading)
                            .padding(10)
                            .id("BOTTOM")
                    }
                    .frame(height: 120)
                    .background(Color.black.opacity(0.88))
                    .foregroundStyle(Color.green.opacity(0.92))
                    .onChange(of: runner.logText) { _, _ in
                        proxy.scrollTo("BOTTOM", anchor: .bottom)
                    }
                }
            }
        }
    }
}

// MARK: - New Project Sheet

struct NewProjectSheet: View {
    @EnvironmentObject var store: ProjectStore
    @EnvironmentObject var runner: PipelineRunner
    @Environment(\.dismiss) var dismiss

    @State private var sourceFolderPath: String = ""
    @State private var customProjectName: String = ""
    @State private var selectedPreset: PresetKind = .vlog
    @State private var selectedGroup: String = "기본 프로젝트"
    @State private var copyToLocal: Bool = true
    @State private var sortByTime: Bool = true

    var body: some View {
        VStack(alignment: .leading, spacing: 16) {
            HStack {
                Text("새 촬영 폴더 가져와서 시작하기")
                    .font(.title2.weight(.bold))
                Spacer()
                Text(COPYRIGHT_SHORT)
                    .font(.caption)
                    .foregroundStyle(.secondary)
            }

            GroupBox("1. 촬영 원본 폴더 선택") {
                VStack(alignment: .leading, spacing: 8) {
                    HStack {
                        TextField("/Volumes/외장하드/폴더 경로", text: $sourceFolderPath)
                            .textFieldStyle(.roundedBorder)
                        Button("폴더 찾아보기…") {
                            let panel = NSOpenPanel()
                            panel.canChooseDirectories = true
                            panel.canChooseFiles = false
                            panel.allowsMultipleSelection = false
                            if panel.runModal() == .OK, let u = panel.url {
                                sourceFolderPath = u.path
                                if customProjectName.isEmpty {
                                    customProjectName = u.lastPathComponent
                                }
                            }
                        }
                    }
                    HStack {
                        Text("프로젝트 이름:")
                            .font(.caption)
                        TextField("비워두면 폴더 이름 그대로 사용", text: $customProjectName)
                            .textFieldStyle(.roundedBorder)
                        Picker("그룹", selection: $selectedGroup) {
                            ForEach(store.groupsConfig.groups, id: \.self) { g in
                                Text(g).tag(g)
                            }
                        }
                        .frame(width: 170)
                    }
                }
                .padding(8)
            }

            GroupBox("2. 첫 번째로 만들 영상 구도(프리셋) 및 복사 방식") {
                VStack(alignment: .leading, spacing: 10) {
                    Picker("영상 종류", selection: $selectedPreset) {
                        ForEach(PresetKind.allCases) { p in
                            Text(p.title).tag(p)
                        }
                    }
                    .pickerStyle(.radioGroup)

                    Divider()

                    Toggle("원본을 맥 내부(media/)로 안전하게 복사해서 빠르게 작업하기 (권장 — P-03)", isOn: $copyToLocal)
                    Toggle("촬영 시각 기준으로 정렬하기 (해제 시 파일명 순)", isOn: $sortByTime)
                }
                .padding(8)
            }

            HStack {
                Spacer()
                Button("취소") {
                    dismiss()
                }
                Button {
                    let src = sourceFolderPath.trimmingCharacters(in: .whitespacesAndNewlines)
                    guard !src.isEmpty else { return }
                    let pName = customProjectName.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
                        ? URL(fileURLWithPath: src).lastPathComponent
                        : customProjectName.trimmingCharacters(in: .whitespacesAndNewlines)
                    store.moveProject(pName, toGroup: selectedGroup)
                    store.selectedPreset = selectedPreset

                    var args = ["auto_edit.py", src, "--preset", selectedPreset.rawValue, "--sort", sortByTime ? "time" : "name", "--project", pName]
                    if !copyToLocal {
                        args.append("--direct")
                    }
                    dismiss()
                    runner.runPython(
                        rootURL: store.rootURL,
                        title: "새 영상 가져오기 및 자동 분석 (\(pName))",
                        args: args
                    ) { _ in
                        store.reloadAll()
                    }
                } label: {
                    Label("가져오기 및 자동 분석 시작", systemImage: "play.fill")
                }
                .buttonStyle(.borderedProminent)
                .disabled(sourceFolderPath.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty)
            }
        }
        .padding(22)
        .frame(width: 580)
    }
}

// MARK: - BGM Library Picker & Audio Preview Sheet

struct BgmPickerSheetView: View {
    @EnvironmentObject var store: ProjectStore
    @EnvironmentObject var runner: PipelineRunner
    @Environment(\.dismiss) var dismiss

    @Binding var selectedBgmPath: String
    let currentAppliedBgm: String?
    let hasExistingDraft: Bool
    let onApplyImmediately: (String) -> Void

    @State private var searchText: String = ""
    @State private var moodFilter: String = "all"
    @State private var onlyInstrumental: Bool = false

    private let moodOptions: [(id: String, label: String)] = [
        ("all", "전체"),
        ("emotional", "감성·잔잔"),
        ("chill", "편안·일상"),
        ("upbeat", "신남·경쾌"),
        ("funny", "귀여움·유쾌"),
        ("cinematic", "영화 같은"),
        ("epic", "웅장·하이라이트")
    ]

    var filteredTracks: [BgmTrackItem] {
        store.bgmTracks.filter { t in
            if moodFilter != "all" && t.mood.lowercased() != moodFilter {
                return false
            }
            if onlyInstrumental && t.hasVocal == true {
                return false
            }
            let q = searchText.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
            if !q.isEmpty {
                return t.relativePath.lowercased().contains(q) || t.moodKorean.lowercased().contains(q)
            }
            return true
        }
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 14) {
            HStack {
                VStack(alignment: .leading, spacing: 3) {
                    Label("배경음악(BGM) 들어보고 직접 고르기 (\(store.bgmTracks.count)곡)", systemImage: "headphones")
                        .font(.title3.weight(.bold))
                    Text("▶️ 미리듣기 버튼으로 음악을 들어보고, 이 영상에 쓸 곡을 직접 지정하거나 새 MP3/WAV 파일을 추가하세요.")
                        .font(.caption)
                        .foregroundStyle(.secondary)
                }
                Spacer()

                Button {
                    addNewBgmFiles()
                } label: {
                    Label("+ 내 음악 파일(.mp3/.wav) 추가…", systemImage: "plus.circle.fill")
                }
                .buttonStyle(.bordered)

                Button("닫기") {
                    store.stopBgmPreview()
                    dismiss()
                }
                .keyboardShortcut(.cancelAction)
            }

            HStack(spacing: 10) {
                HStack(spacing: 5) {
                    ForEach(moodOptions, id: \.id) { opt in
                        Button {
                            moodFilter = opt.id
                        } label: {
                            Text(opt.label)
                                .font(.caption.weight(.semibold))
                                .padding(.horizontal, 10)
                                .padding(.vertical, 5)
                                .background(
                                    Capsule().fill(moodFilter == opt.id ? Color.pink : Color(NSColor.controlBackgroundColor))
                                )
                                .foregroundStyle(moodFilter == opt.id ? Color.white : Color.primary)
                        }
                        .buttonStyle(.plain)
                    }
                }

                Divider().frame(height: 18)

                Toggle("🎹 보컬 없는 연주곡만", isOn: $onlyInstrumental)
                    .font(.caption.weight(.semibold))

                Spacer()

                TextField("곡 이름·앨범 검색…", text: $searchText)
                    .textFieldStyle(.roundedBorder)
                    .frame(width: 210)
            }

            Divider()

            ScrollView {
                LazyVStack(spacing: 6) {
                    // AI 자동 선곡 옵션 카드
                    HStack {
                        Image(systemName: "wand.and.stars")
                            .foregroundStyle(Color.accentColor)
                        VStack(alignment: .leading, spacing: 2) {
                            Text("🤖 AI 자동 선곡 (분위기·대사 유무·길이에 맞춰 자동 추천)")
                                .font(.subheadline.weight(.bold))
                            Text("특정 곡을 고정하지 않고 프리셋 분위기에 맞는 최적의 곡을 자동 선택합니다.")
                                .font(.caption)
                                .foregroundStyle(.secondary)
                        }
                        Spacer()
                        Button("자동 선곡 사용") {
                            store.stopBgmPreview()
                            onApplyImmediately("")
                            dismiss()
                        }
                        .buttonStyle(.bordered)
                    }
                    .padding(10)
                    .background(RoundedRectangle(cornerRadius: 8).fill(Color.accentColor.opacity(0.08)))

                    ForEach(filteredTracks) { track in
                        let isPreviewing = (store.previewingBgmPath == track.relativePath)
                        let isCurrent = (selectedBgmPath == track.relativePath) || (selectedBgmPath.isEmpty && currentAppliedBgm == track.relativePath)

                        HStack(spacing: 12) {
                            Button {
                                store.toggleBgmPreview(track)
                            } label: {
                                Label(isPreviewing ? "정지" : "미리듣기", systemImage: isPreviewing ? "stop.circle.fill" : "play.circle.fill")
                                    .font(.subheadline.weight(.bold))
                                    .frame(width: 82)
                            }
                            .buttonStyle(.borderedProminent)
                            .tint(isPreviewing ? .orange : .pink)
                            .controlSize(.small)

                            VStack(alignment: .leading, spacing: 3) {
                                HStack(spacing: 6) {
                                    Text(track.title)
                                        .font(.subheadline.weight(.bold))
                                    Text("[\(track.folder)]")
                                        .font(.caption)
                                        .foregroundStyle(.secondary)
                                    if isCurrent {
                                        Text("현재 선택됨")
                                            .font(.caption2.weight(.bold))
                                            .padding(.horizontal, 6)
                                            .padding(.vertical, 2)
                                            .background(Capsule().fill(Color.green))
                                            .foregroundStyle(.white)
                                    }
                                }

                                HStack(spacing: 10) {
                                    Text(track.moodKorean)
                                        .font(.caption2.weight(.semibold))
                                        .padding(.horizontal, 6)
                                        .padding(.vertical, 1)
                                        .background(Capsule().fill(Color.pink.opacity(0.14)))
                                        .foregroundStyle(Color.pink)

                                    Text(track.vocalLabel)
                                        .font(.caption2)
                                        .foregroundStyle(.secondary)

                                    Text("⏱ \(track.durationString)")
                                        .font(.caption2)
                                        .foregroundStyle(.secondary)

                                    if track.bpm > 0 {
                                        Text("🥁 \(track.bpm) BPM")
                                            .font(.caption2)
                                            .foregroundStyle(.secondary)
                                    }
                                }
                            }

                            Spacer()

                            Button {
                                store.stopBgmPreview()
                                onApplyImmediately(track.relativePath)
                                dismiss()
                            } label: {
                                Text(hasExistingDraft ? "이 곡으로 즉시 적용" : "이 곡 선택")
                                    .font(.caption.weight(.bold))
                            }
                            .buttonStyle(.borderedProminent)
                            .tint(isCurrent ? .green : .accentColor)
                        }
                        .padding(10)
                        .background(
                            RoundedRectangle(cornerRadius: 8)
                                .fill(isPreviewing ? Color.orange.opacity(0.12) : (isCurrent ? Color.green.opacity(0.10) : Color(NSColor.controlBackgroundColor)))
                        )
                        .overlay(
                            RoundedRectangle(cornerRadius: 8)
                                .stroke(isCurrent ? Color.green.opacity(0.5) : Color.primary.opacity(0.08), lineWidth: 1)
                        )
                    }
                }
                .padding(.vertical, 4)
            }
        }
        .padding(20)
        .frame(width: 860, height: 600)
    }

    private func addNewBgmFiles() {
        let panel = NSOpenPanel()
        panel.title = "배경음악(BGM) 라이브러리에 추가할 음악 파일 선택 (.mp3, .wav, .m4a)"
        panel.canChooseFiles = true
        panel.canChooseDirectories = false
        panel.allowsMultipleSelection = true
        guard panel.runModal() == .OK, !panel.urls.isEmpty else { return }

        let bgmDir = store.rootURL.appendingPathComponent("bgm")
        for u in panel.urls {
            let dst = bgmDir.appendingPathComponent(u.lastPathComponent)
            if !FileManager.default.fileExists(atPath: dst.path) {
                try? FileManager.default.copyItem(at: u, to: dst)
            }
        }
        runner.runPython(
            rootURL: store.rootURL,
            title: "새로 추가한 BGM 음악 자동 분류 및 박자 분석",
            args: ["bgm_library.py", "scan"]
        ) { _ in
            store.loadBgmLibrary()
        }
    }
}
