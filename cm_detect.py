"""신규 영상 감지 — 채널 ID 확인, RSS 읽기, 광고·길이·라이브 걸러내기, 보류 영상 재확인, 큐 적재(`poll_channels`).

전사·요약은 하지 않는다(그건 channel_monitor.process_video). 메타 조회 실패의 영구/일시 구분(`_defer_policy`)도 여기 있다
(2026-11-17 channel_monitor에서 분리).
"""
from __future__ import annotations

from datetime import datetime, timezone
import re
import unicodedata
import xml.etree.ElementTree as ET
import requests
import db
import yt_listing

import cm_base

def log(msg: str) -> None:
    print(msg, flush=True)


# ── YouTube 감지 ───────────────────────────────────────────────────────
def resolve_channel_id(handle: str) -> str | None:
    """@handle → 채널ID(UC...). 페이지 '자신의' 채널을 canonical/og:url/externalId 순으로 추출.

    주의: 채널 페이지 HTML엔 추천·featured 채널의 channelId가 먼저 등장할 수 있어,
    단순 첫 channelId 매칭은 엉뚱한 채널을 잡는다. canonical 링크가 그 페이지의 채널이라 우선.
    """
    handle = "".join(c for c in handle.strip().lstrip("@")
                     if unicodedata.category(c) != "Cf")  # 방향성/포맷 제어문자 제거
    url = f"https://www.youtube.com/@{handle}"
    r = requests.get(url, headers={"User-Agent": cm_base.UA, "Accept-Language": "en"}, timeout=20)
    r.raise_for_status()
    for pat in (r'<link rel="canonical" href="https://www\.youtube\.com/channel/(UC[0-9A-Za-z_-]{22})"',
                r'<meta property="og:url" content="https://www\.youtube\.com/channel/(UC[0-9A-Za-z_-]{22})"',
                r'"externalId":"(UC[0-9A-Za-z_-]{22})"'):
        m = re.search(pat, r.text)
        if m:
            return m.group(1)
    return None


_MEDIA_NS = "http://search.yahoo.com/mrss/"


def rss_recent(channel_id: str) -> list[dict]:
    """채널 RSS → 최근 업로드[{yt_id,title,url,published,short,thumbnail,views}] (최신순, ~15건).
    short = RSS 링크가 /shorts/ 주소인 영상."""
    url = f"https://www.youtube.com/feeds/videos.xml?channel_id={channel_id}"
    r = requests.get(url, headers={"User-Agent": cm_base.UA}, timeout=20)
    r.raise_for_status()
    ns = {"a": "http://www.w3.org/2005/Atom", "yt": "http://www.youtube.com/xml/schemas/2015"}
    out = []
    for e in ET.fromstring(r.text).findall("a:entry", ns):
        vid = e.findtext("yt:videoId", default="", namespaces=ns)
        if not vid:
            continue
        link = e.find("a:link", ns)
        thumb = e.find(f".//{{{_MEDIA_NS}}}thumbnail")
        stats = e.find(f".//{{{_MEDIA_NS}}}statistics")
        try:
            views = int(stats.get("views")) if stats is not None else None
        except (TypeError, ValueError):
            views = None
        out.append({
            "yt_id": vid,
            "title": e.findtext("a:title", default="", namespaces=ns),
            "url": f"https://www.youtube.com/watch?v={vid}",
            "published": e.findtext("a:published", default="", namespaces=ns),
            "short": "/shorts/" in ((link.get("href") if link is not None else "") or ""),
            "thumbnail": thumb.get("url") if thumb is not None else "",
            "views": views,
        })
    return out


def collect_off_feed(channels: list[dict] | None = None, now: datetime | None = None) -> int:
    """자동처리를 끈 채널의 최근 영상 메타만 모은다(2026-12-13 사용자 지시 — 큐 팝업 '꺼진 채널' 탭에서 골라 큐에 넣는다).

    큐에는 넣지 않고 전사도 하지 않는다. yt-dlp는 길이를 모르는 영상이 공개 전 라이브인지 볼 때만 쓴다(`_check_off_feed_live`). 게시 db.OFF_FEED_DAYS(3)일 안의 영상만 두고 지난 것은 지운다.
    쇼츠는 뺀다(자동처리도 늘 빼는 것). 길이는 RSS에 없어 새 영상이 보일 때만 채널 /videos 페이지를 한 번 읽어 채운다.
    RSS가 실패하면 채널 페이지로 대신한다(게시 시각은 근사). 새로 들어온 건수를 돌려준다.
    """
    from datetime import timedelta
    now = now or datetime.now(timezone.utc)
    cutoff = now - timedelta(days=db.OFF_FEED_DAYS)
    channels = db.list_channels() if channels is None else channels
    added = 0
    for ch in channels:
        if ch["enabled"]:
            continue
        cid, title = ch["channel_id"], ch["title"] or ch["handle"] or ch["channel_id"]
        page = None
        try:
            vids = rss_recent(cid)
        except Exception as e:
            try:
                vids = page = yt_listing.channel_videos(cid)
            except Exception as e2:
                log(f"[off-feed] {title}: 수집 실패 RSS {e} / 채널 페이지 {e2}")
                continue
        recent = []
        for v in vids:
            pub = _parse_ts(v.get("published"))
            if v.get("short") or not pub or pub < cutoff:
                continue
            v["published"] = pub.astimezone(timezone.utc).replace(microsecond=0).isoformat()
            recent.append(v)
        known = db.off_feed_known([v["yt_id"] for v in recent])
        if page is None and any(v["yt_id"] not in known for v in recent):
            try:
                page = yt_listing.channel_videos(cid)
            except Exception as e:
                log(f"[off-feed] {title}: 길이 조회 실패 {e}")
        if page:
            dur = {p["yt_id"]: p.get("duration") for p in page}
            for v in recent:
                v["duration"] = v.get("duration") or dur.get(v["yt_id"])
        n = db.off_feed_upsert(cid, recent)
        if n:
            log(f"[off-feed] {title}: 새 영상 {n}건")
        added += n
    _check_off_feed_live(now)
    db.off_feed_prune()
    return added


def _check_off_feed_live(now: datetime) -> None:
    """길이를 모르는 꺼진 채널 영상이 아직 게시되지 않은 라이브인지 확인한다(2026-12-26 사용자 지시 — 목록에서 숨긴다).

    RSS는 예정 라이브를 보통 영상과 똑같이 싣고, 길이는 라이브만 비므로 그때만 묻는다. 예정·방송 중이면 끝날 때까지
    다시 확인하고, 끝나면 길이를 채워 목록에 보인다. 일시 오류면 판정을 비워 다음 주기에 다시 본다.
    """
    if cm_base.yt_dlp is None:
        return
    for v in db.off_feed_live_due(now.isoformat()):
        try:
            # 포맷이 없어도 예외 대신 메타를 받는다 — 예정 라이브의 live_status·시작 시각이 여기서 나온다
            with cm_base.yt_dlp.YoutubeDL({"quiet": True, "no_warnings": True,
                                           "ignore_no_formats_error": True}) as ydl:
                info = ydl.extract_info(v["url"], download=False)
        except Exception as e:
            if _META_PERMANENT_RE.search(str(e)):
                db.off_feed_set_live(v["yt_id"], "unavailable")
            continue
        live = info.get("live_status")
        if not live:
            continue          # 요청 제한(429) 때는 예외 없이 빈 메타가 온다 — 판정하지 않고 다음 주기에 다시 본다
        start = info.get("release_timestamp") if live != "not_live" else None
        unreleased = live in db.OFF_FEED_UNRELEASED
        db.off_feed_set_live(
            v["yt_id"], live,
            published=datetime.fromtimestamp(start, timezone.utc).isoformat() if start else None,
            duration=None if unreleased else int(info.get("duration") or 0) or None)
        if live != v["live"]:
            log(f"[off-feed] {v['title']}: {live}{' → 숨김' if unreleased else ''}")


def channel_title(channel_id: str) -> str:
    """채널 이름 — RSS 맨 위 <title>, 실패하면 채널 페이지 og:title. 못 읽으면 ''.
    RSS 서버는 채널과 무관하게 404/500을 자주 낸다(2026-12-13 @peterdiamandis가 이름 없이 등록돼 핸들로 보였다)."""
    import html as _html
    try:
        r = requests.get(f"https://www.youtube.com/feeds/videos.xml?channel_id={channel_id}",
                         headers={"User-Agent": cm_base.UA}, timeout=15)
        r.raise_for_status()
        m = re.search(r"<title>([^<]+)</title>", r.text)
        if m and m.group(1).strip():
            return _html.unescape(m.group(1)).strip()
    except Exception:
        pass
    try:
        r = requests.get(f"https://www.youtube.com/channel/{channel_id}",
                         headers={"User-Agent": cm_base.UA, "Accept-Language": "en"}, timeout=15)
        r.raise_for_status()
        m = re.search(r'<meta property="og:title" content="([^"]+)"', r.text)
        return _html.unescape(m.group(1)).strip() if m else ""
    except Exception:
        return ""


# 광고 영상(2026-10-24 사용자 지시, #1638 집코노미 '… | 흥청망청 [AD]'): 제목의 광고 표기 태그만 보고 건너뛴다.
# 대괄호·소괄호로 감싼 AD·광고·유료광고·Sponsored와 해시태그 #광고만 — 'ADR'·'AD램' 같은 낱말은 태그가 아니라 남는다.
_AD_TITLE_RE = re.compile(r"[\[(（【]\s*(?:AD|Ad|ad|광고|유료\s*광고|sponsored)\s*[\])）】]|#광고(?![가-힣])", re.I)


def is_ad_title(title: str) -> bool:
    return bool(_AD_TITLE_RE.search(title or ""))


def filter_verdict(url: str, min_dur: int = cm_base.MIN_DUR, *, allow_live: bool = False) -> tuple[bool, str]:
    """메타 확인 후 (처리해도 되는가, 사유). yt-dlp로 길이/라이브 판별.

    min_dur: 이 채널의 최소 길이(초). 0이면 길이 제한 면제.
    라이브는 자동 감지분이면 건너뛴다(2026-11-03 사용자 지시 — 예정·끝난 다시보기는 사유 'live_skip:…'로
    확정 제외, 진행 중은 프리미어일 수 있어 끝난 뒤 판정). allow_live=True(수동 등록분)면 방송이 끝나기를
    기다렸다가 다시보기를 처리한다.
    프리미어(미리 올린 영상의 첫 공개)는 라이브가 아니다 — 공개 전엔 기다리고 공개 뒤 처리한다.
    """
    if "/shorts/" in url:
        return False, "shorts"
    if cm_base.yt_dlp is None:
        return True, ""   # 메타 불가 시 통과(다운로드 단계서 재검)
    try:
        with cm_base.yt_dlp.YoutubeDL({"quiet": True, "no_warnings": True}) as ydl:
            info = ydl.extract_info(url, download=False)
    except Exception as e:
        # 방송 전 라이브는 live_status 대신 예외로 온다('This live event will begin in N hours')
        if not allow_live and _LIVE_EVENT_RE.search(str(e)):
            return False, f"live_skip:upcoming {e}"[:80]
        return False, f"meta_error:{e}"[:80]
    live = info.get("live_status")
    if not allow_live and live in ("post_live", "was_live"):
        return False, f"live_skip:{live}"      # 끝난 라이브(다시보기)는 건너뛴다
    # 진행 중(is_live)은 라이브 방송인지 프리미어 상영 중인지 이 시점엔 가를 수 없다 — 자동 감지분도
    # 끝날 때까지 재확인하고, 끝난 뒤 was_live·post_live면 위에서 건너뛰고 not_live(프리미어)면 처리한다
    # (2026-12-12: Yuval Noah Harari 프리미어가 상영 중 is_live로 보여 확정 제외돼 8시간 처리되지 않음).
    if live in ("is_live", "is_upcoming"):
        return False, f"live:{live}"           # 예정·진행 중은 끝나기를 기다린다
    dur = float(info.get("duration") or 0)
    if min_dur and dur and dur <= min_dur:
        return False, f"short:{int(dur)}s"      # 최소 길이 이하 제외(min_dur=0이면 면제)
    return True, ""


# 메타 조회 실패 분류 — 다시 물어봐도 답이 같은 '영구 사유'와 '일시 장애'를 가른다.
# (영구 사유에 재시도 예산을 쓰면 yt-dlp 호출만 낭비하고 큐가 failed로 오염된다.
#  실제로 멤버십 전용·삭제 영상 21건이 각 8회씩 재시도된 뒤 failed로 쌓인 적이 있다.)
_META_TRANSIENT_RE = re.compile(
    r"timed?\s?out|timeout|connection|network|temporar|"
    r"too many requests|http error (?:429|5\d\d)|not a bot|"              # 'not a bot' = 요청 과다 제한(429와 함께 온다)
    r"unable to (?:download|connect|open)|read error|remote end closed|"
    r"getaddrinfo|ssl|handshake",
    re.I,
)
# 멤버십 전용·비공개는 며칠 뒤 전체 공개되기도 한다(멤버 선공개). 큐에 한 번 적힌 영상은 새 영상으로 보지 않으므로
# 따로 다시 확인한다(2026-12-27 사용자 승인: 발견 뒤 최대 60시간 만에 공개된 7편이 처리되지 않았다).
_GATED_RE = re.compile(r"available to this channel|members[- ]only|join this channel|private video|is private", re.I)
_GATED_RECHECK_S = 6 * 3600
_META_PERMANENT_RE = re.compile(
    r"available to this channel|members[- ]only|join this channel|"      # 멤버십 전용
    r"has been removed|removed by the uploader|video unavailable|"        # 삭제
    r"private video|is private|"                                         # 비공개
    r"account associated with this video has been terminated|"           # 계정 정지
    r"copyright|"
    r"sign in to confirm your age|age[- ]restricted|inappropriate|"      # 로그인 필요
    r"not available in your country|blocked it in your country|"         # 지역 차단
    r"does not exist|no longer available|"
    r"음성 없는 영상",                                                    # 두 언어 모두 백지(app._finish_transcription)
    re.I,
)


# 다운로드 단계에서야 드러나는 '아직 방송 전' 신호(수동 추가 건은 사전 메타 확인이 없다)
_LIVE_PENDING_RE = re.compile(
    r"Premieres in|live event will begin|This live event|is upcoming|Scheduled for", re.I)
# 그중 라이브 방송(프리미어가 아님)이 확실한 문구 — 자동 감지분은 건너뛴다(2026-11-03 사용자 지시)
_LIVE_EVENT_RE = re.compile(r"live event will begin|This live event", re.I)
# 서버(yt 앱)가 재시작돼 진행 중이던 작업이 사라진 신호. 영상 탓이 아니라 몇 번을
# 겪어도 문구가 같으므로 '동일 실패 반복' 판정에서 뺀다 — 재시도 예산(5회)은 그대로
# 쓴다(2026-09-23: 긴 재전사 도중 배포 재시작에 세 번 걸려 skipped로 굳었다).
_SERVER_RESTART_RE = re.compile(
    r"잡 소실\(서버 재시작\)|Connection aborted|RemoteDisconnected|Connection refused"
    r"|Max retries exceeded")


def _defer_policy(reason: str) -> tuple[bool, int, int, str]:
    """Return retryable, delay seconds, max checks, normalized error kind.

    'gated'(멤버십 전용·비공개)는 재시도 대상이 아니라 건너뛴 채 delay마다 공개 여부만 본다(recheck_gated).
    """
    if reason.startswith("live_skip:"):
        return False, 0, 0, "live_skipped"     # 자동 감지 라이브는 확정 제외(2026-11-03 사용자 지시)
    if reason.startswith("live:is_upcoming"):
        return True, 3600, 48, "live_upcoming"
    if reason.startswith("live:is_live"):
        return True, 1800, 48, "live_active"
    if reason.startswith("meta_error:"):
        body = reason.split(":", 1)[1]
        # yt-dlp는 방송 전 라이브·프리미어를 live_status 대신 예외('This live event will begin in N hours')로
        # 알린다 — 메타 오류가 아니라 라이브 예정이다. 미상(3회)으로 두면 방송 전에 failed로 굳는다
        # (2026-11-02 Rocket Lab 'The Sea God Surveys' Launch: 30분 간격 3회 만에 failed).
        if _LIVE_PENDING_RE.search(body):
            return True, 3600, 48, "live_upcoming"
        # 일시 장애를 먼저 본다 — "temporarily unavailable"이 영구 패턴에 걸리지 않도록
        if _META_TRANSIENT_RE.search(body):
            return True, 1800, 6, "metadata_transient"
        if _GATED_RE.search(body):
            return False, _GATED_RECHECK_S, 0, "gated"
        if _META_PERMANENT_RE.search(body):
            return False, 0, 0, "metadata_permanent"
        return True, 1800, 3, "metadata_unknown"   # 미상은 짧게만 재확인(폭주 방지)
    return False, 0, 0, "filter_permanent"


def recheck_deferred(channels: list[dict], *, dry: bool = False) -> int:
    """Re-evaluate due live/metadata/pipeline retries and activate ready videos."""
    by_channel = {row["channel_id"]: row for row in channels}
    activated = 0
    for item in db.queue_due_deferred():
        channel = by_channel.get(item.get("channel_id"))
        if channel is not None and not channel.get("enabled"):
            # 채널을 끄면 신규 감지만 멈추는 게 아니라 대기분도 정리한다 — 조용히
            # 건너뛰면 항목이 영원히 deferred로 남는다(실례: NVIDIA Developer OFF 후
            # 라이브 예정 건이 6일간 잔류). 다시 처리하려면 큐 팝업에서 재등록하면 된다.
            log(f"[deferred] 채널 비활성 → 정리: {item['title'][:50]}")
            if not dry:
                db.queue_set_status(item["id"], "skipped", "채널 비활성(대기 중 정리)")
            continue
        # 수동 등록분은 이력이 있어도 취소하지 않는다 — 재처리(손실 복구·모델 교체)를
        # 노리고 넣은 것이라 '이미 있음'이 곧 스킵 사유가 될 수 없다. 자동 감지분만
        # 중복으로 정리한다(2026-08-27: 재처리 802초 손실 건이 이 경로로 취소됨).
        #
        # 단, 이력이 '전사만 있고 요약이 빈' 반쪽이면 중복이 아니라 미완성이다 —
        # 요약 SSE가 타임아웃(SUMM_TIMEOUT)으로 끊기면 전사 파일만 남는데, 이때
        # 중복으로 정리해 버리면 요약이 영영 생기지 않는다(2026-09-13 Qualcomm
        # 47분 영상: read timeout 900s → 다음 틱에서 '이미 처리된 이력 확인'으로 done).
        if item.get("channel_id") != "manual" and db.find_by_yt_id(item["yt_id"]):
            if db.has_summary_for_yt_id(item["yt_id"]):
                if not dry:
                    db.queue_set_status(item["id"], "done", "이미 처리된 이력 확인")
                continue
            log(f"[deferred] 이력에 요약이 없음(전사만) → 재처리: {item['title'][:50]}")

        # 파이프라인 일시 실패는 메타가 정상인지 다시 확인한 뒤 pending으로 복귀한다.
        min_duration = (
            channel.get("min_duration")
            if channel and channel.get("min_duration") is not None
            else cm_base.MIN_DUR
        )
        ok, reason = filter_verdict(item["url"], min_duration,
                                    allow_live=item.get("channel_id") == "manual")
        if ok:
            log(f"[deferred] 재처리 가능 → pending: {item['title'][:50]}")
            if not dry:
                reset_attempts = str(item.get("error_kind") or "").startswith(("metadata", "live"))
                db.queue_activate(item["id"], reset_attempts=reset_attempts)
            activated += 1
            continue

        retryable, delay, max_attempts, error_kind = _defer_policy(reason)
        if retryable:
            # 메타 오류(403·네트워크 등)는 재시도할수록 간격을 벌린다. 라이브 재확인은
            # '방송이 끝났나' 주기 확인이라 백오프 없이 고정 간격을 유지한다.
            if error_kind.startswith("metadata"):
                delay = max(delay, cm_base._retry_delay(item.get("attempt_count")))
            log(f"[deferred] 재확인 대기 [{reason}]: {item['title'][:50]}")
            if not dry:
                db.queue_defer(
                    item["id"], reason, error_kind=error_kind,
                    retry_after_seconds=delay, increment_attempt=True,
                    max_attempts=max_attempts,
                )
        else:
            log(f"[deferred] 확정 제외 [{reason}]: {item['title'][:50]}")
            if not dry:
                db.queue_set_status(item["id"], "skipped", reason)
                if error_kind == "gated":
                    db.queue_watch_gated(item["id"], reason, delay)
    return activated


def recheck_gated(channels: list[dict], *, dry: bool = False) -> int:
    """멤버십 전용·비공개로 건너뛴 영상이 전체 공개됐는지 다시 본다. 공개됐으면 pending으로 올린다.

    상태는 skipped 그대로라 큐 대기 목록에 보이지 않는다. 확인 기간(db.GATED_DAYS)은 queue_watch_gated가 끊는다.
    """
    by_channel = {row["channel_id"]: row for row in channels}
    activated = 0
    for item in db.queue_due_gated():
        channel = by_channel.get(item.get("channel_id"))
        if not channel or not channel.get("enabled") or db.find_by_yt_id(item["yt_id"]):
            if not dry:
                db.queue_set_status(item["id"], "skipped", item["reason"])     # 확인 예약을 지운다
            continue
        cmin = channel["min_duration"] if channel.get("min_duration") is not None else cm_base.MIN_DUR
        ok, reason = filter_verdict(item["url"], cmin)
        if ok:
            log(f"[gated] 전체 공개됨 → pending: {item['title'][:50]}")
            if not dry:
                db.queue_activate(item["id"], reset_attempts=True)
            activated += 1
            continue
        if dry:
            continue
        retryable, delay, max_attempts, error_kind = _defer_policy(reason)
        if error_kind == "gated":
            db.queue_watch_gated(item["id"], reason, delay)
        elif error_kind in ("metadata_transient", "metadata_unknown"):
            db.queue_watch_gated(item["id"], item["reason"], _GATED_RECHECK_S)  # 이번엔 못 물어봤다 — 다음 차례에
        elif retryable:
            db.queue_defer(item["id"], reason, error_kind=error_kind,
                           retry_after_seconds=delay, max_attempts=max_attempts)
        else:
            log(f"[gated] 확정 제외 [{reason}]: {item['title'][:50]}")
            db.queue_set_status(item["id"], "skipped", reason)
    return activated


# ── 폴링(감지 → 큐 적재) ───────────────────────────────────────────────
def _parse_ts(stamp) -> datetime | None:
    """RSS published·channels.resumed_at(ISO, 시간대 포함) → aware datetime. 실패면 None."""
    if not stamp:
        return None
    try:
        dt = datetime.fromisoformat(str(stamp).replace("Z", "+00:00"))
    except ValueError:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def poll_channels(dry: bool = False) -> int:
    """활성 채널 폴 → 신규 pending 적재. 새로 pending에 넣은 건수 반환."""
    channels = db.list_channels()
    queued = recheck_deferred(channels, dry=dry) + recheck_gated(channels, dry=dry)
    for ch in channels:
        if not (ch.get("title") or "").strip() and not dry:
            # 등록 때 이름을 못 읽은 채널은 다음 주기에 채운다(화면에 핸들만 보이지 않게)
            name = channel_title(ch["channel_id"])
            if name:
                db.set_channel_title(ch["id"], name)
                ch["title"] = name
                log(f"[poll] 채널 이름 채움: @{ch.get('handle') or ''} → {name}")
        if not ch["enabled"]:
            continue
        cid, title = ch["channel_id"], ch["title"] or ch["handle"] or ch["channel_id"]
        fallback = False
        try:
            vids = rss_recent(cid)
        except Exception as e:
            # YouTube RSS 서버는 채널과 무관하게 404/500을 자주 낸다 → 채널 페이지로 대신 읽는다
            try:
                vids, fallback = yt_listing.channel_videos(cid), True
                if not vids:
                    raise ValueError("빈 목록")
            except Exception as e2:
                log(f"[poll] {title}: 수집 실패 RSS {e} / 채널 페이지 {e2}")
                continue

        # 최초 폴: 현재 피드를 baseline(seen)로만 기록 → 이후 신규만 처리
        if not ch["baseline_done"]:
            log(f"[poll] {title}: baseline {len(vids)}건 seen 처리(백필 방지)")
            if not dry:
                for v in vids:
                    if not db.find_by_yt_id(v["yt_id"]):
                        db.enqueue_video(v["yt_id"], v["url"], v["title"], cid,
                                         status="skipped", reason="baseline")
                db.set_channel_baseline(ch["id"])
                db.mark_channel_checked(ch["id"])
            continue

        if fallback:
            vids = yt_listing.until_known(
                vids, lambda yid: bool(db.find_by_yt_id(yid) or db.in_queue(yid)))
        new_for_ch = 0
        resumed = _parse_ts(ch.get("resumed_at"))
        for v in vids:
            if db.find_by_yt_id(v["yt_id"]) or db.in_queue(v["yt_id"]):
                continue                          # 이미 전사됨 / 이미 큐에 있음
            # 자동수집을 껐다 다시 켰으면 켜기 전에 올라온 영상(꺼진 동안 쌓인 것)은
            # 처리하지 않는다(2026-11-01 사용자 지시). 필요하면 큐 팝업에서 직접 넣는다.
            pub = _parse_ts(v.get("published"))
            if resumed and pub and pub < resumed:
                log(f"[poll] {title}: 제외 [재개 전] {v['title'][:40]}")
                if not dry:
                    db.enqueue_video(v["yt_id"], v["url"], v["title"], cid,
                                     status="skipped", reason="수집 재개 전 영상")
                continue
            if is_ad_title(v["title"]):
                log(f"[poll] {title}: 제외 [ad] {v['title'][:40]}")
                if not dry:
                    db.enqueue_video(v["yt_id"], v["url"], v["title"], cid, status="skipped", reason="ad")
                continue
            cmin = ch["min_duration"] if ch["min_duration"] is not None else cm_base.MIN_DUR
            ok, reason = filter_verdict(v["url"], cmin)
            if not ok:
                log(f"[poll] {title}: 제외 [{reason}] {v['title'][:40]}")
                if not dry:
                    retryable, delay, _, error_kind = _defer_policy(reason)
                    db.enqueue_video(
                        v["yt_id"], v["url"], v["title"], cid,
                        status="deferred" if retryable else "skipped",
                        reason=reason,
                        retry_after_seconds=delay or None,     # gated는 skipped인 채로 다음 확인 시각만 갖는다
                        error_kind=error_kind,
                    )
                continue
            log(f"[poll] {title}: 신규 → 큐 {v['title'][:40]}")
            if not dry:
                db.enqueue_video(v["yt_id"], v["url"], v["title"], cid, status="pending")
            queued += 1
            new_for_ch += 1
        if not dry:
            db.mark_channel_checked(ch["id"])
    return queued
