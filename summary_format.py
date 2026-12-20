"""모델이 작성한 핵심 내용과 전사 메타정보를 기존 요약 마크다운으로 조립한다."""
import html
import math
import re

import brief_rebuild


def _seconds(value) -> float:
    try:
        n = float(value)
        return n if math.isfinite(n) and n > 0 else 0
    except (TypeError, ValueError):
        return 0


def header(meta: dict, fallback_title: str) -> str:
    """전사에 있는 값만 사용한다. 로컬 음원은 파일명이 제목이 될 수 있다."""
    title = meta.get("title") or meta.get("source_file") or fallback_title
    date = str(meta.get("upload_date") or "")
    date = re.sub(r"^(\d{4})(\d{2})(\d{2})$", r"\1-\2-\3", date)
    hours, rem = divmod(round(_seconds(meta.get("duration"))), 3600)
    minutes, seconds = divmod(rem, 60)
    length = f"{hours}:{minutes:02}:{seconds:02}" if hours else f"{minutes:02}:{seconds:02}"
    rows = [
        ("제목", title),
        ("업로더", meta.get("uploader") or meta.get("channel")),
        ("날짜", date),
        ("길이", length if hours or rem else ""),
        ("URL", meta.get("webpage_url")),
    ]
    lines = [f"# {title}", "", "## 1. 메타정보", "", "| 항목 | 내용 |", "| --- | --- |"]
    for key, value in rows:
        if value:
            cell = str(value).replace("|", r"\|")
            lines.append(f"| {key} | {cell} |")
    return "\n".join(lines) + "\n\n"


_NOTE = re.compile(r"^[ \t]*(?:[-*] +)?\[각주\][ \t]*([^|\n]+)\|(.+)$")


def render_notes(text: str) -> str:
    """같은 단락의 연속된 각주만 묶는다. 기존 HTML, 코드 예제는 그대로 둔다."""
    if "[각주]" not in text:
        return text
    out, notes = [], []
    seen = set()
    fence = ""

    def flush():
        if out and out[-1].strip():
            out.append("")
        out.extend(['<div class="term-notes">', *notes, "</div>", ""])
        notes.clear()

    for line in text.split("\n"):
        stripped = line.strip()
        if stripped.startswith(('```', '~~~')):
            if not fence:
                fence = stripped[:3]
            elif stripped.startswith(fence):
                fence = ""
        match = None if fence else _NOTE.fullmatch(line)
        if match:
            label, definition = (s.strip() for s in match.groups())
            if label and definition:
                if (label, definition) not in seen:
                    seen.add((label, definition))
                    notes.append('<p class="term-note">* <strong>'
                                 + html.escape(label, quote=False) + "</strong> — "
                                 + html.escape(definition, quote=False) + "</p>")
                continue
        if notes:
            if not stripped:
                continue
            flush()
        out.append(line)
    if notes:
        flush()
    return "\n".join(out)


_TIME = re.compile(r"\[(?:(\d{1,2}):(?=\d\d:))?([0-5]?\d):([0-5]\d)\]$")


def inspect_body(text: str, meta: dict) -> tuple[str, list[str]]:
    """본문이 전혀 없는 응답만 거부한다. 나머지 구조 오류는 경고로 돌려준다."""
    main = brief_rebuild.BODY_HEAD_RE.search(text)
    if not main:
        return "", ["핵심 내용 머리글 누락"]
    # 구형 프롬프트가 생성한 제목·메타정보·한눈 요약은 새로 조립한다.
    body = text[main.start():]
    content = brief_rebuild.NEXT_H2_RE.split(text[main.end():], maxsplit=1)[0]
    visible = brief_rebuild._NOISE_RE.sub("", content)
    if not re.sub(r"^#+[ \t].*$", "", visible, flags=re.M).strip():
        return "", ["핵심 내용 본문 누락"]
    sections = brief_rebuild.SUBHEAD_RE.split(visible)
    count = len(sections) // 2
    issues = []
    if not 3 <= count <= 10:
        issues.append(f"소제목 {count}개")
    start = _seconds(meta.get("clip_start"))
    duration = _seconds(meta.get("duration"))
    previous = -1
    for i in range(count):
        heading, paragraph = sections[2 * i + 1:2 * i + 3]
        if not paragraph.strip():
            issues.append(f"{i + 1}번 빈 섹션")
        match = _TIME.search(heading)
        if not match:
            issues.append(f"{i + 1}번 시각 형식 오류 또는 누락")
            continue
        h, m, s = map(int, match.groups("0"))
        sec = 3600 * h + 60 * m + s
        if not heading[:match.start()].strip():
            issues.append(f"{i + 1}번 소제목 누락")
        if sec <= previous:
            issues.append(f"{i + 1}번 시각 중복 또는 역순")
        if sec < start or (duration and sec >= start + duration):
            issues.append(f"{i + 1}번 전사 범위 밖")
        previous = sec
    return body, issues
