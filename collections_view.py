"""영상 모음 — 한 행사·시리즈 영상만 따로 모아 일자별·시간순으로 고르는 페이지(2026-11-19 사용자 지시
'포츈500 포럼건 영상들만 따로 모아서, 선택해서 볼 수 있는 페이지').

모음은 아래 `COLLECTIONS`에 한 줄씩 둔다. 영상은 제목에 `match` 문구가 들어간 것을 이력(items)과 처리 큐
(watch_queue, 아직 처리 전·실패)에서 모은다. 순서는 생중계 시작 시각(yt-dlp `release_timestamp`, 없으면
`timestamp`)을 행사 현지 시간대(`tz`)로 바꿔 일자별로 묶는다 — 이력에는 게시일(날짜)밖에 없어 같은 날
세션끼리 순서를 정할 수 없기 때문이다. 시각은 영상마다 한 번 받아 `res/collections/<slug>.json`에 둔다
(백그라운드, 한 번에 한 모음만). 시각을 아직 모르면 게시일로 그날 맨 뒤에 둔다.
"""
from __future__ import annotations

import json
import os
import re
import threading
from datetime import date, datetime, timezone
from zoneinfo import ZoneInfo

import db
import yt_core

COLLECTIONS = {
    "fortune500-2026": {
        "title": "Fortune 500 Innovation Forum 2026",
        "subtitle": "디트로이트 · 2026년 11월 16~17일",
        "match": "Fortune 500 Innovation Forum 2026",
        "playlist": "https://www.youtube.com/playlist?list=PLSzQpLyHTG60",
        "tz": "America/Detroit",
        "public": True,       # 공개 사본(collection_publish.py)을 만들어 R2에 올린다(2026-11-19 사용자 지시)
        "start": "2026-11-16",
    },
    "tomorrowx-2026": {
        "title": "TomorrowX Summit 2026",
        "subtitle": "오스틴 Moody Center · 2026년 11월 17~18일",
        "match": "TomorrowX Summit",
        "tail": "TomorrowX",        # 짧은 제목에서 떼는 꼬리 — '| TomorrowX'로만 끝나는 제목도 있다(Marc Rowan)
        # 제목에 행사 이름이 없거나 다른 영상(공식 재생목록에 있는 강연) — 2026-11-20 사용자 지시 "투모로x 큐에 넣어"
        "include": ("dTA7PUyKTCA", "2gdr2rt77l0"),   # Astera Labs Jitendra Mohan, Apollo Marc Rowan
        "playlist": "https://www.youtube.com/playlist?list=PLVfiEuj8EJp8",
        "tz": "America/Chicago",
        "start": "2026-11-17",
        "public": True,       # 공개 사본(2026-11-20 사용자 지시 "투모로x도 공개해줘")
        # 편집본이 행사 뒤 며칠에 걸쳐 올라와 업로드 시각으로는 일차가 틀린다 — 공식 일정표(tomorrowxsummit.com)의
        # 무대 시각(현지)을 적는다. 여기 없는 영상은 업로드 시각으로 두고 카드에 '업로드'라고 표시한다.
        "schedule": {
            "OmEfHDQ3B6c": "2026-11-17 08:30",   # 오프닝(Gavin Baker·Ron Biscardi·Antonio Gracias)
            "DXhcN9aaUFw": "2026-11-17 08:45",   # Brad Gerstner
            "_SFAGMYj1JE": "2026-11-17 09:10",   # David Solomon
            "MtFNcfB4JEU": "2026-11-17 09:40",   # Lisa Su
            "9RFkGYaa1nI": "2026-11-17 10:10",   # Matthew McConaughey × Guy Oseary
            "6r3D-CMJkuI": "2026-11-17 10:35",   # Stan Druckenmiller
            "mwqV1Gpgcyg": "2026-11-17 11:00",   # Michael Dell
            "V-Hqi1DNzbE": "2026-11-17 11:25",   # Dina Powell McCormick
            "dTA7PUyKTCA": "2026-11-17 11:55",   # Jitendra Mohan(Astera Labs)
            "Ed1V9Xz89Ic": "2026-11-17 12:20",   # Guillermo Rauch
            "ufMUsXzT7qc": "2026-11-17 12:40",   # Lin Qiao(Fireworks)
            "UTueSKjzdto": "2026-11-17 13:10",   # Bret Johnsen
            "2gdr2rt77l0": "2026-11-17 13:40",   # Marc Rowan(Apollo)
            "AzJE-JfSVDQ": "2026-11-17 14:05",   # Andrew Feldman(Cerebras)
            "4xDFP2V9WDA": "2026-11-17 14:30",   # Vibhav Altekar(Saronic)
            "81WSxaPfxSA": "2026-11-17 14:50",   # Brian Armstrong(Coinbase)
            "5Q7ZWzznzb8": "2026-11-17 15:35",   # Keller Rinaudo Cliffton(Zipline)
            "aQJdIuVB6AU": "2026-11-17 16:15",   # Dylan Field(Figma)
            "qtrgNfXVm7Y": "2026-11-17 17:05",   # Chase Lochmiller(Crusoe)
            "vxcX6kMpB1Q": "2026-11-18 08:45",   # Laura Harrison(Valor) '20 Watts: Lessons from SpaceX and Tesla'
            "tSpz-Fq_yNc": "2026-11-18 09:10",   # Jon Gray(Blackstone)
            "paMsNoG_hi8": "2026-11-18 13:40",   # Travis Kalanick
            "DY8clym2-jQ": "2026-11-18 17:30",   # Elon Musk(화상)
        },
    },
    # NYT DealBook Summit 2026(2026-11-22 사용자 지시 '팔머영상 포함해서 전부 큐에 넣어'). 공식 영상 제목에 행사 이름이
    # 없어 match는 어느 제목에도 없는 문구로 두고 include로만 모은다(다른 채널 재업로드본 — 예: Palmer Luckey #2149 — 은 넣지 않는다).
    # 하루 행사인데 세션별 무대 시각이 공개되지 않아 one_day로 한 날에 묶고 시각은 표시하지 않는다(업로드 순서대로).
    "dealbook-2026": {
        "title": "NYT DealBook Summit 2026",
        "subtitle": "뉴욕 Jazz at Lincoln Center · 2026년 11월 18일",
        "match": "DealBook Summit 2026",
        "include": (
            "zWeT91uH7LI",   # Elon Musk Says He’s ‘Not MAGA’,
            "J5EA7QeBm8k",   # Why Sam Altman and Greg Brockman Say Humans Must Stay in Control of AI,
            "2Jqn1GxyZbc",   # How David Ellison Thinks CBS Can Earn Trust Back,
            "xS9eltccFAY",   # Can Zohran Mamdani Fix the Cost of Living in New York City?,
            "MsZmV9wzEZ8",   # Satya Nadella on the New Algorithm,
            "QARxiqCkJF4",   # Palmer Luckey on War 2.0,
            "r9tBI340-vA",   # Christine Lagarde on the New Global Order,
            "7_h1U2ghPCs",   # Coplan, Friedman and Tenev on the Gamble,
            "NXW-vPOc3SM",   # Artificial Intelligence and the A.G.I. Horizon,
            "K23EnNX67QA",   # 2026 Midterm Elections and a Look Toward 2028,
            "N7ItdxGLzao",   # Hailey Bieber on Why She Decided to Sell Rhode,
            "aIYbaGKMKQw",   # Open Source’s Trillion-Dollar Bet | Dell Sponsored Session,
        ),
        "tz": "America/New_York",
        "start": "2026-11-18",
        "one_day": "2026-11-18",
    },
    # Semafor 'Silicon Valley & The World'(2026-11-21 사용자 지시 '이거 재생목록도 불러와서 정리해줘').
    # 공식 재생목록 60개 = 생중계 구간(일부 '일부 공개')과 편집 공개본. 같은 세션이 두 번 올라온 8쌍은 공개본만 큐에 넣고,
    # 공개본엔 생중계 시작 시각이 없어 생중계 구간의 시작 시각(현지)을 schedule에 적는다. 삭제된 1개(vBsqIfl0b88)는 뺀다.
    "semafor-svw-2026": {
        "title": "Semafor Silicon Valley & The World 2026",
        "subtitle": "Semafor · 2026년 11월 16~17일",
        "match": "Silicon Valley & The World",
        "tail": "Semafor",
        "strip": (r"^Silicon Valley & The World\s*[:：]\s*(In Conversation With\s*)?",
                  r"\s*[|｜]\s*Silicon Valley & The World\s*$",
                  r"\s+at\s+Silicon Valley & The World\s*$"),
        # 제목에 행사 이름이 없는 편집본
        "include": ("uUO4rn-ckqE", "AcFE-uESAy8", "nKDVVEgSdLM"),   # 전 재무장관 경고, Andy Jassy, Ramaphosa
        "playlist": "https://www.youtube.com/playlist?list=PLOuSW_JzhTEo",
        "tz": "America/Los_Angeles",
        "start": "2026-11-16",
        "schedule": {   # 편집 공개본 ← 같은 세션 생중계 구간의 시작 시각
            "oi-E6xB4wSU": "2026-11-16 09:09",   # Sam Altman(생중계 OQNvPOkjbvM)
            "8AOAmCbVGf4": "2026-11-16 09:46",   # Alejandro Reynal(dG3jz6EfMeI)
            "tyFOUl9ld3I": "2026-11-16 10:35",   # Jane Fraser(yn3giqZO9A8)
            "vDTL0hLU_QQ": "2026-11-16 10:52",   # Brad Gerstner(e4yYHOoJuPI)
            "4PxE6phGO3c": "2026-11-16 11:13",   # David Sacks(zFRqhSKuE1o)
            "nKDVVEgSdLM": "2026-11-16 11:40",   # Cyril Ramaphosa(NWBOJV_-t_o)
            "00KjRrFzU0k": "2026-11-16 12:13",   # Semafor Innovation Atlas(CK-btJFXjOI)
            "oibpjbZbSQQ": "2026-11-16 12:38",   # Bill Ackman & Michael Kratsios(lbjIlFL7pxA)
        },
    },
    # Reagan National Defense Forum 2026(2026-12-07 사용자 지시 'reagan, axios 영상 모음 만들어줘').
    # 공식 편집본 제목 대부분에 행사 이름이 없어 include로 모은다(공식 재생목록의 세션 19개 — 큐에 넣은 것만 보인다).
    # match 'RNDF 2026'은 공식 편집본 꼬리만 잡고, 이력에 있는 다른 채널 재업로드본(News Central의 Shotwell 영상)은
    # 잡지 않는다. 공식 일정표(reaganfoundation.org)에 세션 순서만 있고 시각이 없어 one_day로 묶는다 — 공식 편집본은
    # 일정표 순서대로 올라와 업로드 순서가 곧 무대 순서다(Panel 2·3·8·10·11 대조, 2026-12-07).
    "rndf-2026": {
        "title": "Reagan National Defense Forum 2026",
        "subtitle": "Simi Valley 레이건 도서관 · 2026년 12월 5일",
        "match": "RNDF 2026",
        "strip": (r"^RNDF 2026\s+", r"\s*[|｜]\s*2026 Reagan National Defense Forum\s*$"),
        "include": (
            "VSStT1G_uOk",   # Keynote Address by President Donald J. Trump
            "bd8DV2OmhJA",   # Fireside Chat 1
            "KefuRpvxcOk",   # Panel 2: The New Arsenal of Democracy
            "DHJbIvhk4xM",   # Panel 3: Deterrence in the Pacific
            "rXq5zgNMmeY",   # Panel 4: The Foundations of American Power
            "ps_i1yiKSi0",   # Panel 5: Solving Simultaneity
            "lqRG0slyqss",   # Pete Hegseth 기조연설(오찬)
            "3sP3eWcKsrw",   # A Conversation On Peace Through Strength
            "oCGG1hlq0ec",   # Panel 6: From Last Supper to First Breakfast
            "bI7b1kWmahM",   # Panel 7: Funding Peace Through Strength
            "oRHcz3XO0ck",   # Panel 8: NATO 3.0
            "tL43qVHgdR8",   # Panel 9: Rebuilding Readiness
            "K607KwmUfjw",   # Panel 10: Defending America's Borders and Backyard
            "3JvsTesL5j4",   # Panel 11: The New Battlefield
            "HfxOJMqv-wY",   # Panel 12: Rebuilding Strength, Restoring Peace
            "Ybe87OTF6eY", "siLaZ2KZhjM", "yyDQ8_gYgZw", "vtm-4IP4pKM",   # Book Talk 1~4(3은 생중계본만 있다)
        ),
        "playlist": "https://www.youtube.com/playlist?list=PLb304I1toHuM",
        "tz": "America/Los_Angeles",
        "start": "2026-12-05",
        "one_day": "2026-12-05",
    },
    # Axios AI+ SF Summit 2026(같은 날 사용자 지시). 공식 영상 제목에 행사 이름이 없어 include로만 모은다
    # (공식 재생목록의 세션 15개, 1~2분 짧은 영상·4시간 생중계는 뺐다). 세션 시각이 공개되지 않은 하루 행사라 one_day.
    "axios-aisf-2026": {
        "title": "Axios AI+ SF Summit 2026",
        "subtitle": "샌프란시스코 · 2026년 12월 3일",
        "match": "AI+SF Summit 2026",
        "include": (
            "0GoaNtA_Ud8",   # Scott Wiener
            "x9hGvDUyJ5U",   # Apoorv Agrawal(Altimeter)
            "0tgKuWIJ-Yk",   # Jas Khaira(Blackstone)
            "S8OS296soAk",   # Bill Gates
            "D-kkSR41_Ks",   # Jesse Levinson(Zoox)
            "UimE7V81nYk",   # Alex Stamos
            "ZS-F0tXeZWI",   # Nate Soares
            "RrKouuj4soM",   # Liz Reid(Google)
            "yYTnNxUOmn8",   # 데이팅 앱 신뢰·안전
            "XnwjWPz2Fgc",   # Bill Gross
            "X4NoUSlcfVo",   # Jonas Andrulis(CNTR)
            "rpC644mMUQg",   # James Park(Luffu)
            "x-tJ_jJCdAE",   # Intuit × OpenAI(협찬)
            "A_0x3KT3LVI",   # R1
            "KXZWnzyPt6M",   # Lockheed Martin
        ),
        "playlist": "https://www.youtube.com/playlist?list=PLO3rWTS3cSlw",
        "tz": "America/Los_Angeles",
        "start": "2026-12-03",
        "one_day": "2026-12-03",
    },
    # Fortune Brainstorm AI San Francisco 2026(2026-12-09 사용자 선택). 공식 생중계 다시보기 제목에 행사 이름이 모두
    # 들어가고 release_timestamp도 있어 Fortune 500 포럼과 같은 방식으로 일자별·방송 시작 시각순 정렬된다.
    "fortune-brainstorm-ai-2026": {
        "title": "Fortune Brainstorm AI San Francisco 2026",
        "subtitle": "샌프란시스코 · 2026년 12월 7~8일",
        "match": "Fortune Brainstorm AI San Francisco 2026",
        "playlist": "https://www.youtube.com/playlist?list=PLMtDYjHPOFtY",
        "tz": "America/Los_Angeles",
        "start": "2026-12-07",
    },
    # WSJ Tech: Qatar 2026(2026-12-09 사용자 선택). 공식 영상 제목에 행사 이름이 없어 include로 공식 재생목록
    # 10개(큐에 넣은 것만 표시)를 모은다. 해시태그 꼬리(#news #musk #wsj)는 strip으로 뗀다.
    "wsj-tech-qatar-2026": {
        "title": "WSJ Tech: Qatar 2026",
        "subtitle": "도하 · 2026년 11월 30일~12월 2일",
        "match": "WSJ Tech: Qatar 2026",
        "strip": (r"\s*(?:#\S+\s*)+$",),
        "include": (
            "vdxfkex9_2g",   # Joe Marchese
            "8-_PHeIzACQ",   # Danny Tang (Hero Esports)
            "KmYsVM6ukLw",   # Inside The Wall Street Journal
            "HQbNjYEfQwI",   # Andrew Fox (Powerus)
            "rhXTvfl97lg",   # A.J. Jones II (Monumental Sports)
            "2LlR8M0H10A",   # Jonathan Adashek (IBM)
            "WfMrZp7e3wc",   # Puneet Mehta & Justin Wexler (Netomi)
            "CzzRKiWrPyM",   # Anant Maheshwari (Honeywell)
            "wBUzys3xvhI",   # Carolyn Everson
            "2t0RN4wlrsI",   # Kimbal Musk
        ),
        "playlist": "https://www.youtube.com/playlist?list=PLUCTdwSB2t48",
        "tz": "Asia/Qatar",
        "start": "2026-11-30",
    },
    # AWS re:Invent 2026(2026-12-09 사용자 선택). 메인 키노트 5편 + 고객사 키노트 10편을 include로 모은다
    # (다른 채널 리뷰 영상 혼입 방지, Odyssey 제목처럼 '2026'이 빠진 공식 영상도 함께 포괄).
    "aws-reinvent-2026": {
        "title": "AWS re:Invent 2026",
        "subtitle": "라스베이거스 · 2026년 11월 30일~12월 4일",
        "match": "AWS re:Invent 2026 Keynote",
        "strip": (r"^Title:\s*", r"^AWS re:Invent(?:\s+2026)?\s*[-–—:]\s*"),
        "include": (
            "Q4zmoZfJdEs",   # CEO Keynote (Matt Garman)
            "z8R2Bu9C7y8",   # Data & AI Keynote
            "0wajYQ2eZGA",   # Technical Innovations Keynote
            "4AiKCcx825g",   # Developer Keynote
            "lphJhplchWQ",   # AWS Partner Keynote
            "P0zrYNksrDM",   # PixelWerks
            "wJq-MhQyHUI",   # Odyssey Systems
            "ig5Wg_Z71h0",   # Delta Air Lines
            "5zH4ZKXGd-g",   # Cox Automotive
            "PVlm0OOJUkM",   # Marriott
            "ip0t2PYTe_4",   # Presidio
            "1g9TFk4Pp0Q",   # Hannes Mühleisen (DuckLabs)
            "EvcQdDjC7-Y",   # OpenAI (Sam Altman)
            "QkODLP3nEUM",   # Allianz
            "4G4IvycqB3g",   # DoorDash (Tony Xu)
        ),
        "playlist": "https://www.youtube.com/playlist?list=PLPMQlYqqfdc0",
        "tz": "America/Los_Angeles",
        "start": "2026-11-30",
    },
}

CACHE_DIR = os.path.join(yt_core.BASE_DIR, "res", "collections")
_fill_lock = threading.Lock()
_filling: set[str] = set()


def get(slug: str) -> dict | None:
    c = COLLECTIONS.get(slug)
    return dict(c, slug=slug) if c else None


def day_label(c: dict, day: str, index: int) -> str:
    """'N일차' — 행사 시작일(`start`)이 있으면 그날부터 센다(1일차 영상이 아직 없어도 2일차는 2일차)."""
    if not day:
        return "날짜 미상"
    start = c.get("start")
    if start:
        try:
            return f"{(date.fromisoformat(day) - date.fromisoformat(start)).days + 1}일차"
        except ValueError:
            pass
    return f"{index}일차"


def short_title(title: str, match: str, strip: tuple = ()) -> str:
    """'세션 제목 | 행사 이름[ 뒷말]' → '세션 제목'(행사 이름은 페이지 머리에 이미 있다).
    strip: 모음별로 더 떼어 낼 정규식(행사 이름이 제목 앞·뒤에 여러 모양으로 붙는 경우, 2026-11-21 Semafor)."""
    t = re.sub(r"\s*[|｜]\s*" + re.escape(match) + r"\b.*$", "", title or "").strip()
    for pat in strip:
        t = re.sub(pat, "", t, flags=re.I).strip()
    return t or (title or "")


def _cache_path(slug: str) -> str:
    return os.path.join(CACHE_DIR, f"{slug}.json")


def _load_cache(slug: str) -> dict:
    try:
        with open(_cache_path(slug), encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _save_cache(slug: str, data: dict) -> None:
    os.makedirs(CACHE_DIR, exist_ok=True)
    tmp = _cache_path(slug) + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=1, sort_keys=True)
    os.replace(tmp, _cache_path(slug))


def _fetch_start_ts(yt_id: str) -> int | None:
    """생중계 시작 시각(없으면 게시 시각) — 실패하면 None(다음 기회에 다시)."""
    import yt_dlp
    opts = {"quiet": True, "skip_download": True, "no_warnings": True, "socket_timeout": 30}
    with yt_dlp.YoutubeDL(opts) as ydl:
        info = ydl.extract_info(f"https://www.youtube.com/watch?v={yt_id}", download=False)
    ts = info.get("release_timestamp") or info.get("timestamp")
    return int(ts) if ts else None


def _fill_missing(slug: str, ids: list[str]) -> None:
    try:
        for yt_id in ids:
            try:
                ts = _fetch_start_ts(yt_id)
            except Exception:  # noqa: BLE001 — 비공개 전환·네트워크 오류는 게시일 순서로 남긴다
                ts = None
            if ts:
                with _fill_lock:
                    cache = _load_cache(slug)
                    cache[yt_id] = ts
                    _save_cache(slug, cache)
    finally:
        with _fill_lock:
            _filling.discard(slug)


def _schedule_fill(slug: str, ids: list[str]) -> bool:
    if not ids:
        return False
    with _fill_lock:
        if slug in _filling:
            return True
        _filling.add(slug)
    threading.Thread(target=_fill_missing, args=(slug, ids), daemon=True,
                     name=f"collection-ts-{slug}").start()
    return True


def _like(match: str) -> str:
    return "%" + match.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"


def items(slug: str, *, fill: bool = True) -> dict | None:
    """모음 화면 자료 — {collection, days:[{date,label,items:[…]}], counts, filling}. 없는 모음은 None."""
    c = get(slug)
    if not c:
        return None
    conn = db._conn()
    like = _like(c["match"])
    inc = tuple(c.get("include") or ())                # 제목에 행사 이름이 없는 영상은 yt_id로 지정
    inc_sql = (" OR yt_id IN (%s)" % ",".join("?" * len(inc))) if inc else ""
    rows = conn.execute(
        "SELECT rowid AS item_id, yt_id, title, title_ko, duration, upload_date, is_read, bookmark,"
        " summary_path IS NOT NULL AS has_summary FROM items"
        " WHERE (title LIKE ? ESCAPE '\\'" + inc_sql + ")", (like, *inc)).fetchall()
    seen, out = set(), []
    for r in rows:
        if not r["yt_id"] or r["yt_id"] in seen:
            continue
        seen.add(r["yt_id"])
        out.append({"item_id": r["item_id"], "yt_id": r["yt_id"], "title": r["title"] or "",
                    "title_ko": (r["title_ko"] or "").strip(),
                    "duration": float(r["duration"] or 0), "upload_date": r["upload_date"] or "",
                    "is_read": bool(r["is_read"]), "bookmark": bool(r["bookmark"]),
                    "has_summary": bool(r["has_summary"]), "state": "done"})
    for q in conn.execute(
            "SELECT yt_id, title, status FROM watch_queue WHERE (title LIKE ? ESCAPE '\\'" + inc_sql + ")"
            " AND status IN ('pending','processing','deferred','failed','kf_retry')", (like, *inc)).fetchall():
        if q["yt_id"] in seen:
            continue
        seen.add(q["yt_id"])
        out.append({"item_id": None, "yt_id": q["yt_id"], "title": q["title"] or "", "title_ko": "", "duration": 0.0,
                    "upload_date": "", "is_read": False, "bookmark": False, "has_summary": False,
                    "state": q["status"]})

    cache = _load_cache(slug)
    tz = ZoneInfo(c.get("tz") or "UTC")
    schedule = c.get("schedule") or {}
    for it in out:
        strip = tuple(c.get("strip") or ())
        it["short_title"] = short_title(it["title"], c.get("tail") or c["match"], strip)
        ko = short_title(it["title_ko"], c.get("tail") or c["match"], strip) if it["title_ko"] else ""
        if ko and it["short_title"] != it["title"].strip():   # 원제에서 행사 이름을 뗐으면 번역 제목도 마지막 '| …'를 뗀다
            ko = re.sub(r"\s*[|｜][^|｜]*$", "", ko).strip() or ko
        it["short_ko"] = ko if ko != it["short_title"] else ""     # 번역 제목(원제와 같으면 비움)
        it["time_src"] = ""
        fixed = schedule.get(it["yt_id"])
        ts = cache.get(it["yt_id"])
        if fixed:                       # 공식 일정표의 무대 시각(현지)이 업로드 시각보다 우선
            local = datetime.strptime(fixed, "%Y-%m-%d %H:%M").replace(tzinfo=tz)
            it["day"], it["time"], it["ts"] = local.strftime("%Y-%m-%d"), local.strftime("%H:%M"), int(local.timestamp())
        elif ts:
            local = datetime.fromtimestamp(int(ts), timezone.utc).astimezone(tz)
            it["day"], it["time"], it["ts"] = local.strftime("%Y-%m-%d"), local.strftime("%H:%M"), int(ts)
            if schedule:                # 일정표를 쓰는 모음에서 일정표에 없는 영상 — 무대 시각이 아니다
                it["time_src"] = "upload"
        else:
            d = it["upload_date"]
            it["day"] = f"{d[:4]}-{d[4:6]}-{d[6:8]}" if len(d) == 8 else ""
            it["time"], it["ts"] = "", None
        if c.get("one_day"):            # 하루 행사인데 세션 시각을 모른다 — 한 날에 묶고 시각은 숨긴다(순서는 업로드 순)
            it["day"], it["time"], it["time_src"] = c["one_day"], "", ""

    missing = [it["yt_id"] for it in out if it["ts"] is None and it["yt_id"] not in schedule]
    filling = _schedule_fill(slug, missing) if fill else False

    def key(it):
        return (it["day"] or "9999", it["ts"] is None, it["ts"] or 0, it["short_title"])
    out.sort(key=key)
    days: list[dict] = []
    for it in out:
        if not days or days[-1]["date"] != it["day"]:
            days.append({"date": it["day"], "items": []})
        days[-1]["items"].append(it)
    for i, d in enumerate(days, 1):
        d["label"] = day_label(c, d["date"], i)
    done = [it for it in out if it["state"] == "done"]
    return {
        "collection": {k: c[k] for k in ("slug", "title", "subtitle", "playlist", "tz") if k in c},
        "days": days,
        "counts": {"total": len(out), "done": len(done), "read": sum(1 for it in done if it["is_read"]),
                   "waiting": len(out) - len(done)},
        "filling": filling,
    }


def summaries() -> list[dict]:
    """모음 목록(모음 고르기 화면) — 이름·편수·표지 썸네일."""
    out = []
    for slug in COLLECTIONS:
        data = items(slug, fill=False) or {}
        first = next((it for d in data.get("days", []) for it in d["items"]), None)   # 맨 앞 영상 썸네일을 표지로
        out.append({"slug": slug, "title": COLLECTIONS[slug]["title"],
                    "subtitle": COLLECTIONS[slug].get("subtitle", ""), "counts": data.get("counts", {}),
                    "cover": first["yt_id"] if first else ""})
    return out
