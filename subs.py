"""자막 정확도: glossary.txt 기반 교정, Whisper 환청 제거, 사용자가 고친 SRT 반영(Whisper 재실행 없음).

glossary.txt — 공통(프로젝트 루트)과 프로젝트별(workspace/{프로젝트}/glossary.txt)을 합쳐 씀. 한 줄에 하나:
    콜로세움                      ← 고유명사 (Whisper 힌트 + 비슷한 오타 자동 교정)
    콜로세움 = 콜로세옴, 골로세움  ← 정답 = 오인식들 (그대로 바꿈)
    은주 = 연주?                   ← 끝에 ?: 다른 뜻일 수 있는 낱말. 이름 조사(야·가·는·도…)가 붙을 때만 바꾸고
                                     나머지(연주한다·연주회 등)는 그대로 두고 '확인 필요'로 표시
    !고춧가루                     ← 이 문구만 있는 자막은 환청으로 버림
    -냐리                         ← 뒤붙이(정상 말): 이 말로 끝나는 낱말은 비슷한 고유명사로 바꾸지 않음.
                                     고유명사로 등록된 낱말(아빠냐리 등)이 아니면 '확인 필요'로 표시
    ?흰야리                       ← 바꾸지 않고 '확인 필요'로만 표시 (무엇인지 모르는 말)
    # 주석
"""
import difflib
import json
import re
import unicodedata

from common import ROOT, WS, load_json

GLOSSARY = ROOT / "glossary.txt"  # 공통. 프로젝트별은 WS / "glossary.txt"
FIXES = WS / "subtitle_fixes.json"
# 음악·무음 구간에서 Whisper가 자주 지어내는 문구. 자막 전체가 이 문구뿐이고, 그 구간이 음악이거나
# Whisper 무음 확률이 높을 때만 버린다. 그 밖에는 진짜 인사·축사일 수 있어 남기고 '확인 필요'로 표시
HALLUCINATIONS = ["아멘", "감사합니다", "시청해주셔서 감사합니다", "시청해 주셔서 감사합니다", "구독과 좋아요",
                  "구독 좋아요 부탁드립니다", "좋아요와 구독", "MBC 뉴스", "자막 제공", "한글자막", "다음 영상에서 만나요"]
NO_SPEECH = 0.5  # Whisper 무음 확률이 이 이상이면 '말 아님'으로 봄
FUZZY = 0.80  # 고유명사와 자모 단위로 이 이상 비슷하면 교정 (부라누 → 부라노)
# '?' 오인식(다른 뜻일 수 있는 낱말)을 이름으로 볼 뒤붙이 — 이 경우에만 바꿈 (연주야 → 은주야, 연주한다 → 그대로 + 확인 필요)
NAME_TAILS = {"", "야", "아", "이", "가", "는", "은", "도", "랑", "이랑", "한테", "에게", "의", "를", "을", "이가", "이는",
              "이도", "이한테", "이의", "이를", "네", "이네", "씨", "님", "닮은", "이야", "이에요", "예요"}


def _similar(a, b):
    """한글을 자모로 풀어서 비교 (글자 단위면 세 글자 중 하나만 틀려도 0.67)."""
    return difflib.SequenceMatcher(None, unicodedata.normalize("NFD", a), unicodedata.normalize("NFD", b)).ratio()


def _key(text):
    return re.sub(r"[\s.,!?~…·'\"]+", "", text)


def load_glossary(path=None):
    """→ (용어 목록, {오인식: 정답}, 환청 문구 목록). path를 안 주면 공통 + 현재 프로젝트 glossary."""
    terms, wrong, halluc = [], {}, list(HALLUCINATIONS)
    for path in [path] if path else [GLOSSARY, WS / "glossary.txt"]:
        if not path.exists():
            continue
        for line in path.read_text().splitlines():
            line = line.split("#", 1)[0].strip()
            if not line:
                continue
            if line.startswith("!"):
                halluc.append(line[1:].strip())
            elif "=" in line:
                right, bad = line.split("=", 1)
                terms.append(right.strip())
                for b in (x.strip() for x in bad.split(",")):
                    if b:  # '연주?' → 키 '?연주': 이름 조사가 붙을 때만 바꿈
                        wrong["?" + b[:-1].strip() if b.endswith("?") else b] = right.strip()
            else:
                terms.append(line)
    return terms, wrong, halluc


def whisper_prompt(path=None):
    """Whisper initial_prompt: 고유명사를 미리 보여 주면 그 철자로 받아 적을 확률이 올라감."""
    terms = [t for t in load_glossary(path)[0] if t[0] not in "-?"]
    return ", ".join(terms)[:400] or None


def is_hallucination(text, halluc):
    k = _key(text)
    if not k:
        return True
    for h in halluc:
        hk = _key(h)
        if hk and k.replace(hk, "") == "":  # 그 문구만, 또는 그 문구의 반복
            return True
    return False


def repeated_noise(text):
    """'1,1,1,…', '롤, 롤, 롤…'처럼 같은 낱말만 되풀이한 Whisper 잡음 (음악·무음 구간에서 자주 나옴)."""
    words = re.findall(r"\w+", text)
    return len(words) > 6 and len(set(words)) <= 3


def correct(text, terms, wrong):
    """사전 교정 → (교정된 문장, [(원래, 바꾼 것)], [확인 필요 이유])."""
    changes, checks = [], []
    for key, right in wrong.items():
        if not key.startswith("?"):
            continue
        bad, words = key[1:], text.split(" ")
        for i, w in enumerate(words):
            if bad not in w:
                continue
            head, _, tail = w.partition(bad)
            if not head and tail.strip(".,!?~…'\"") in NAME_TAILS:
                words[i] = right + tail
                changes.append((w, words[i]))
            else:
                checks.append(f"'{w}' — {right}일 수 있음(다른 뜻일 수 있어 그대로 둠)")
        text = " ".join(words)
    for bad, right in wrong.items():
        if bad.startswith("?"):
            continue
        # 정답이 오인식을 품고 있으면(빠냐리 → 아빠냐리) 낱말 첫머리에서만 바꿈 — '아빠냐리'가 '아아빠냐리'가 되지 않게
        pat = (r"(?<![가-힣])" if bad in right else "") + re.escape(bad)
        if re.search(pat, text):
            text = re.sub(pat, right, text)
            changes.append((bad, right))
    suf = [t[1:] for t in terms if t.startswith("-")]
    flag = [t[1:] for t in terms if t.startswith("?")]
    names = [t for t in terms if t[0] not in "-?"]
    words = text.split(" ")
    for i, w in enumerate(words):
        bare = w.strip(".,!?~…'\"")
        if any(x in bare for x in suf + flag):  # 가족 추임새 등: 바꾸지 않음. 등록된 낱말이 아니면 확인 필요
            if not any(bare.startswith(t) and bare[len(t):] in NAME_TAILS for t in names if any(t.endswith(x) for x in suf)):
                checks.append(f"'{w}' — 무엇인지 확실하지 않은 말(바꾸지 않음)")
            continue
        for t in names:
            if len(t) < 3 or t in w or len(w) < len(t):  # 더 짧은 낱말은 비교 안 함 (은주야 → 은주냐리 오교정 방지)
                continue
            head = w[:len(t)]  # 조사가 붙은 낱말: 앞부분만 비교 (콜로세옴에서 → 콜로세움에서)
            if _similar(head, t) >= FUZZY:
                words[i] = t + w[len(t):]
                changes.append((w, words[i]))
                break
    return " ".join(words), changes, checks


def segments(clip_id, glossary=None, fixes=None, log=None, music=None, dropped=None):
    """정리된 대본: 사용자 수정 > 사전 교정. 환청 문구는 음악·무음 구간일 때만 빼고(dropped에 모음),
    아니면 남기되 check(확인 필요 이유)를 붙인다. music(s) → 'music' | 'silence' | None. [{start, end, text, check?}]"""
    terms, wrong, halluc = load_glossary(glossary)
    fixes = (load_json(FIXES, {}) if fixes is None else fixes).get(clip_id, {})
    out = []
    for s in load_json(WS / "transcripts" / f"{clip_id}.json", []):
        k = f"{s['start']:.2f}"
        if k in fixes:  # 사용자가 SRT에서 고친 문장 (빈 문자열 = 지움)
            if fixes[k]:
                out.append({**s, "text": fixes[k], "fixed": True})
            continue
        check = None
        if is_hallucination(s["text"], halluc):
            nsp = s.get("no_speech_prob")
            kind = music(s) if music else None
            if kind or (nsp is not None and nsp >= NO_SPEECH):
                why = {"music": "음악 구간", "silence": "무음 구간"}.get(kind) or f"Whisper 무음 확률 {nsp:.2f}"
                if log is not None:
                    log.append(f"환청 제거 {clip_id} {s['start']:.1f}s ({why}): {s['text'].strip()}")
                if dropped is not None:
                    dropped.append({**s, "why": why})
                continue
            check = "환청으로 자주 나오는 문구지만 음악·무음 구간이 아니라 남김" + \
                    (f" (Whisper 무음 확률 {nsp:.2f})" if nsp is not None else " (무음 확률 기록 없음)")
        text, ch, maybe = correct(s["text"].strip(), terms, wrong)
        if ch and log is not None:
            log.append(f"사전 교정 {clip_id} {s['start']:.1f}s: " + ", ".join(f"{a}→{b}" for a, b in ch))
        check = "; ".join(x for x in (check, *maybe) if x) or None
        out.append({**s, "text": text, **({"check": check} if check else {})})
    return out


def parse_srt(path):
    """→ [(시작초, 끝초, 문장)]"""
    def sec(t):  # 00:01:02,345
        h, m, rest = t.strip().split(":")
        s, ms = rest.split(",")
        return int(h) * 3600 + int(m) * 60 + int(s) + int(ms) / 1000

    out = []
    for block in re.split(r"\n\s*\n", path.read_text().strip()):
        lines = block.strip().splitlines()
        if len(lines) >= 2 and "-->" in lines[1]:
            a, b = lines[1].split("-->")
            out.append((sec(a), sec(b), "\n".join(lines[2:])))
    return out


def import_srt_edits(srt_path, map_path=None):
    """사용자가 고친 SRT를 빌드 때 함께 저장한 매핑(*.map.json)과 시간으로 맞춰, 바뀐 문장만 대본 단위 수정으로 저장.
    다음 빌드부터 EDL이 바뀌어도 같은 대본 문장에 적용된다. → 바뀐 개수"""
    map_path = map_path or srt_path.with_suffix(".map.json")
    if not map_path.exists():
        raise SystemExit(f"매핑 파일 없음: {map_path} (빌드가 SRT와 함께 만든 파일이 같은 폴더에 있어야 함)")
    entries = json.loads(map_path.read_text())  # dropped=True: 환청으로 버린 문장 → SRT에 다시 적으면 되살림
    fixes, n = load_json(FIXES, {}), 0
    edited = parse_srt(srt_path)
    for s, e, text in edited:
        best = max(entries, key=lambda m: min(e, m["end"]) - max(s, m["start"]), default=None)
        if best is None or min(e, best["end"]) - max(s, best["start"]) <= 0:
            continue
        new = " ".join(text.split())
        if best.get("dropped") or new != " ".join(best["text"].split()):
            fixes.setdefault(best["clip_id"], {})[best["seg"]] = new
            n += 1
    gone = [m for m in entries if not m.get("dropped")
            and not any(min(e, m["end"]) - max(s, m["start"]) > 0 for s, e, _ in edited)]
    for m in gone:  # SRT에서 지운 자막은 빈 문장으로 기록 → 다음부터 안 나옴
        fixes.setdefault(m["clip_id"], {})[m["seg"]] = ""
        n += 1
    FIXES.write_text(json.dumps(fixes, ensure_ascii=False, indent=1))
    return n
