/* youtube-script 공유 프론트엔드 유틸 (index/mobile/summary 공용).
 *
 * marked는 작은 로컬 자원으로 선로드하고, KaTeX/본문용 웹폰트는 첫 요약 뒤에 붙인다.
 * 목적: 마크다운 렌더링·이스케이프·날짜/유튜브ID·이력 API 호출을 한 곳에 모아
 *       템플릿 간 중복(및 "한쪽만 수정됨" 류 버그)을 제거한다.
 */
(function (global) {
  'use strict';

  // ── 요약 뷰어 자원 지연 로딩 ─────────────────────────────────────
  let _readerAssetsPromise = null;
  let _markedConfigured = false;
  let _secondaryAssetsStarted = false;

  function _safeHref(url) {
    const s = String(url || '').trim();
    if (!s) return '#';
    if (/^(?:https?:\/\/|\/(?!\/)|#|\.\.?\/)/i.test(s)) return s;
    return '#';
  }

  function _sanitizeHtml(html) {
    if (!html) return '';
    if (typeof document === 'undefined') {
      return String(html)
        .replace(/<\s*(script|iframe|object|embed|style|link|meta|base|svg|math|form)\b[^>]*>[\s\S]*?<\s*\/\s*\1\s*>/gi, '')
        .replace(/<\s*(script|iframe|object|embed|style|link|meta|base|svg|math|form|input|button|textarea|select)\b[^>]*\/?>/gi, '')
        .replace(/\son[a-z]+\s*=\s*(?:"[^"]*"|'[^']*'|[^\s>]+)/gi, '');
    }
    const tpl = document.createElement('template');
    tpl.innerHTML = html;
    const blocked = 'script,iframe,object,embed,style,link,meta,base,svg,math,form,input,button,textarea,select';
    tpl.content.querySelectorAll(blocked).forEach(el => el.remove());
    tpl.content.querySelectorAll('*').forEach(el => {
      for (const attr of [...el.attributes]) {
        const name = attr.name.toLowerCase();
        const val = (attr.value || '').trim();
        if (name.startsWith('on') || name === 'srcdoc') {
          el.removeAttribute(attr.name);
        } else if (name === 'href' || name === 'src' || name === 'action' || name === 'formaction') {
          if (val && !/^(?:https?:\/\/|\/(?!\/)|#|\.\.?\/)/i.test(val)) {
            el.removeAttribute(attr.name);
          }
        }
      }
    });
    return tpl.innerHTML;
  }

  function _configureMarked() {
    if (_markedConfigured || !global.marked || typeof global.marked.use !== 'function') return;
    const renderer = new global.marked.Renderer();
    renderer.link = function (href, title, text) {
      const h = (typeof href === 'object') ? href.href : href;
      const t = (typeof href === 'object') ? (href.text || h) : (text || h);
      return `<a href="${attrEscape(_safeHref(h))}" target="_blank" rel="noopener noreferrer">${t}</a>`;
    };
    global.marked.use({ renderer, breaks: false, gfm: true });
    _markedConfigured = true;
  }

  function _loadStyle(href, id) {
    if (document.getElementById(id)) return Promise.resolve();
    return new Promise(resolve => {
      const el = document.createElement('link');
      el.id = id; el.rel = 'stylesheet'; el.href = href;
      el.onload = resolve; el.onerror = resolve;
      document.head.appendChild(el);
    });
  }

  function _loadScript(src, id, ready) {
    if (ready()) return Promise.resolve();
    const existing = document.getElementById(id);
    if (existing) return new Promise(resolve => {
      existing.addEventListener('load', resolve, { once: true });
      existing.addEventListener('error', resolve, { once: true });
    });
    return new Promise(resolve => {
      const el = document.createElement('script');
      el.id = id; el.src = src; el.async = true;
      el.onload = resolve; el.onerror = resolve;
      document.head.appendChild(el);
    });
  }

  function ensureReaderAssets() {
    if (_readerAssetsPromise) return _readerAssetsPromise;
    const versions = global.YS_ASSET_VERSIONS || {};
    const fontVersion = versions.googleCss ? `?v=${encodeURIComponent(versions.googleCss)}` : '';
    const markedVersion = versions.marked ? `?v=${encodeURIComponent(versions.marked)}` : '';

    // 본문 렌더에 필수인 marked만 기다린다. CDN 왕복 없이 로컬 정적 파일을 사용한다.
    _readerAssetsPromise = _loadScript(
      '/static/vendor/marked.min.js' + markedVersion, 'ys-marked-js', () => !!global.marked
    ).then(() => {
      _configureMarked();

      // 폰트 CSS(944KB)와 수식 엔진은 요약 표시를 막지 않는다. 렌더 직후 시작해
      // 폰트는 swap으로 교체하고, KaTeX 미준비 시 수식은 기존 원문 폴백을 유지한다.
      if (!_secondaryAssetsStarted) {
        _secondaryAssetsStarted = true;
        setTimeout(() => {
          // 공용 fonts.js가 있으면 그 버전 붙은 주소로 한 번만 붙인다(글꼴을 고를 때 먼저 붙었을 수 있다)
          if (global.HermesReaderFonts) global.HermesReaderFonts.ensureWeb();
          else void _loadStyle('/reader-fonts/google.css' + fontVersion, 'ys-reader-fonts');
          void _loadStyle('https://cdn.jsdelivr.net/npm/katex@0.16.11/dist/katex.min.css', 'ys-katex-css');
          void _loadScript('https://cdn.jsdelivr.net/npm/katex@0.16.11/dist/katex.min.js',
                           'ys-katex-js', () => !!global.katex);
        }, 600);
      }
    });
    return _readerAssetsPromise;
  }

  // 템플릿에서 marked를 먼저 로드한 경우 공통 renderer 설정을 즉시 적용한다.
  _configureMarked();

  /**
   * 한글(CJK) 인접 강조 보정.
   * CommonMark flanking 규칙상 닫는 `**`가 구두점 뒤·CJK 앞이면(예: `**"...것"**이며`)
   * 강조로 인식되지 않는다. marked로 넘기기 전 코드 영역을 보호한 뒤
   * 굵게/기울임 강조를 직접 strong/em 으로 변환해 일관 렌더링한다.
   * (lookbehind 미사용 — 구형 사파리 호환)
   */
  function _fixCjkEmphasis(src) {
    const stash = [];
    src = src.replace(/```[\s\S]*?```|`[^`\n]+`/g, (m) => {
      stash.push(m);
      return '\x01C' + (stash.length - 1) + '\x01';
    });
    // 백슬래시 이스케이프(\* \_ \~ \|) → 리터럴 엔티티로 선치환. 강조/틸드 정규식이
    // '궁수자리 A\*' 같은 이스케이프된 별표를 만나 매칭이 어긋나는 것 방지
    // (예: **궁수자리 A\*** → 예전엔 <strong>…A\</strong>* 로 깨짐). marked도 엔티티는 그대로 통과.
    // `\|` 는 유튜브 제목의 파이프가 표 칸을 쪼개지 않게 한다.
    src = src.replace(/\\([*_~|])/g, (_, ch) => '&#' + ch.charCodeAt(0) + ';');
    // 틸드 무력화: 본문 취소선 금지 정책 + 한국어 범위표현(예: 5~8개)이 GFM 단일틸드
    // 취소선으로 오인돼 두 범위 사이가 통째로 <del> 되는 것 방지. 엔티티라 화면엔 '~'로 표시.
    // (코드 스팬은 위에서 stash로 보호됨)
    src = src.replace(/~/g, '&#126;');
    src = src.replace(/\*\*([^\s*][^\n*]*?[^\s*]|[^\s*])\*\*/g, (_, t) => '<strong>' + t + '</strong>');
    src = src.replace(/(^|[^*])\*([^\s*][^\n*]*?[^\s*]|[^\s*])\*(?!\*)/g,
                      (_, p, t) => p + '<em>' + t + '</em>');
    src = src.replace(/\x01C(\d+)\x01/g, (_, i) => stash[+i]);
    return src;
  }

  /**
   * GFM 표는 헤더 다음 구분행(`| --- | --- |`)이 없으면 표가 아니라 <p>로 붕괴한다.
   * 요약 모델이 구분행을 빼먹으면 메타정보 칩이 깨지므로 삽입한다.
   */
  function _ensureGfmTables(src) {
    const stash = [];
    src = String(src || '').replace(/```[\s\S]*?```/g, (m) => {
      stash.push(m);
      return '\x01T' + (stash.length - 1) + '\x01';
    });
    src = src.replace(/(^|\n)((?:\|[^\n]*\n)+)/g, (all, pre, block) => {
      const trimmed = block.endsWith('\n');
      const lines = (trimmed ? block.slice(0, -1) : block).split('\n');
      if (lines.length < 2) return all;
      if (/^\|\s*:?-+:?\s*(?:\|\s*:?-+:?\s*)+\|?\s*$/.test(lines[1])) return all;
      const cols = Math.max(0, (lines[0].match(/\|/g) || []).length - 1);
      if (cols < 2) return all;
      lines.splice(1, 0, '|' + ' --- |'.repeat(cols));
      return pre + lines.join('\n') + (trimmed ? '\n' : '');
    });
    return src.replace(/\x01T(\d+)\x01/g, (_, i) => stash[+i]);
  }

  /**
   * 렌더된 h3 소제목 꾸미기: 앞에 아이콘(▸) 추가, 본문 내 [mm:ss] 시각 라벨은
   * 추출해 제목 '뒤'에 회색(.kf-time)으로 배치. (위치 무관 — 앞/뒤 라벨 모두 처리)
   */
  function _decorateHeadings(html) {
    return html.replace(/<h3([^>]*)>([\s\S]*?)<\/h3>/g, (_, attrs, inner) => {
      let body = inner, time = '';
      const m = inner.match(/\s*\[(\d{1,2}:\d{2}(?::\d{2})?)\]\s*/);
      if (m) {
        body = (inner.slice(0, m.index) + inner.slice(m.index + m[0].length)).trim();
        time = ` <span class="kf-time">${m[1]}</span>`;
      }
      return `<h3${attrs}><span class="kf-ico">▸</span> ${body}${time}</h3>`;
    });
  }

  /**
   * 요약 전용 의미 변환(가드되어 일반 마크다운엔 무해):
   *  1) `## 메타정보` + 표  → 칩 헤더(.ys-meta): 업로더·날짜·길이/압축률·YouTube 링크
   *  2) `## 한눈 요약` + ul → 강조 callout 카드(.ys-tldr)
   */
  /**
   * 메타정보 표의 '길이' 칸 → 'N분'(2026-12-12 사용자 지시 '길이는 분으로만 표기'). 요약마다 표기가 제각각이라
   * ('29분 48초'·'47:40'·'1:20:47'·'약 2시간 13분'·'8분 57초 (537초)'·'1041초 (약 17분 21초)') 초로 환산해
   * 반올림한다(최소 1분). 괄호 밖에서 못 읽으면 괄호 안 값을 쓰고, 그래도 못 읽으면 원문 그대로 둔다.
   */
  function _durationSeconds(text) {
    const t = String(text || '').replace(/,/g, '');
    const hms = t.match(/(?:^|[^\d:])(\d{1,3}):(\d{2})(?::(\d{2}))?(?![\d:])/);
    if (hms) return hms[3] != null ? (+hms[1]) * 3600 + (+hms[2]) * 60 + (+hms[3]) : (+hms[1]) * 60 + (+hms[2]);
    const parts = (s) => {
      const h = s.match(/(\d+)\s*시간/), m = s.match(/(\d+)\s*분/), sec = s.match(/(\d+)\s*초/);
      return (h ? +h[1] * 3600 : 0) + (m ? +m[1] * 60 : 0) + (sec ? +sec[1] : 0);
    };
    return parts(t.replace(/\([^)]*\)/g, '')) || parts(t);
  }
  function _durationMinutesHtml(cell) {
    const sec = _durationSeconds(cell.textContent);
    return sec > 0 ? `${Math.max(1, Math.round(sec / 60))}분` : cell.innerHTML;
  }

  function _decorateSummary(html, model, compress, transcriber) {
    if (typeof document === 'undefined') return html;
    const tpl = document.createElement('template');
    tpl.innerHTML = html;
    const h2s = [...tpl.content.querySelectorAll('h2')];

    const metaH = h2s.find(h => /메타\s*정보/.test(h.textContent));
    if (metaH && metaH.nextElementSibling && metaH.nextElementSibling.tagName === 'TABLE') {
      const tbl = metaH.nextElementSibling;
      const kv = {};
      tbl.querySelectorAll('tr').forEach(tr => {
        const c = tr.querySelectorAll('td,th');
        if (c.length >= 2) kv[c[0].textContent.trim()] = c[1];
      });
      // 컴팩트 모드(모바일): 칩 텍스트를 줄이고 한 줄 우선으로 배치
      const compact = !!global.YS_META_COMPACT;
      const durHtml = kv['길이'] ? _durationMinutesHtml(kv['길이']) : '';
      const row1 = [], row2 = [];
      if (kv['업로더']) row1.push(`<span class="ys-chip ys-chip-up">${kv['업로더'].innerHTML}</span>`);
      if (kv['날짜']) {
        const dateText = kv['날짜'].textContent.trim().replace(
          /\b(?:19|20)(\d{2})[-./]?(\d{2})[-./]?(\d{2})\b/g,
          '$1.$2.$3',
        );
        row1.push(`<span class="ys-chip ys-chip-date">${escapeHtml(dateText)}</span>`);
      }
      const stats = [];
      if (durHtml) stats.push(durHtml);
      if (compress) stats.push(`${compact ? '' : '원문 대비 '}${escapeHtml(compress)}%`);
      if (stats.length) {
        row1.push(`<span class="ys-chip ys-chip-dur ys-chip-stats" title="영상 길이 · 요약본 글자수 / 전사 원문 글자수">${stats.join(' · ')}</span>`);
      }
      const urlA = kv['URL'] && kv['URL'].querySelector('a');
      if (urlA) row2.push(`<a class="ys-chip ys-chip-link" href="${attrEscape(_safeHref(urlA.getAttribute('href')))}" target="_blank" rel="noopener noreferrer">${compact ? 'YouTube' : 'YouTube에서 보기 ↗'}</a>`);
      // 전사 모델 → 요약 모델을 칩 하나로(2026-12-12 사용자 지시 '화살표로 이어서 한 칩으로'). 로고는 두 모델 앞에 모두(2026-12-17).
      const pipe = [];
      if (transcriber) pipe.push(`${_modelMarkHtml(transcriber, '')}<span class="ys-chip-asr">${escapeHtml(transcriber)}</span>`);
      if (model) pipe.push(`${_modelMarkHtml(model, '🧠')}<span class="ys-chip-sum">${escapeHtml(model)}</span>`);
      if (pipe.length) {
        const title = transcriber && model ? '전사 모델 → 요약 모델' : model ? '이 요약을 생성한 LLM 모델' : '이 영상을 전사한 모델';
        row2.push(`<span class="ys-chip ys-chip-model" title="${title}">${pipe.join('<span class="ys-chip-arrow" aria-hidden="true">→</span>')}</span>`);
      }
      const chips = row1.concat(row2);
      if (chips.length) {
        const bar = document.createElement('div');
        bar.className = 'ys-meta' + (compact ? ' ys-meta-compact' : '');
        bar.innerHTML = chips.join('');
        tbl.replaceWith(bar);
        metaH.remove();
      }
    }

    // 제목 고정용 래퍼 — 첫 h1을 감싼다. applyTitleTranslation이 원문 병기를
    // h1 바로 뒤(afterend)에 넣으므로 병기도 자연히 이 래퍼 안에 들어온다.
    const h1 = tpl.content.querySelector('h1');
    if (h1) {
      const wrap = document.createElement('div');
      wrap.className = 'sum-head-sticky';
      h1.replaceWith(wrap);
      wrap.appendChild(h1);
    }

    const tldrH = h2s.find(h => /한눈\s*요약/.test(h.textContent));
    if (tldrH && tldrH.nextElementSibling && tldrH.nextElementSibling.tagName === 'UL') {
      const ul = tldrH.nextElementSibling;
      // 기본 접힘(open 미설정) — 본문부터 읽고 필요할 때 펼친다(2026-09-03 사용자 지시).
      const card = document.createElement('details');
      card.className = 'ys-tldr';
      // 소제목(왼쪽 막대+그라데이션 띠)과 헷갈리지 않게 테두리 카드+채운 배지+요점 수로 구분(2026-11-02 사용자 지시)
      const n = ul.querySelectorAll(':scope > li').length;
      card.innerHTML = '<summary class="ys-tldr-label"><span class="ys-tldr-badge">✦ 한눈 요약</span>'
        + (n ? `<span class="ys-tldr-count">요점 ${n}개</span>` : '')
        + '<span class="ys-tldr-chev" aria-hidden="true">▸</span></summary>';
      ul.replaceWith(card);
      card.appendChild(ul);
      tldrH.remove();
      _linkBriefToSections(tpl.content, ul);
    }
    return tpl.innerHTML;
  }

  /**
   * 한눈 요약 번호 → 본문 소제목 이동(2026-11-23 사용자 지시 "번호 클릭시 해당 문단으로 자동이동").
   * 한눈 요약은 `## 3. 핵심 내용`의 소제목 하나당 불릿 하나, 소제목 순서대로 만든다(brief_rebuild). 그래서 i번째 요점 =
   * i번째 h3. 개수가 다르면(옛 형식·사용자 프롬프트) 짝을 추측하지 않고 잇지 않는다. 표식은 data 속성뿐이라
   * HTML 내보내기·블로그 본문에 실려도 모양은 그대로다(클릭 처리는 이 화면의 문서 위임 `_onBriefNumClick`).
   */
  function _linkBriefToSections(root, ul) {
    const items = [...ul.querySelectorAll(':scope > li')];
    const coreH = [...root.querySelectorAll('h2')].find(h => /핵심\s*내용/.test(h.textContent));
    const heads = [];
    if (coreH) {
      for (let n = coreH.nextElementSibling; n && n.tagName !== 'H2'; n = n.nextElementSibling) {
        if (n.tagName === 'H3') heads.push(n);
      }
    }
    if (!items.length || items.length !== heads.length) return;
    items.forEach((li, i) => { li.dataset.brief = String(i + 1); li.title = '눌러서 이 문단으로 이동'; });
    heads.forEach((h, i) => { h.dataset.briefSec = String(i + 1); });
  }

  /** 번호 원(li::before, 왼쪽 여백 칸)을 누르면 짝인 소제목으로 부드럽게 스크롤하고 잠깐 강조한다. */
  function _onBriefNumClick(ev) {
    const li = ev.target && ev.target.closest && ev.target.closest('.ys-tldr li[data-brief]');
    if (!li || ev.target !== li) return;                 // 요점 글자(링크·인명 등)를 누른 건 그대로 둔다
    const pad = parseFloat(getComputedStyle(li).paddingLeft) || 0;
    if (ev.clientX - li.getBoundingClientRect().left > pad) return;   // 번호 칸만
    const card = li.closest('.ys-tldr');
    const target = card && card.parentElement && card.parentElement.querySelector(`[data-brief-sec="${li.dataset.brief}"]`);
    if (!target) return;
    ev.preventDefault();
    const sticky = card.parentElement.querySelector('.sum-head-sticky');
    target.style.scrollMarginTop = `${(sticky ? sticky.offsetHeight : 0) + 12}px`;   // 고정 제목에 가리지 않게
    const reduce = global.matchMedia && global.matchMedia('(prefers-reduced-motion: reduce)').matches;
    target.scrollIntoView({ behavior: reduce ? 'auto' : 'smooth', block: 'start' });
    target.classList.remove('ys-brief-hit');
    void target.offsetWidth;                             // 연달아 눌러도 강조가 다시 돈다
    target.classList.add('ys-brief-hit');
    setTimeout(() => target.classList.remove('ys-brief-hit'), 1600);
  }
  if (typeof document !== 'undefined') document.addEventListener('click', _onBriefNumClick);

  const _COMMON_TERM_PATTERN = String.raw`(?:Codex|ASIC|HBM|open[- ]weight|오픈웨이트|FSD|ETF|FDA|AGI|Neocloud|bay|token|토큰|API|LLM|GPU|CPU|SaaS|클라우드|데이터센터|반도체|오픈소스|스타트업|벤치마크|프롬프트|에이전트|강화학습|휴머노이드|피지컬\s*AI|샌드박스|KV\s*캐시|KV\s*cache|MoE|RAG|어텐션|attention|chain\s+of\s+thought|CoT|사고\s*연쇄|컨텍스트\s*창|context\s*window|제품[\s\-–—]*시장\s*적합성|product[\s\-–—]*market\s*fit|언어\s*모델|코딩\s*에이전트|지분\s*희석|통신\s*대역폭|휴머노이드\s*로봇)`;
  const _COMMON_TERM_NOTE = new RegExp(`^${_COMMON_TERM_PATTERN}(?=$|\\s*\\()`, 'i');
  const _COMMON_TERM_MARK = new RegExp(`(?<![A-Za-z0-9_])(${_COMMON_TERM_PATTERN})\\s*\\*`, 'gi');

  // ── 사용자 지정 각주 제외 용어(서버 /terms/excluded) ─────────────────────
  // 요약 뷰어의 각주 행 용어를 누르면 쌓인다. 화면 렌더·블로그 발행에서 해당 각주와
  // 본문 별표를 지우고, 서버는 새 요약 프롬프트에도 같은 목록을 심는다.
  // 2026-10-30: 뜻 단위 — 누른 각주의 설명문이 그 용어의 뜻으로 저장되고, 같은 표기라도
  // 서버(term_senses.py)가 뜻이 다르다고 판정한 각주(_termKeep)는 남긴다(하네스: AI ↔ 차량 배선).
  const _termExcl = new Set();
  const _termKeep = new Set();          // '용어 키\u0001설명 키' — 서버 term_senses.kept_keys()와 같은 규칙
  let _termSenses = {};                 // 표시명 → [뜻…] (설정 탭 칩 툴팁)
  let _termExclLoading = null;
  function _normTerm(s) {
    return String(s || '').replace(/\u00a0/g, ' ').replace(/[\u2010-\u2015]/g, '-')
      .replace(/\s+/g, ' ').trim().toLowerCase();
  }
  /** 각주 설명문 비교 키 — 영숫자·한글만 남긴 소문자(db.sense_key와 같은 규칙). */
  function _defKey(s) {
    return String(s || '').toLowerCase().replace(/[^0-9a-z가-힣]/g, '');
  }
  function _setTermExclusions(d) {
    _termExcl.clear();
    _termKeep.clear();
    ((d && d.terms) || []).forEach(t => { const k = _normTerm(t); if (k) _termExcl.add(k); });
    // 다른 서비스(wm·sa·td)에서 뺀 용어와 뺀 용어의 다른 표기(통합 제외, 2026-12-02) — 화면에서는 똑같이 뺀다
    ((d && d.shared) || []).forEach(t => { const k = _normTerm(t); if (k) _termExcl.add(k); });
    ((d && d.keep) || []).forEach(k => _termKeep.add(k));
    _termSenses = (d && d.senses) || {};
  }
  async function ensureTermExclusions(force) {
    if (_termExclLoading && !force) return _termExclLoading;
    _termExclLoading = fetch('/terms/excluded', { headers: { Accept: 'application/json' } })
      .then(r => (r.ok ? r.json() : { terms: [] }))
      .then(d => { _setTermExclusions(d); return d.terms || []; })
      .catch(() => []);
    return _termExclLoading;
  }
  async function apiTermExclusion(term, remove, sense) {
    const r = await fetch('/terms/excluded', {
      method: remove ? 'DELETE' : 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(sense ? { term, sense } : { term }),
    });
    const d = await r.json().catch(() => ({}));
    if (!r.ok) throw new Error(d.error || ('HTTP ' + r.status));
    _setTermExclusions(d);
    return d;
  }
  function _noteLabel(note) {
    const strong = note.querySelector('strong');
    const raw = (strong ? strong.textContent : note.textContent.replace(/^\s*\*\s*/, '')).trim();
    return raw.replace(/\s*\([^()]*\)\s*$/, '').trim();   // '용어 (원어)' → '용어'
  }
  /** 각주 행의 설명문 — 용어(strong)를 뺀 나머지(term_senses.notes_in과 같은 기준). */
  function _noteDef(note) {
    const c = note.cloneNode(true);
    const strong = c.querySelector('strong');
    if (strong) strong.remove();
    return c.textContent.replace(/\s+/g, ' ').replace(/^[\s*—–:：-]+/, '').trim();
  }
  function _excludedMarkRegex(skip) {
    const terms = [..._termExcl].filter(t => !(skip && skip.has(t)));
    if (!terms.length) return null;
    // 더 긴 낱말의 끝부분은 건드리지 않는다(2026-10-30: 'PR'이 CRISPR*·GDPR*, 'AX'가 softmax*,
    // 'AWS'가 laws*의 별표를 지웠다). 숫자로 시작하지 않는 용어는 앞의 숫자는 허용 — 25bp*.
    const alts = terms.map(t => `(?<![A-Za-z가-힣${/^[0-9]/.test(t) ? '0-9' : ''}])` + t
      .replace(/[.*+?^${}()|[\]\\]/g, '\\$&')
      .replace(/[ -]/g, '[\\s\\-\\u2010-\\u2015]*'));
    // 본문 표기는 `증류(distillation)*`처럼 원어를 괄호로 병기하는 경우가 많아, 용어와
    // 별표 사이의 닫는 괄호·따옴표를 함께 허용한다(2026-09-15 사용자 지적).
    return new RegExp('(?:' + alts.join('|') + ')[)\\]』」’”]*\\s*\\*', 'gi');
  }

  /**
   * 제외 용어 뒤의 각주 별표를 지운다. 볼드·링크가 섞이면 용어와 별표가 서로 다른
   * 텍스트 노드에 놓이므로(`**증류(distillation)**\*`), 블록의 전체 텍스트에서 위치를
   * 찾은 뒤 그 별표가 실제로 들어 있는 노드에서만 한 글자를 지운다.
   */
  function _stripExcludedMarks(root, skip) {
    const rx = _excludedMarkRegex(skip);
    if (!rx || typeof document === 'undefined') return;
    const blocks = root.querySelectorAll(
      'p:not(.term-note), li, h1, h2, h3, h4, h5, blockquote, td, th, figcaption, summary');
    blocks.forEach(block => {
      const nodes = [];
      const walker = document.createTreeWalker(block, 4);
      while (walker.nextNode()) {
        const n = walker.currentNode;
        if (n.parentElement && n.parentElement.closest('.term-note')) continue;
        nodes.push(n);
      }
      if (!nodes.length) return;
      let text = '';
      const map = [];                       // 전체 텍스트 위치 → [노드, 노드 내 오프셋]
      nodes.forEach(n => {
        for (let i = 0; i < n.data.length; i++) map.push([n, i]);
        text += n.data;
      });
      const cuts = [];
      rx.lastIndex = 0;
      let m;
      while ((m = rx.exec(text))) {
        cuts.push(m.index + m[0].length - 1);   // 매칭의 마지막 글자 = 별표
        rx.lastIndex = m.index + m[0].length;
      }
      cuts.reverse().forEach(pos => {           // 뒤에서부터 지워야 위치가 안 밀린다
        const hit = map[pos];
        if (!hit) return;
        const [node, off] = hit;
        if (node.data[off] !== '*') return;
        node.data = node.data.slice(0, off) + node.data.slice(off + 1);
      });
    });
  }

  /**
   * `## 2. 한눈 요약`은 각주 대상이 아니다 — 본문에서 이미 설명하는 용어를 앞머리에서
   * 또 표시하면 읽기만 번거롭다(2026-09-15 사용자 지시). 카드 안의 각주 묶음을 없애고
   * 남은 별표도 지운다. 프롬프트에도 같은 규칙을 두지만 화면에서 한 번 더 보장한다.
   */
  function _stripBriefMarks(root) {
    if (!root || typeof document === 'undefined') return;
    const cards = [...root.querySelectorAll('.ys-tldr')];
    [...root.querySelectorAll('h2')].forEach(h => {
      if (!/한눈\s*요약/.test(h.textContent)) return;
      for (let n = h.nextElementSibling; n && n.tagName !== 'H2'; n = n.nextElementSibling) cards.push(n);
    });
    cards.forEach(card => {
      card.querySelectorAll('.term-notes, p.term-note').forEach(n => n.remove());
      const walker = document.createTreeWalker(card, 4);
      const nodes = [];
      while (walker.nextNode()) nodes.push(walker.currentNode);
      // 낱말 뒤에 홀로 붙은 각주 별표만 지운다(*강조* 쌍은 마크다운이 이미 태그로 바꿨다).
      nodes.forEach(n => { n.data = n.data.replace(/([^\s*])\s*\*(?!\*)/g, '$1'); });
    });
  }
  /** 현재 DOM에서 제외 용어의 각주 행과 본문 별표를 지운다(렌더 직후·용어 클릭 제외 직후 공용). */
  function applyTermExclusions(root) {
    if (!root || !_termExcl.size) return;
    const kept = new Set();        // 뜻이 달라 남긴 각주의 용어 — 그 별표도 남긴다
    root.querySelectorAll('p.term-note').forEach(note => {
      const k = _normTerm(_noteLabel(note));
      if (!_termExcl.has(k)) return;
      if (_termKeep.has(k + '\u0001' + _defKey(_noteDef(note)))) { kept.add(k); return; }
      note.remove();               // 판정 전이거나 같은 뜻 — 예전처럼 뺀다
    });
    root.querySelectorAll('.term-notes').forEach(box => { if (!box.querySelector('p.term-note')) box.remove(); });
    _stripExcludedMarks(root, kept);
  }
  /** 각주 행의 용어(strong) 자체를 누르면 그 뜻을 제외 목록에 넣는다(2026-11-19 사용자 지시 — ✕ 버튼을 없애고
      단어 클릭으로). 본문 단어에는 달지 않는다. 블로그·HTML 파일에서는 표시 속성만 떼고 글자는 남긴다. */
  function _decorateTermNotes(root) {
    root.querySelectorAll('p.term-note').forEach(note => {
      const word = note.querySelector('strong');
      if (!word || word.classList.contains('term-note-word')) return;
      const label = _noteLabel(note);
      if (!label) return;
      word.classList.add('term-note-word');
      word.dataset.term = label;
      word.dataset.sense = _noteDef(note);     // 이 뜻으로만 뺀다(같은 표기의 다른 뜻은 남는다)
      word.title = `눌러서 이 뜻의 '${label}' 각주를 앞으로 붙이지 않기`;
      word.setAttribute('role', 'button');
      word.tabIndex = 0;
    });
  }
  /** 화면 전용 각주 클릭 표시를 뗀다(블로그 발행·HTML 파일). 용어 글자는 그대로 둔다. */
  function _stripTermNoteWords(root) {
    root.querySelectorAll('.term-note-word').forEach(w => {
      w.classList.remove('term-note-word');
      if (!w.classList.length) w.removeAttribute('class');
      ['data-term', 'data-sense', 'title', 'role', 'tabindex'].forEach(a => w.removeAttribute(a));
    });
  }
  /* 되돌리기 토스트(2026-11-03 사용자 지시, sa·wm과 같은 방식). 한 번에 하나만 대기한다 —
     새 토스트가 뜨거나 시간이 지나거나 페이지를 떠나면 대기 중이던 동작을 확정(onCommit)하고,
     '되돌리기'를 누르면 onUndo만 부른다. 삭제처럼 서버에서 되돌릴 수 없는 동작은 확정 때
     비로소 요청을 보내도록 onCommit에 둔다(대기 중엔 서버가 그대로라 되돌리기는 화면만 복구). */
  const UNDO_MS = 6000;
  let _undo = null;
  const _pendingDeletes = new Set();
  function _undoEl() {
    let el = document.getElementById('ys-undo-toast');
    if (el) return el;
    if (!document.getElementById('ys-undo-style')) {
      const st = document.createElement('style');
      st.id = 'ys-undo-style';
      st.textContent = '#ys-undo-toast{position:fixed;left:50%;bottom:28px;transform:translate(-50%,calc(100% + 40px));'
        + 'display:flex;align-items:center;gap:.9rem;background:#222;color:#fff;padding:.55rem .6rem .55rem 1rem;'
        + 'border-radius:8px;font-size:.88rem;z-index:99999;opacity:0;pointer-events:none;transition:opacity .2s,transform .2s;'
        + 'box-shadow:0 8px 24px rgba(0,0,0,.25);max-width:calc(100vw - 28px);box-sizing:border-box;}'
        + '#ys-undo-toast.on{opacity:.96;transform:translate(-50%,0);pointer-events:auto;}'
        + '#ys-undo-toast span{flex:1;min-width:0;}'
        + '#ys-undo-toast button{flex:none;font:inherit;font-weight:600;color:#8ab4f8;background:transparent;border:0;'
        + 'padding:.2rem .45rem;border-radius:5px;cursor:pointer;white-space:nowrap;}'
        + '#ys-undo-toast button:hover{background:rgba(255,255,255,.08);}'
        + '@media (max-width:480px){#ys-undo-toast{left:14px;right:14px;transform:translateY(calc(100% + 40px));}'
        + '#ys-undo-toast.on{transform:none;}}';
      document.head.appendChild(st);
    }
    el = document.createElement('div');
    el.id = 'ys-undo-toast';
    el.setAttribute('role', 'status');
    el.innerHTML = '<span></span><button type="button">되돌리기</button>';
    el.querySelector('button').addEventListener('click', () => _finishUndo(true));
    document.body.appendChild(el);
    return el;
  }
  function _finishUndo(undo) {
    const u = _undo;
    if (!u) return;
    _undo = null;   // 더블탭으로 두 번 되돌리지 않게 먼저 비운다
    clearTimeout(u.timer);
    const el = document.getElementById('ys-undo-toast');
    if (el) el.classList.remove('on');
    try { (undo ? u.onUndo : u.onCommit)?.(); } catch (e) { console.error(e); }
  }
  /** raise: 요약 창의 하단 버튼 줄을 가리지 않게 위로 띄운다. */
  function undoToast(msg, { onUndo, onCommit, ms = UNDO_MS, label = '되돌리기', raise = false } = {}) {
    if (typeof document === 'undefined' || !document.body) { onCommit?.(); return; }
    _finishUndo(false);
    const el = _undoEl();
    el.querySelector('span').textContent = msg;
    el.querySelector('button').textContent = label;
    el.style.bottom = raise ? '80px' : '';
    _undo = { onUndo, onCommit, timer: setTimeout(() => _finishUndo(false), ms) };
    void el.offsetWidth;   // 처음 만든 직후에도 등장 전환이 보이게(rAF는 백그라운드 탭에서 멈춘다)
    el.classList.add('on');
    return _undo;
  }
  if (typeof window !== 'undefined') {
    // 떠나거나 앱을 내리면 대기 중인 삭제를 확정한다(apiDeleteItem은 keepalive라 페이지가 닫혀도 전송된다).
    window.addEventListener('pagehide', () => _finishUndo(false));
    document.addEventListener('visibilitychange', () => {
      if (document.visibilityState === 'hidden') _finishUndo(false);
    });
  }
  /* 목록 카드 삭제: 화면에서 바로 빼고, 6초 뒤(또는 다음 동작·페이지 이탈 때) 서버에 삭제를 보낸다.
     대기 중인 항목은 목록을 다시 받아도 숨긴다(isPendingDelete). */
  function deleteWithUndo(itemId, { hide, restore, committed, failed }) {
    _pendingDeletes.add(itemId);
    hide?.();
    undoToast('삭제했습니다', {
      onUndo() { _pendingDeletes.delete(itemId); restore?.(); },
      async onCommit() {
        try {
          const result = await apiDeleteItem(itemId);
          if (!result) throw new Error('삭제 실패');
          committed?.(result);
        } catch (e) {
          _ysToast('삭제 실패 — 목록을 다시 불러옵니다');
          failed?.(e);
        } finally {
          _pendingDeletes.delete(itemId);
        }
      },
    });
  }
  function isPendingDelete(itemId) { return _pendingDeletes.has(itemId); }

  function _ysToast(msg) {
    if (typeof document === 'undefined' || !document.body) return;
    let el = document.getElementById('ys-toast');
    if (!el) { el = document.createElement('div'); el.id = 'ys-toast'; document.body.appendChild(el); }
    el.textContent = msg;
    // 되돌리기·이어 읽기 알림이 떠 있으면 그 위로 — 겹치면 둘 다 못 읽는다
    const other = _undo && document.getElementById('ys-undo-toast');
    el.style.bottom = other ? parseFloat(getComputedStyle(other).bottom) + other.offsetHeight + 8 + 'px' : '';
    el.classList.add('on');
    clearTimeout(el._t);
    el._t = setTimeout(() => el.classList.remove('on'), 2200);
  }
  /**
   * 발행된 글 버튼의 선택 메뉴 — '블로그에서 보기' / '지금 내용으로 수정'.
   * 데스크톱·모바일이 버튼 모양만 다르고 동작은 같아 여기서 공유한다. 수정은 발행 이후
   * 요약·메모가 바뀐 경우(stale)에만 활성화하고, 아니면 이유를 함께 보여 준다.
   */
  const _blogShort = t => { const m = /^\d{4}-(\d{2})-(\d{2})[ T](\d{2}:\d{2})/.exec(t || ''); return m ? `${m[1]}.${m[2]} ${m[3]}` : (t || ''); };   // '10.15 17:35'

  function openBlogMenu(anchorEl, { url, stale, changedAt, publishedAt, contentChanged,
                                    outdatedRender, onOpen, onUpdate, onDelete }) {
    if (typeof document === 'undefined') return;
    document.querySelectorAll('.ys-blog-menu').forEach(m => m.remove());
    const menu = document.createElement('div');
    menu.className = 'ys-blog-menu';
    menu.setAttribute('role', 'menu');

    // 간결한 메뉴(2026-10-19 사용자 지시): 머리에 게시 시각 한 줄, 항목은 한 줄짜리(오른쪽에 짧은 꼬리표만).
    const head = document.createElement('div');
    head.className = 'ys-blog-menu-head';
    head.textContent = publishedAt ? `${_blogShort(publishedAt)} 게시` : '게시 시각 기록 없음';
    menu.appendChild(head);

    const item = (label, tag, disabled, fn) => {
      const b = document.createElement('button');
      b.type = 'button';
      b.className = 'ys-blog-menu-item';
      b.setAttribute('role', 'menuitem');
      b.disabled = !!disabled;
      const t = document.createElement('span');
      t.className = 'ys-blog-menu-label';
      t.textContent = label;
      b.appendChild(t);
      if (tag) {
        const h = document.createElement('span');
        h.className = 'ys-blog-menu-hint';
        h.textContent = tag;
        b.appendChild(h);
      }
      if (!disabled) b.onclick = () => { close(); fn(); };
      menu.appendChild(b);
      return b;
    };

    item('블로그에서 보기', '', false, () => (onOpen ? onOpen() : window.open(url, '_blank', 'noopener')));
    // 수정할 거리가 있으면 왜인지 짧게 — 내용이 바뀐 시각, 또는 표시 형식만 바뀜.
    let tag = '';
    if (contentChanged) tag = changedAt ? _blogShort(changedAt) + ' 변경' : '변경됨';
    else if (outdatedRender) tag = '형식 변경';
    else if (stale) tag = '변경됨';
    item('지금 내용으로 수정', tag, !stale, () => onUpdate && onUpdate());
    if (onDelete) item('삭제', '', false, () => onDelete()).classList.add('danger');

    function close() {
      menu.remove();
      document.removeEventListener('keydown', onKey, true);
      document.removeEventListener('pointerdown', onOut, true);
    }
    function onKey(e) { if (e.key === 'Escape') { e.stopPropagation(); close(); anchorEl && anchorEl.focus(); } }
    function onOut(e) { if (!menu.contains(e.target) && e.target !== anchorEl) close(); }

    document.body.appendChild(menu);
    // 버튼 위에 띄우되, 자리가 없으면 아래로 뒤집고 마지막에 뷰포트 안으로 가둔다.
    // (모바일 모달에서는 버튼이 화면 밖에 있을 수 있어 클램프가 없으면 메뉴가 사라진다.)
    const r = anchorEl.getBoundingClientRect();
    const h = menu.offsetHeight, w = menu.offsetWidth;
    let top = r.top - h - 8;
    if (top < 8) top = r.bottom + 8;
    menu.style.top = Math.max(8, Math.min(top, window.innerHeight - h - 8)) + 'px';
    menu.style.left = Math.max(8, Math.min(r.left, window.innerWidth - w - 8)) + 'px';
    setTimeout(() => {
      document.addEventListener('keydown', onKey, true);
      document.addEventListener('pointerdown', onOut, true);
    }, 0);
    const first = menu.querySelector('button:not([disabled])');
    if (first) first.focus();
    return menu;
  }

  /**
   * 블로그 발행·수정·삭제 확인 팝업 — wm 발행 팝업(#pubModal)과 같은 모양(2026-10-31 사용자 지시).
   * 머리(제목 + ✕) · 안내문 · 오른쪽 '취소 / 확인' 버튼. 바깥 클릭·Esc·✕는 취소, Enter는 확인.
   * 모바일에서도 하단 시트가 아니라 화면 가운데에 띄운다. 결과는 Promise<boolean>.
   */
  function askConfirm({ title, message, ok = '확인', danger = false }) {
    if (typeof document === 'undefined') return Promise.resolve(false);
    _setupKeyframeUI();
    document.querySelectorAll('.ys-confirm').forEach(m => m.remove());
    const prevFocus = document.activeElement;
    const ov = document.createElement('div');
    ov.className = 'ys-confirm';
    const card = document.createElement('div');
    card.className = 'ys-confirm-card';
    card.setAttribute('role', 'dialog');
    card.setAttribute('aria-modal', 'true');
    const head = document.createElement('div');
    head.className = 'ys-confirm-head';
    const t = document.createElement('span');
    t.id = 'ys-confirm-title';
    t.textContent = title || '';
    card.setAttribute('aria-labelledby', t.id);
    const x = document.createElement('button');
    x.type = 'button'; x.className = 'ys-confirm-close'; x.textContent = '✕';
    x.setAttribute('aria-label', '닫기');
    head.append(t, x);
    const msg = document.createElement('p');
    msg.className = 'ys-confirm-msg';
    msg.textContent = message || '';
    const acts = document.createElement('div');
    acts.className = 'ys-confirm-actions';
    const no = document.createElement('button');
    no.type = 'button'; no.className = 'ys-confirm-cancel'; no.textContent = '취소';
    const yes = document.createElement('button');
    yes.type = 'button'; yes.className = 'ys-confirm-ok' + (danger ? ' danger' : ''); yes.textContent = ok;
    acts.append(no, yes);
    card.append(head, msg, acts);
    ov.appendChild(card);
    document.body.appendChild(ov);
    setTimeout(() => yes.focus(), 0);
    return new Promise(res => {
      function done(v) {
        ov.remove();
        document.removeEventListener('keydown', onKey, true);
        if (prevFocus && prevFocus.focus) { try { prevFocus.focus({ preventScroll: true }); } catch (e) {} }
        res(v);
      }
      // 뒤 모달(요약 팝업)의 Esc 닫기보다 먼저 받아 이 팝업만 닫는다
      function onKey(e) {
        if (e.key === 'Escape') { e.preventDefault(); e.stopImmediatePropagation(); done(false); }
        else if (e.key === 'Enter' && document.activeElement !== no && document.activeElement !== x) {
          e.preventDefault(); e.stopImmediatePropagation(); done(true);
        }
      }
      document.addEventListener('keydown', onKey, true);
      ov.addEventListener('click', e => { if (e.target === ov) done(false); });
      x.onclick = () => done(false);
      no.onclick = () => done(false);
      yes.onclick = () => done(true);
    });
  }

  function _setupTermNoteUI() {
    if (global.__ysTermNoteUI || typeof document === 'undefined') return;
    global.__ysTermNoteUI = true;
    const exclude = async (word) => {
      const term = word.dataset.term || '';
      if (!term || word.dataset.busy) return;
      if (!confirm(`'${term}' 각주를 제외 목록에 추가할까요?\n앞으로 화면·블로그·새 요약에서 이 뜻의 '${term}' 각주를 붙이지 않습니다.\n표기가 같아도 뜻이 다른 각주는 남깁니다.`)) return;
      word.dataset.busy = '1';
      try {
        await apiTermExclusion(term, false, word.dataset.sense || '');
        applyTermExclusions(document.body);
        _ysToast(`'${term}' — 앞으로 각주를 붙이지 않습니다`);
      } catch (err) {
        _ysToast('제외 실패: ' + err.message);
      } finally {
        delete word.dataset.busy;
      }
    };
    document.addEventListener('click', (e) => {
      const word = e.target.closest && e.target.closest('.term-note-word');
      if (!word) return;
      e.preventDefault(); e.stopPropagation();
      exclude(word);
    }, true);
    document.addEventListener('keydown', (e) => {
      if (e.key !== 'Enter' && e.key !== ' ') return;
      const word = e.target.closest && e.target.closest('.term-note-word');
      if (!word) return;
      e.preventDefault();
      exclude(word);
    }, true);
  }

  /**
   * 용어가 처음 등장한 단락 바로 뒤에 해설을 배치한다.
   * 기존 섹션 말미의 묶음도 본문의 용어/별표를 찾아 단락별로 나눈다.
   */
  function _normalizeTermNotes(root) {
    if (!root || typeof document === 'undefined') return;

    // 기존/신규 컨테이너를 먼저 풀어 한 경로로 다시 묶는다.
    root.querySelectorAll('.term-notes').forEach(box => {
      const notes = [...box.querySelectorAll('p.term-note')];
      notes.forEach(note => box.before(note));
      box.remove();
    });

    // 알려진 용어는 과거 산출물에서도 각주와 본문 별표를 노출하지 않는다.
    root.querySelectorAll('p.term-note').forEach(note => {
      const strong = note.querySelector('strong');
      let label = (strong ? strong.textContent : note.textContent.replace(/^\s*\*\s*/, '')).trim();
      // 과거 산출물의 '네오클라우드 (Neocloud)' 같은 음차 병기는 원어만 표시한다.
      // 앞부분에 한글이 있고 괄호 안이 영문인 경우만 대상으로 삼아 약어 표기는 보존한다.
      const transliterated = label.match(/^([^()]*)\(([^()]*)\)\s*$/);
      if (strong && transliterated && /[가-힣]/.test(transliterated[1])
          && /^[A-Za-z][A-Za-z0-9 .+&/\-–—]*$/.test(transliterated[2].trim())) {
        label = transliterated[2].trim();
        strong.textContent = label;
      }
      if (_COMMON_TERM_NOTE.test(label)) note.remove();
    });
    // 이미지 캡션은 각주 대상이 아니다(2026-09-10 지시). 비전 모델이 본문 문체를 따라
    // 용어 뒤에 별표를 붙여 온 과거 산출물이 있어 화면에서도 떼어 낸다.
    root.querySelectorAll('.kf-strip figcaption').forEach(cap => {
      [...cap.childNodes].forEach(node => {
        if (node.nodeType !== 3) return;               // 텍스트 노드만(타임스탬프 <b> 보존)
        node.data = node.data.replace(/\\?\*+/g, '').replace(/\s{2,}/g, ' ');
      });
    });

    const walker = document.createTreeWalker(root, 4); // NodeFilter.SHOW_TEXT
    const textNodes = [];
    while (walker.nextNode()) textNodes.push(walker.currentNode);
    textNodes.forEach(node => {
      if (!node.parentElement || node.parentElement.closest('.term-note')) return;
      node.data = node.data.replace(_COMMON_TERM_MARK, '$1');
    });

    [...root.querySelectorAll('h3')].forEach(heading => {
      let boundary = heading.nextElementSibling;
      while (boundary && boundary.tagName !== 'H2' && boundary.tagName !== 'H3') {
        boundary = boundary.nextElementSibling;
      }

      const notes = [];
      let node = heading.nextElementSibling;
      while (node && node !== boundary) {
        const next = node.nextElementSibling;
        if (node.matches('p.term-note')) notes.push(node);
        node = next;
      }
      if (!notes.length) return;

      const blocks = [];
      for (let n = heading.nextElementSibling; n && n !== boundary; n = n.nextElementSibling) {
        if (n.matches('p:not(.term-note),ul,ol,blockquote')) blocks.push(n);
      }
      const groups = new Map();
      notes.forEach(note => {
        const label = (note.querySelector('strong')?.textContent || '').trim();
        const terms = [label, label.replace(/\s*\([^)]*\)/g, '').trim(),
          ...(label.match(/\(([^)]+)\)/)?.[1].split('/') || [])].filter(Boolean);
        const matches = b => terms.some(t => b.textContent.toLowerCase().includes(t.toLowerCase()));
        let target = blocks.find(b => matches(b) && b.textContent.includes('*')) || blocks.find(matches);
        // 대응어를 확정할 수 없으면 원래 각주 바로 앞 단락을 유지한다.
        if (!target) target = blocks.filter(b => b.compareDocumentPosition(note) & 4).pop();
        if (!target) return;
        if (!groups.has(target)) {
          const box = document.createElement('div');
          box.className = 'term-notes';
          target.after(box);
          groups.set(target, box);
        }
        groups.get(target).appendChild(note);
      });
    });

    applyTermExclusions(root);      // 사용자 지정 제외 용어(각주 행 + 본문 별표)
    _stripBriefMarks(root);         // 한눈 요약은 각주 대상이 아니다
    _decorateTermNotes(root);       // 남은 각주 용어를 누르면 제외
    _supTermMarks(root);            // 본문 별표를 윗첨자로
  }

  /**
   * 본문에 남은 각주 별표를 윗첨자(<sup class="term-mark">)로 감싼다(2026-11-18 사용자 지시,
   * sa·td 용어 툴팁·wm과 같은 파란 굵은 *). 앞 단계(일반어·제외·한눈 요약 별표 제거)는 글자 '*'를
   * 기준으로 돌므로 맨 마지막에 한다. 감싼 뒤에도 글자는 '*' 그대로라 ✕ 직후의 별표 제거
   * (_stripExcludedMarks — 블록 전체 텍스트에서 위치를 찾는다)가 그대로 통한다.
   * 낱말·괄호·볼드 바로 뒤에 붙은 홑별표만 대상 — 공백 뒤 '*'나 코드 안은 건드리지 않는다.
   */
  function _supTermMarks(root) {
    if (!root || typeof document === 'undefined') return;
    const walker = document.createTreeWalker(root, 4);
    const nodes = [];
    while (walker.nextNode()) {
      const n = walker.currentNode;
      if (!n.data.includes('*')) continue;
      const p = n.parentElement;
      if (!p || p.closest('.term-note, sup, code, pre, script, style, textarea, .kf-strip')) continue;
      nodes.push(n);
    }
    nodes.forEach(n => {
      const text = n.data;
      const frag = document.createDocumentFragment();
      let last = 0, hit = false;
      for (let i = 0; i < text.length; i++) {
        if (text[i] !== '*' || text[i + 1] === '*' || text[i - 1] === '*') continue;
        const before = i > 0 ? text[i - 1] : (n.previousSibling ? '' : ' ');
        if (/\s/.test(before)) continue;           // 앞이 공백(또는 블록 첫 글자)이면 표식이 아니다
        frag.appendChild(document.createTextNode(text.slice(last, i)));
        const sup = document.createElement('sup');
        sup.className = 'term-mark';
        sup.textContent = '*';
        frag.appendChild(sup);
        last = i + 1; hit = true;
      }
      if (!hit) return;
      frag.appendChild(document.createTextNode(text.slice(last)));
      n.parentNode.replaceChild(frag, n);
    });
  }

  /**
   * 요약 팝업 화면에서만 각주를 td처럼 용어 툴팁으로 바꾼다(2026-12-07 사용자 지시).
   * 별표(sup.term-mark) 바로 앞 용어에 인명과 같은 회색 점선 밑줄을 긋고 각주 행은 걷어 낸다 —
   * 누르면 뜻풀이 창(#ys-term-tip)이 뜨고, 창의 '✕ 각주 제외'가 예전 각주 용어 클릭과 같은 제외를 한다.
   * renderMarkdown에는 넣지 않는다: 블로그 발행(mdToBloggerHtml)·HTML 파일(buildSummaryHtmlFile)은
   * 기존 각주 묶음을 그대로 쓴다. 짝을 못 찾은 각주 행은 예전 모양 그대로 남긴다(정보를 잃지 않게).
   */
  const _TIP_STOP = 'code, pre, a, .kf-strip, .person-name, .term-tip, h1, h2, h3, h4, h5, h6';
  function _tipCandidates(note) {
    const label = ((note.querySelector('strong') || {}).textContent || '').trim();
    const head = label.replace(/\s*\([^()]*\)\s*$/, '').trim();
    const inner = (label.match(/\(([^()]+)\)\s*$/) || [])[1] || '';
    return [...new Set([label, head, ...inner.split('/')].map(s => s.trim()).filter(Boolean))]
      .sort((a, b) => b.length - a.length);
  }
  // 별표 바로 앞 텍스트 노드 — 볼드·기울임 안의 마지막 글자까지 들어간다. 링크·코드 안이면 포기한다.
  function _textBeforeMark(sup) {
    let n = sup.previousSibling;
    while (n) {
      if (n.nodeType === 3) { if (n.data.length) return n; n = n.previousSibling; continue; }
      if (n.nodeType === 1) {
        if (n.matches(_TIP_STOP)) return null;
        if (n.lastChild) { n = n.lastChild; continue; }
      }
      n = n.previousSibling;
    }
    return null;
  }
  // [노드, 시작, 끝] — 용어 표기(후보) 중 별표 앞에서 끝나는 것, 없으면 별표 앞 낱말 하나
  function _tipRange(sup, cands, strict) {
    const node = _textBeforeMark(sup);
    if (!node) return null;
    const data = node.data;
    const end = data.length - data.match(/[)\]』」’”'"\s]*$/)[0].length;
    const low = data.slice(0, end).toLowerCase();
    for (const c of cands) {
      const start = end - c.length;
      if (start < 0 || low.slice(start) !== c.toLowerCase()) continue;
      if (/^[A-Za-z0-9]/.test(c) && /[A-Za-z0-9]/.test(data[start - 1] || '')) continue;   // 더 긴 낱말의 끝
      return [node, start, end];
    }
    if (strict) return null;
    // 표기 뒤에 버전 숫자만 붙은 경우(PCIe 6*·Mamba 3*) — 숫자까지 한 덩어리로
    for (const c of cands) {
      const start = low.lastIndexOf(c.toLowerCase());
      if (start < 0 || !/^[\s\d.+\-]{1,6}$/.test(low.slice(start + c.length))) continue;
      if (/^[A-Za-z0-9]/.test(c) && /[A-Za-z0-9]/.test(data[start - 1] || '')) continue;
      return [node, start, end];
    }
    // 영문 각주를 본문에서 한국어로 옮겨 쓴 경우(loop transformer → 루프 트랜스포머*) — 표기의 낱말 수만큼(최대 3)
    // 거슬러 잡되, 조사로 끝나는 낱말·문장 부호에서 멈춘다(앞 문장 성분을 끌어오지 않게).
    const n = Math.min(3, Math.max(1, (cands[cands.length - 1].match(/\S+/g) || []).length));
    let s = end, start = end, taken = 0;
    while (taken < n) {
      const m = data.slice(0, s).match(/[^\s(（「『“"'‘,·]{1,30}$/);
      if (!m) break;
      const w = m[0];
      if (taken && (/[.!?:;]$/.test(w) || /^(때|등|및|수|것|중|더|또|그|이|저|약)$/.test(w)
          || w.length >= 2 && /(?:[은는이가을를의에와과도로만고해서며면게용]|부터)$/.test(w))) break;
      start = s - w.length; taken++;
      if (data[start - 1] !== ' ') break;
      s = start - 1;
    }
    return taken ? [node, start, end] : null;
  }
  function _makeTermTip(sup, note, range) {
    const strong = note.querySelector('strong');
    const label = (strong ? strong.textContent : '').trim();
    const head = label.replace(/\s*\([^()]*\)\s*$/, '').trim() || label;
    const full = ((label.match(/\(([^()]+)\)\s*$/) || [])[1] || '').trim();
    const span = document.createElement('span');
    span.className = 'term-tip';
    span.dataset.term = _noteLabel(note) || head;   // 제외 키 — 각주 행 클릭과 같은 기준
    span.dataset.sense = _noteDef(note);            // 이 뜻으로만 뺀다
    span.dataset.name = head;
    if (full && full.toLowerCase() !== head.toLowerCase()) span.dataset.full = full;
    span.setAttribute('role', 'button');
    span.tabIndex = 0;
    if (range) {
      const [node, start, end] = range;
      const tail = node.splitText(end);
      const word = node.splitText(start);
      span.textContent = word.data;
      word.replaceWith(span);
      if (!tail.data) tail.remove();
      sup.remove();
    } else {
      span.textContent = '*';                        // 앞 낱말을 못 찾으면 별표 자리를 누르게 둔다
      sup.replaceWith(span);
    }
  }
  function termNotesToTips(root) {
    if (!root || typeof document === 'undefined') return;
    const used = new Set();
    const pair = (note, mark, strict) => {
      const range = _tipRange(mark, _tipCandidates(note), strict);
      if (strict && !range) return false;
      used.add(mark);
      _makeTermTip(mark, note, range);
      note.remove();
      return true;
    };
    root.querySelectorAll('.term-notes').forEach(box => {
      const blocks = [];
      for (let n = box.previousElementSibling; n && !n.matches('.term-notes, h1, h2, h3, h4'); n = n.previousElementSibling) {
        blocks.unshift(n);
      }
      const marks = () => blocks.flatMap(b => [...b.querySelectorAll('sup.term-mark')]).filter(m => !used.has(m));
      const notes = [...box.querySelectorAll('p.term-note')];
      // 1) 표기가 맞는 별표부터 2) 남은 것은 순서대로(term_marks가 원본에서 짝을 맞춰 둔다)
      const rest = notes.filter(note => !marks().some(m => pair(note, m, true)));
      rest.forEach(note => { const m = marks()[0]; if (m) pair(note, m, false); });
      if (!box.querySelector('p.term-note')) box.remove();
    });
  }
  let _tipUndo = null;   // 방금 제외한 툴팁들 [{span, text}] — 되돌리기 때 그대로 되살린다
  function _showTermTip(span) {
    let t = document.getElementById('ys-term-tip');
    if (!t) {
      t = document.createElement('div');
      t.id = 'ys-term-tip';
      t.setAttribute('role', 'dialog');
      document.body.appendChild(t);
      const hide = () => t.classList.remove('show');
      document.addEventListener('click', (e) => {
        if (!e.target.closest('#ys-term-tip') && !e.target.closest('.term-tip')) hide();
      }, true);
      document.addEventListener('keydown', (e) => { if (e.key === 'Escape') hide(); });
      document.addEventListener('scroll', (e) => { if (!t.contains(e.target)) hide(); }, true);
      window.addEventListener('resize', hide);
    }
    const { term, sense, name, full } = span.dataset;
    t.innerHTML = `<div class="tt-name">${escapeHtml(name || term)}${full ? ` <span class="tt-sub">${escapeHtml(full)}</span>` : ''}</div>`
      + `<div class="tt-def">${escapeHtml(sense || '')}</div>`
      + `<div class="tt-foot"><button type="button" class="tt-ex" title="이 뜻의 '${attrEscape(term)}' 각주를 앞으로 붙이지 않습니다(화면·블로그·새 요약)">✕ 각주 제외</button></div>`;
    t.querySelector('.tt-ex').onclick = async (e) => {
      e.stopPropagation();
      const had = _termExcl.has(_normTerm(term));   // 이미 다른 뜻이 제외돼 있으면 되돌리기가 그 뜻까지 지운다 → 안 보인다
      try {
        await apiTermExclusion(term, false, sense);
      } catch (err) { _ysToast('제외 실패: ' + err.message); return; }
      _tipUndo = [...document.querySelectorAll('.term-tip')]
        .filter(el => el.dataset.term === term && el.dataset.sense === sense)
        .map(el => { const text = document.createTextNode(el.textContent); el.replaceWith(text); return { span: el, text }; });
      applyTermExclusions(document.body);            // 남아 있는 예전 모양 각주 행도 같이
      t.querySelector('.tt-foot').innerHTML = '<span class="tt-done">제외했습니다</span>'
        + (had ? '' : '<button type="button" class="tt-undo">되돌리기</button>');
      const undo = t.querySelector('.tt-undo');
      if (undo) undo.onclick = async (ev) => {
        ev.stopPropagation();
        try { await apiTermExclusion(term, true); } catch (err) { _ysToast('되돌리기 실패: ' + err.message); return; }
        (_tipUndo || []).forEach(({ span: s, text }) => { if (text.isConnected) text.replaceWith(s); });
        _tipUndo = null;
        t.classList.remove('show');
      };
    };
    t.classList.add('show');
    _placePop(t, span);
  }
  function _setupTermTipUI() {
    if (global.__ysTermTipUI || typeof document === 'undefined') return;
    global.__ysTermTipUI = true;
    document.addEventListener('click', (e) => {
      const span = e.target.closest && e.target.closest('.term-tip');
      if (!span) return;
      e.preventDefault(); e.stopPropagation();
      _showTermTip(span);
    }, true);
    document.addEventListener('keydown', (e) => {
      if (e.key !== 'Enter' && e.key !== ' ') return;
      const span = e.target.closest && e.target.closest('.term-tip');
      if (!span) return;
      e.preventDefault();
      _showTermTip(span);
    }, true);
  }

  function _normalizeTermNotesHtml(html) {
    if (typeof document === 'undefined') return html;
    const tpl = document.createElement('template');
    tpl.innerHTML = html;
    _normalizeTermNotes(tpl.content);
    return tpl.innerHTML;
  }

  // 각 h3와 다음 h3 사이를 실제 섹션으로 묶는다. h3에 sticky만 적용하면 문서
  // 끝까지 남지만, 이 래퍼가 있으면 해당 섹션 끝에서 자연스럽게 밀려난다.
  const _stickySectionObservers = new WeakMap();
  function summarySectionKeys(root) {
    const counts = new Map();
    return [...root.querySelectorAll('h3')].map(h => {
      const copy = h.cloneNode(true);
      copy.querySelectorAll('.kf-time,.kf-ico,button').forEach(n => n.remove());
      const title = copy.textContent.replace(/\s*\[\d{1,2}:\d{2}(?::\d{2})?\]\s*$/, '').replace(/\s+/g, ' ').trim();
      const occurrence = (counts.get(title) || 0) + 1;
      counts.set(title, occurrence);
      return [h, `${title}::${occurrence}`];
    });
  }

  /**
   * 요약 마크다운을 `###` 소제목 단위로 자른다. 화면의 h3 순서와 1:1로 대응하므로
   * 뷰어는 인덱스로 짝지으면 된다. 코드펜스(```) 안의 `###`는 소제목이 아니다.
   * 첫 소제목 앞의 머리말(메타·한눈 요약)은 편집 대상이 아니라 결과에 넣지 않는다.
   */
  function splitSummarySections(md) {
    const lines = String(md || '').split('\n');
    const starts = [];
    let fence = false;
    lines.forEach((line, i) => {
      if (/^\s*```/.test(line)) fence = !fence;
      else if (!fence && /^###\s+\S/.test(line)) starts.push(i);
    });
    return starts.map((from, n) => {
      const to = n + 1 < starts.length ? starts[n + 1] : lines.length;
      return { from, to, text: lines.slice(from, to).join('\n') };
    });
  }

  /* 구간 수정 버튼 자리 = 섹션 끝 '내 의견 메모' 버튼 옆(2026-11-27 사용자 지시, 예전엔 소제목 오른쪽).
     버튼은 섹션 요소(_secEditBtn)가 들고 있고, 메모 상자는 다시 그릴 때마다(show) 이 함수로 되붙인다 —
     메모 편집 중(textarea)에는 숨긴다. 메모 상자가 없는 화면이면 소제목에 둔다. */
  function _placeSectionEditBtn(section) {
    const btn = section && section._secEditBtn;
    if (!btn) return;
    const memo = section.querySelector(':scope > .summary-memo');
    if (memo) { if (!memo.querySelector('textarea')) memo.appendChild(btn); else btn.remove(); }
    else { const h = section.querySelector(':scope > h3'); if (h) h.appendChild(btn); }
  }

  /**
   * 소제목 구간마다 ✎ 수정 버튼을 달아 그 구간의 마크다운을 직접 고치게 한다.
   * 저장은 '원래 구간 텍스트'와 함께 보내 서버가 중간 변경을 감지하도록 한다.
   * onSaved(새 전체 마크다운, blog 상태)로 뷰어가 다시 그린다.
   */
  function attachSectionEditors(root, { md, itemId, onSaved }) {
    if (!root || typeof document === 'undefined') return;
    root.querySelectorAll('.sec-edit-btn, .sec-edit-box').forEach(n => n.remove());
    const sections = splitSummarySections(md);
    [...root.querySelectorAll('h3')].forEach((heading, i) => {
      const section = sections[i];
      if (!section) return;
      const btn = document.createElement('button');
      btn.type = 'button';
      btn.className = 'sec-edit-btn';
      btn.title = '이 소제목 구간을 직접 편집';
      btn.setAttribute('aria-label', '구간 편집');
      btn.textContent = '\u270E 구간 수정';
      btn.onclick = () => openEditor(heading, section, btn, i);
      const host = heading.closest('.sum-topic-section');
      if (host) { host._secEditBtn = btn; _placeSectionEditBtn(host); }
      else heading.appendChild(btn);
      const draft = drafts.get(itemId, 'sec', i);
      if (draft && draft.base === section.text) openEditor(heading, section, btn, i, draft.body);
    });

    function openEditor(heading, section, btn, index, draftBody) {
      const host = heading.closest('.sum-topic-section') || heading.parentElement;
      if (host.querySelector('.sec-edit-box')) return;
      btn.disabled = true;
      const box = document.createElement('div');
      box.className = 'sec-edit-box';
      const ta = document.createElement('textarea');
      ta.value = draftBody ?? section.text;
      ta.oninput = () => drafts.set(itemId, 'sec', index, ta.value === section.text ? null : { base: section.text, body: ta.value });
      ta.spellcheck = false;
      ta.setAttribute('aria-label', '구간 마크다운');
      const bar = document.createElement('div');
      bar.className = 'sec-edit-bar';
      const save = document.createElement('button');
      save.type = 'button'; save.textContent = '저장';
      const cancel = document.createElement('button');
      cancel.type = 'button'; cancel.textContent = '취소';
      const status = document.createElement('span');
      status.className = 'sec-edit-status'; status.setAttribute('role', 'status');
      bar.append(save, cancel, status);
      box.append(ta, bar);
      // 버튼이 섹션 끝(메모 옆)에 있으므로 편집창도 그 위(섹션 끝)에 연다.
      const memo = host.querySelector(':scope > .summary-memo');
      if (memo) memo.before(box); else heading.after(box);
      // 내용에 맞춰 높이를 잡되 화면을 넘기지 않는다.
      ta.style.height = Math.min(Math.max(ta.scrollHeight + 8, 160), 520) + 'px';
      if (draftBody === undefined) ta.focus();
      else status.textContent = '작성 중이던 내용';

      const close = () => { drafts.set(itemId, 'sec', index, null); box.remove(); btn.disabled = false; };
      cancel.onclick = close;
      save.onclick = async () => {
        const body = ta.value;
        if (!body.trim()) { status.textContent = '내용을 비울 수 없습니다'; return; }
        if (body === section.text) { close(); return; }
        save.disabled = cancel.disabled = true;
        status.textContent = '저장 중…';
        try {
          const r = await fetch('/summary/section', {
            method: 'POST', headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ item_id: itemId, original: section.text, body }),
          });
          const d = await r.json();
          if (!r.ok || d.error) throw new Error(d.error || '저장 실패');
          close();
          if (onSaved) onSaved(d.content, d.blog);
        } catch (e) {
          status.textContent = e.message;
          save.disabled = cancel.disabled = false;
          if (!box.isConnected) _ysToast('구간 수정을 저장하지 못했습니다 — 그 영상을 다시 열면 쓰던 내용이 남아 있습니다');
        }
      };
    }
  }

  /* 저장하지 않은 메모·구간 수정 글(2026-12-31) — 보기 전환·팝업 닫기·새로고침 뒤에도 편집창이 그대로 열린다.
     이 탭에만 남기고(sessionStorage) 저장하거나 취소하면 지운다. */
  const drafts = {
    _key: (itemId, kind, key) => `ytDraft|${itemId}|${kind}|${key}`,
    get(itemId, kind, key) {
      try { return JSON.parse(sessionStorage.getItem(this._key(itemId, kind, key)) || 'null'); } catch (e) { return null; }
    },
    set(itemId, kind, key, value) {
      try {
        const k = this._key(itemId, kind, key);
        if (value === null) sessionStorage.removeItem(k); else sessionStorage.setItem(k, JSON.stringify(value));
      } catch (e) { /* 저장소를 못 쓰면 지금 화면에만 남는다 */ }
    },
  };

  const _memoState = new Map();
  function setSummaryNotes(itemId, notes) { _memoState.set(String(itemId), notes || {}); }
  function attachSummaryNotes(root, itemId) {
    root.dataset.noteItem = String(itemId);
    root.querySelectorAll('.summary-memo').forEach(n => n.remove());
    const notes = _memoState.get(String(itemId)) || {};
    summarySectionKeys(root).forEach(([heading, key]) => {
      const section = heading.closest('.sum-topic-section');
      if (!section) return;
      const box = document.createElement('aside');
      box.className = 'summary-memo';
      box.dataset.sectionKey = key;
      const show = () => {
        const body = notes[key] || '';
        box.classList.toggle('empty', !body);
        box.innerHTML = '';
        if (body) {
          // 머리말 없이 본문만 — 첫 글자 앞의 💡(CSS ::before)가 '내 생각'임을 알린다.
          const text = document.createElement('div');
          text.className = 'summary-memo-text';
          text.textContent = body;
          box.appendChild(text);
        }
        const edit = document.createElement('button');
        edit.type = 'button'; edit.textContent = body ? '메모 편집' : '+ 내 의견 메모';
        box.appendChild(edit);
        _placeSectionEditBtn(section);                     // 구간 수정 버튼은 메모 버튼 옆
        edit.onclick = () => openMemo();
      };
      const openMemo = (draft) => {
          box.classList.remove('empty');
          box.replaceChildren();                           // 메모 편집 중엔 구간 수정 버튼도 숨긴다
          const input = document.createElement('textarea');
          input.value = draft ?? (notes[key] || ''); input.maxLength = 10000; input.rows = 4;
          input.oninput = () => drafts.set(itemId, 'memo', key, input.value === (notes[key] || '') ? null : input.value);
          input.placeholder = '이 내용에 대한 생각을 기록하세요. 저장한 메모는 블로그 발행에도 포함됩니다.';
          input.setAttribute('aria-label', '나의 의견 메모');
          const save = document.createElement('button'); save.type = 'button'; save.textContent = '저장';
          const cancel = document.createElement('button'); cancel.type = 'button'; cancel.textContent = '취소';
          const status = document.createElement('span'); status.setAttribute('role', 'status');
          box.append(input, save, cancel, status);
          cancel.onclick = () => { drafts.set(itemId, 'memo', key, null); show(); };
          save.onclick = async () => {
            save.disabled = cancel.disabled = true; status.textContent = '저장 중…';
            try {
              const r = await fetch('/summary/note', {method:'POST', headers:{'Content-Type':'application/json'},
                body:JSON.stringify({item_id:itemId, section_key:key, body:input.value})});
              const d = await r.json();
              if (!r.ok || d.error) throw new Error(d.error || '저장 실패');
              notes[key] = d.body; _memoState.set(String(itemId), notes);
              drafts.set(itemId, 'memo', key, null);
              // 메모도 블로그 본문에 실린다 — 발행 버튼이 곧바로 '수정 가능'으로 바뀌도록
              // 서버가 준 최신 상태를 알린다(데스크톱·모바일이 각자 버튼을 갱신).
              if (d.blog) document.dispatchEvent(
                new CustomEvent('ys:blog-state', { detail: { itemId, blog: d.blog } }));
              show();
            } catch (e) {
              status.textContent = e.message; save.disabled = cancel.disabled = false;
              if (!box.isConnected) _ysToast('메모를 저장하지 못했습니다 — 그 영상을 다시 열면 쓰던 내용이 남아 있습니다');
            }
          };
          if (draft === undefined) input.focus();
          else status.textContent = '작성 중이던 메모';
      };
      section.appendChild(box); show();
      const draft = drafts.get(itemId, 'memo', key);
      if (typeof draft === 'string') openMemo(draft);
    });
  }
  function setupStickySummarySections(rootEl) {
    if (!rootEl) return;
    const previous = _stickySectionObservers.get(rootEl);
    if (previous) previous.disconnect();

    let section = null;
    [...rootEl.childNodes].forEach(node => {
      if (node.nodeType === 1 && node.matches('h3')) {
        section = document.createElement('section');
        section.className = 'sum-topic-section';
        rootEl.insertBefore(section, node);
        section.appendChild(node);
      } else if (node.nodeType === 1 && node.matches('h2')) {
        section = null;
      } else if (section) {
        section.appendChild(node);
      }
    });

    const syncOffset = () => {
      const head = rootEl.querySelector(':scope > .sum-head-sticky');
      rootEl.style.setProperty('--sum-topic-sticky-top', `${head ? head.offsetHeight : 0}px`);
    };
    syncOffset();
    if (typeof ResizeObserver !== 'undefined') {
      const observer = new ResizeObserver(syncOffset);
      const head = rootEl.querySelector(':scope > .sum-head-sticky');
      if (head) observer.observe(head);
      _stickySectionObservers.set(rootEl, observer);
    }
    _stickyRoots.add(rootEl);
    _ensureStickyLeaveWatch();
  }

  // 지나간 고정 소제목은 다음 소제목에 밀려 나갈 때까지 기다리지 않고 미리 숨긴다(2026-11-29 사용자 지시).
  // 고정 중인 h3 아래로 남은 섹션 높이가 '소제목 높이 + 24px'보다 작아지면 흐려서 감추고, 되돌아오면 다시 보인다.
  const _stickyRoots = new Set();
  let _stickyLeaveBound = false, _stickyLeaveQueued = false;
  function _syncStickyLeave() {
    _stickyLeaveQueued = false;
    _stickyRoots.forEach(root => {
      if (!root.isConnected) { _stickyRoots.delete(root); return; }
      root.querySelectorAll(':scope > .sum-topic-section > h3').forEach(h3 => {
        const s = h3.parentElement.getBoundingClientRect();
        const h = h3.getBoundingClientRect();
        const stuck = h.top - s.top > 1;                       // 제자리에 있는 소제목은 건드리지 않는다
        h3.classList.toggle('sum-topic-leaving', stuck && s.bottom - h.bottom < h.height + 24);
      });
    });
  }
  function _ensureStickyLeaveWatch() {
    if (_stickyLeaveBound || typeof document === 'undefined') return;
    _stickyLeaveBound = true;
    const queue = () => {
      if (_stickyLeaveQueued) return;
      _stickyLeaveQueued = true;
      requestAnimationFrame(_syncStickyLeave);
    };
    document.addEventListener('scroll', queue, { capture: true, passive: true });   // 창·팝업·몰입 본문 스크롤 모두
    global.addEventListener('resize', queue, { passive: true });
  }

  /**
   * 요약 모델 라벨 정규화(2026-09-23). Claude는 접두어 없이 등급+버전으로 보인다.
   * 옛 요약 파일은 그대로 두고 표시할 때만 고친다 — 파일을 바꾸면 mtime이 달라져
   * 발행된 블로그 글이 전부 '수정됨'이 된다.
   *   claude-opus-5 / claude-opus-4-8 → Opus 5 / Opus 4.8
   *   Claude Opus 4.8(한때의 표기)   → Opus 4.8
   * 뒤에 붙은 ' · 메모'는 보존한다. Grok·GPT 등 다른 표기는 손대지 않는다.
   */
  function normalizeModelLabel(label) {
    const s = String(label || '').trim();
    const cap = (w) => w.charAt(0).toUpperCase() + w.slice(1).toLowerCase();
    let m = s.match(/^claude-(opus|sonnet|haiku|fable)-(\d+)(?:-(\d{1,2}))?(?:-\d{8})?(\b.*)?$/i);
    if (m) return `${cap(m[1])} ${m[3] ? `${m[2]}.${m[3]}` : m[2]}${m[4] || ''}`;
    m = s.match(/^Claude\s+((?:Opus|Sonnet|Haiku|Fable)\b.*)$/i);
    if (m) return m[1];
    return s;
  }

  /** 마크다운 → HTML. YAML 프론트매터 제거 + CJK 강조 보정 후 marked.js + 소제목·요약 꾸미기. */
  function renderMarkdown(src) {
    src = String(src || '').replace(/^---\n[\s\S]*?\n---\n?/, '');
    // 요약 모델 표기 → 메타 칩(YouTube 보기 옆)으로 이동, 본문에선 제거.
    let model = '';
    // (신) HTML 주석 마커
    src = src.replace(/<!--\s*SUMMARY_MODEL:([\s\S]*?)-->\s*/, (_, m) => { model = normalizeModelLabel(m); return ''; });
    // (구) 화면에 보이던 '*🧠 요약 모델: ...*' 라인(상단 또는 하단 --- 구분선과 함께)도 흡수
    src = src.replace(/(?:\n*---[ \t]*\n*)?\*\s*🧠\s*요약\s*모델:\s*([^*\n]+?)\s*\*[ \t]*/g,
      (_, m) => { if (!model) model = normalizeModelLabel(m); return ''; });
    // 압축률 마커 → '원문 대비 N%' 칩
    let compress = '';
    src = src.replace(/<!--\s*SUMMARY_COMPRESS:(\d+)\s*-->\s*/, (_, p) => { compress = p; return ''; });
    // 전사 모델 마커(2026-12-11) → 요약 모델 칩 옆 칩. 마커가 없는 요약은 전사 슬롯 전(whisper만 있던 때) 것이라
    // whisper로 표시한다(사용자 지시 '기존 영상은 모두 whisper로'). 표시 이름은 yt_summary.transcriber_label과 같게.
    let transcriber = 'Whisper large-v3';
    src = src.replace(/<!--\s*TRANSCRIBE_MODEL:([\s\S]*?)-->\s*/, (_, m) => { transcriber = m.trim() || transcriber; return ''; });
    // LaTeX 수식 stash: marked·강조보정이 \_ \* \\ 등을 훼손하므로 먼저 빼둔다.
    // 디스플레이 \[...\] → \(...\) → $$...$$ 순. 복원은 marked·꾸미기 이후 KaTeX로.
    const math = [];
    const _stashMath = (tex, display) => { math.push({ tex, display }); return '\x01K' + (math.length - 1) + '\x01'; };
    src = src.replace(/\\\[([\s\S]+?)\\\]/g, (_, t) => _stashMath(t, true));
    src = src.replace(/\$\$([\s\S]+?)\$\$/g, (_, t) => _stashMath(t, true));
    src = src.replace(/\\\(([\s\S]+?)\\\)/g, (_, t) => _stashMath(t, false));
    src = _ensureGfmTables(_fixCjkEmphasis(src));
    let html;
    if (global.marked && typeof global.marked.parse === 'function') {
      html = _normalizeTermNotesHtml(
        _decorateSummary(_decorateHeadings(_sanitizeHtml(global.marked.parse(src))), model, compress, transcriber)
      );
    } else {
      html = '<pre>' + escapeHtml(src) + '</pre>';    // marked 미로딩 시 최소 폴백
    }
    if (math.length) html = html.replace(/\x01K(\d+)\x01/g, (_, i) => _renderMath(math[+i]));
    return html;
  }

  /** LaTeX 조각 → KaTeX HTML. KaTeX 미로딩/파싱 실패 시 원문을 코드로 노출(가독 유지). */
  function _renderMath(m) {
    if (global.katex && typeof global.katex.renderToString === 'function') {
      try {
        return global.katex.renderToString(m.tex, { displayMode: m.display, throwOnError: false, output: 'html' });
      } catch (_) { /* 폴백으로 */ }
    }
    const t = escapeHtml(m.tex);
    return m.display ? '<pre class="ys-math-raw">' + t + '</pre>' : '<code class="ys-math-raw">' + t + '</code>';
  }

  function escapeHtml(s) {
    return String(s ?? '').replace(/[&<>"']/g, c => ({
      '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'
    }[c]));
  }
  const attrEscape = escapeHtml;

  /* ── 요약 메타 칩의 제공사 로고(2026-11-21 사용자 지시 'llm 모델 카탈로그 기준') ──
     모델 이름 → 제공사·로고는 서버 /llm/model-marks(공용 llm_catalog.provider_mark, 로고는 data URI)가 정한다.
     받아 둔 이름은 바로 <img>로 그리고(HTML 내보내기 파일에도 그대로 실린다), 처음 보는 이름은 🧠 자리표시를 두었다가
     문서에 칩이 나타나면(MutationObserver) 한꺼번에 물어 바꾼다. 제공사를 모르면 🧠 그대로. 하루 동안 기기에 저장. */
  const _MARK_KEY = 'ytModelMarks.v1', _MARK_TTL = 86400000;
  let _marks = {};
  try {
    const saved = JSON.parse(localStorage.getItem(_MARK_KEY) || '{}');
    if (saved && saved.at && Date.now() - saved.at < _MARK_TTL) _marks = saved.marks || {};
  } catch (e) { /* 저장소를 못 쓰면 매번 묻는다 */ }
  /** 로고 <img>. 아직 모르는 이름은 자리표시(요약 모델 🧠, 전사 모델은 빈칸)를 두고 로고가 오면 바꾼다. */
  function _modelMarkHtml(name, waitText) {
    const m = _marks[name];
    if (m && m.icon) return `<img class="ys-model-mark" src="${escapeHtml(m.icon)}" alt="${escapeHtml(m.label || '')}" title="${escapeHtml(m.label || '')}">`;
    return `<span class="ys-model-mark-wait" data-model="${escapeHtml(name)}" aria-hidden="true">${waitText}</span>`;
  }
  function _applyModelMarks() {
    document.querySelectorAll('.ys-model-mark-wait[data-model]').forEach(wait => {
      const m = _marks[wait.dataset.model];
      if (m && m.icon) wait.outerHTML = _modelMarkHtml(wait.dataset.model, '');
    });
  }
  const _markAsked = new Set();
  let _markTimer = 0;
  function _fetchModelMarks() {
    const names = [...new Set([...document.querySelectorAll('.ys-model-mark-wait[data-model]')].map(w => w.dataset.model))]
      .filter(n => !(n in _marks) && !_markAsked.has(n));
    if (!names.length) { _applyModelMarks(); return; }
    names.forEach(n => _markAsked.add(n));
    fetch('/llm/model-marks?names=' + encodeURIComponent(names.join('|')))
      .then(r => r.ok ? r.json() : {})
      .then(d => {
        Object.assign(_marks, d || {});
        try { localStorage.setItem(_MARK_KEY, JSON.stringify({ at: Date.now(), marks: _marks })); } catch (e) { /* 무시 */ }
        _applyModelMarks();
      })
      .catch(() => { /* 서버에 못 닿으면(내보낸 파일 등) 🧠 그대로 */ });
  }
  if (typeof MutationObserver !== 'undefined' && typeof document !== 'undefined' && location.protocol.startsWith('http')) {
    new MutationObserver(() => { clearTimeout(_markTimer); _markTimer = setTimeout(_fetchModelMarks, 30); })
      .observe(document.documentElement, { childList: true, subtree: true });
  }

  /* ── 큐 행의 캡처·증류 표시(2026-11-21 사용자 지시 '큐에서 캡처/증류 여부를 알아보기 어려워') — PC·폰 공용 ──
     서버(queue_overview)가 실제 여부(capture_on·distill_on)와 근거(*_src: video·channel·default·item)를 준다.
     켜짐은 채운 칩 '✓ 캡처', 꺼짐은 옅은 취소선 칩 '✕ 캡처'. toggle이면 버튼(누르면 영상 단위로 바꾼다), 아니면 표시만. */
  const _FLAG_SRC = { video: '이 영상만 지정', channel: '채널 설정', default: '기본값(포함)', item: '이 영상만 지정' };
  function queueFlag(kind, v, { toggle = false, cls = 'q-flag', onclick = '' } = {}) {
    const name = kind === 'capture' ? '캡처' : '증류';
    const on = v[kind + '_on'] !== false;
    const why = _FLAG_SRC[v[kind + '_src']] || '';
    const label = `${on ? '✓' : '✕'} ${name}`;
    const title = `${name} ${on ? '포함' : '제외'}${why ? ' — ' + why : ''}${toggle ? ` · 누르면 ${on ? '제외' : '포함'}` : ''}`;
    return toggle
      ? `<button type="button" class="${cls} ${on ? 'on' : 'off'}" role="switch" aria-checked="${on}" title="${escapeHtml(title)}" onclick="${onclick}">${label}</button>`
      : `<span class="${cls} ${on ? 'on' : 'off'}" title="${escapeHtml(title)}">${label}</span>`;
  }
  /** 최근 처리 행의 결과 글: '완료 11-21 22:36' + 캡처 장수 칩 + 증류 칩 */
  function queueResult(v, cls = 'q-flag') {
    const when = (v.finished_at || '').slice(5, 16);
    const st = v.status === 'done' ? '완료' : v.status === 'failed' ? '실패' : '';
    const head = when ? `<span class="q-when">${st} ${escapeHtml(when)}</span>` : '';
    if (v.status !== 'done') return head;
    let cap;
    if (v.frames > 0) cap = `<span class="${cls} on" title="요약에 실린 캡처 이미지 수">✓ 캡처 ${v.frames}장</span>`;
    else cap = `<span class="${cls} none">캡처 없음${v.no_capture ? ' · ' + escapeHtml(v.no_capture) : ''}</span>`;
    return head + cap + queueFlag('distill', v, { cls });
  }

  /* ── 큐 행의 상태·까닭·제목(2026-12-31) — 서버가 단계(phase)·까닭(why)·예정 시각(eta)·이력 번호(item_id)를 준다 ── */
  const _QUEUE_STATUS = { processing: '처리 중', pending: '대기', kf_retry: '캡처 재시도', deferred: '재시도 예약', done: '완료', failed: '실패' };
  const _QUEUE_PHASE = { transcribe: '전사 중', summary: '요약 중', capture: '캡처 중' };
  function queueStatus(v) {
    return (v.status === 'processing' && _QUEUE_PHASE[v.phase]) || _QUEUE_STATUS[v.status] || v.status;
  }
  function _queueTime(epoch) {
    const d = new Date(epoch * 1000), p = n => String(n).padStart(2, '0');
    const day = d.toDateString() === new Date().toDateString() ? '' : `${p(d.getMonth() + 1)}-${p(d.getDate())} `;
    return `${day}${p(d.getHours())}:${p(d.getMinutes())}`;
  }
  /** 제목 아래 한 줄: '모델 사용량 한도 · 16:40 재시도' · '12:30부터' · '시도 2' */
  function queueNote(v) {
    const bits = [];
    if (v.why) bits.push(v.why);
    let at = v.eta;
    if (!at && v.next_retry_at) at = new Date(v.next_retry_at.replace(' ', 'T')).getTime() / 1000;
    if (at && ['pending', 'kf_retry', 'deferred'].includes(v.status)) bits.push(`${_queueTime(at)} ${v.why ? '재시도' : '시작 예정'}`);
    if (v.start_sec) bits.push(`${hms(v.start_sec)}부터`);
    if (v.attempt_count > 1) bits.push(`시도 ${v.attempt_count}`);
    return bits.join(' · ');
  }
  /** 요약이 있는 영상의 제목은 눌러서 연다(각 화면의 openQueuedSummary). */
  function queueTitle(v) {
    const t = escapeHtml(v.title || v.yt_id);
    return v.item_id
      ? `<button type="button" class="q-open" title="요약 열기" data-title="${t}" onclick="openQueuedSummary(${Number(v.item_id)}, this.dataset.title)">${t}</button>` : t;
  }
  /* 큐 버튼의 대기 건수 — [data-queue-badge] 자리에 숫자만. 0이면 비운다. */
  const queueBadge = {
    set(n) { document.querySelectorAll('[data-queue-badge]').forEach(el => { el.textContent = n ? String(n) : ''; }); },
    async refresh() {
      if (document.hidden) return;
      try { this.set((await (await fetch('/queue/count', { cache: 'no-store' })).json()).waiting); } catch (e) { /* 다음 주기에 다시 */ }
    },
    start() {
      this.refresh();
      setInterval(() => this.refresh(), 60000);
      document.addEventListener('visibilitychange', () => this.refresh());
    },
  };

  /* ── 목록 검색(2026-12-31) — 제목·채널은 받아 둔 목록에서 바로, 요약·전사·메모는 서버가 찾은 번호와 문장 일부로 ── */
  const SEARCH_SCOPES = [['title', '제목·채널'], ['summary', '요약 본문'], ['transcript', '전체 전사'], ['notes', '내 메모']];
  const itemSearch = {
    q: '', scope: 'title', hits: null, _ctl: null,
    fillSelect(sel, scope) {
      sel.innerHTML = SEARCH_SCOPES.map(([v, t]) => `<option value="${v}">${t}</option>`).join('');
      sel.value = SEARCH_SCOPES.some(s => s[0] === scope) ? scope : 'title';
    },
    /** 조건을 바꾸고 결과가 갖춰지면 done()을 부른다. 서버를 기다리는 동안은 앞 결과가 그대로 보인다. */
    async run(q, scope, done, { force = false } = {}) {
      q = q.trim().toLowerCase();
      if (!force && q === this.q && scope === this.scope && !this._ctl) { done(); return; }
      if (this._ctl) { this._ctl.abort(); this._ctl = null; }
      if (scope === 'title' || !q || /^#\d+$/.test(q)) { Object.assign(this, { q, scope, hits: null }); done(); return; }
      const ctl = this._ctl = new AbortController();
      try {
        const r = await fetch(`/history/search?scope=${scope}&q=${encodeURIComponent(q)}`, { signal: ctl.signal });
        const d = await r.json();
        if (!r.ok) throw new Error(d.error || '검색 실패');
        if (this._ctl !== ctl) return;
        this._ctl = null;
        Object.assign(this, { q, scope, hits: d.hits || {} });
      } catch (e) {
        if (this._ctl !== ctl) return;           // 다음 검색이 이미 시작됐다
        this._ctl = null;
        _ysToast('검색하지 못했습니다 — 잠시 뒤 다시 시도하세요');
        return;
      }
      done();
    },
    matches(item) {
      if (!this.q) return true;
      const id = /^#(\d+)$/.exec(this.q);
      if (id) return item.item_id === Number(id[1]);
      if (this.hits) return item.item_id in this.hits;
      return [item.title, item.title_ko, item.uploader].some(t => (t || '').toLowerCase().includes(this.q));
    },
    words() { return this.hits ? this.q.split(/\s+/).filter(Boolean) : []; },
    /** 카드에 보일 일치 문장(단어 강조). 본문 검색이 아니면 빈 글. */
    snippet(item) {
      const text = this.hits && this.hits[item.item_id];
      if (!text) return '';
      const re = _wordsRe(this.words());
      return `<div class="hist-card-hit">${text.split(re).map((t, i) => i % 2 ? `<mark class="ys-hit">${escapeHtml(t)}</mark>` : escapeHtml(t)).join('')}</div>`;
    },
  };
  /** 켜진 조건을 하나씩 끌 수 있는 칩으로 — list: [[조건 이름, 글자], …], 누르면 onOff(조건 이름) */
  function filterChips(el, list, onOff) {
    el.innerHTML = list.map(([k, label]) =>
      `<button type="button" class="filter-chip" data-filter="${k}" title="이 조건 끄기" aria-label="${escapeHtml(label)} 필터 끄기"><span>${escapeHtml(label)}</span><b aria-hidden="true">✕</b></button>`).join('');
    el.hidden = !list.length;
    el.onclick = e => { const b = e.target.closest('.filter-chip'); if (b) onOff(b.dataset.filter); };
  }
  function _wordsRe(words) {
    return new RegExp('(' + [...words].sort((a, b) => b.length - a.length).map(w => w.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')).join('|') + ')', 'gi');
  }
  /** 화면에 그린 글에서 단어를 강조한다(화면 전용 — 복사·블로그·파일은 원문 md를 쓴다). 반환: 강조한 요소들. */
  function markWords(root, words) {
    const done = root.querySelectorAll('mark.ys-hit');
    if (done.length || !words.length) return [...done];
    const re = _wordsRe(words), hits = [], nodes = [];
    const walk = document.createTreeWalker(root, NodeFilter.SHOW_TEXT, {
      acceptNode: n => n.parentElement.closest('.sum-head-sticky, button, textarea, .katex, .kf-time, .kf-strip')
        ? NodeFilter.FILTER_REJECT : NodeFilter.FILTER_ACCEPT });
    while (walk.nextNode()) nodes.push(walk.currentNode);
    for (const n of nodes) {
      const parts = n.data.split(re);
      if (parts.length < 2) continue;
      n.replaceWith(...parts.map((t, i) => {
        if (i % 2 === 0) return document.createTextNode(t);
        const m = document.createElement('mark');
        m.className = 'ys-hit'; m.textContent = t; hits.push(m);
        return m;
      }));
    }
    return hits;
  }

  /* ── 읽던 자리(2026-12-31) — 소제목과 그 안의 몇 번째 문단인지로 적는다. 캡처가 빠지는 몰입형에서도,
     글자 크기를 바꿔도 같은 글로 돌아온다. 기기마다 따로 기억하고(localStorage ytReadPlace) 읽음 처리하면 지운다. ── */
  const _PLACE_KEY = 'ytReadPlace', _PLACE_MAX = 300;
  function _placeBlocks(section) {
    return [...section.querySelectorAll('p, li, tr, pre, blockquote')]
      .filter(el => !el.closest('.summary-memo, .kf-strip, .sec-edit-box') && el.getClientRects().length);
  }
  function _placeLine(scroller) {               // 고정 제목 바로 아래 — 글이 보이기 시작하는 높이
    const head = scroller.querySelector(':scope > .sum-head-sticky');
    return scroller.getBoundingClientRect().top + (head ? head.offsetHeight : 0) + 8;
  }
  const readPlace = {
    _timer: 0, _pending: null, _toast: null,
    /** 지금 자리. 첫 소제목 앞이면 null, 요약이 아직 없으면 undefined. */
    get(scroller) {
      const keys = summarySectionKeys(scroller);
      if (!keys.length) return undefined;
      const line = _placeLine(scroller);
      if (keys[0][0].closest('.sum-topic-section').getBoundingClientRect().top > line) return null;
      const [h3, key] = keys.find(([h]) => h.closest('.sum-topic-section').getBoundingClientRect().bottom > line) || keys[keys.length - 1];
      const blocks = _placeBlocks(h3.closest('.sum-topic-section'));
      const n = blocks.findIndex(b => b.getBoundingClientRect().bottom > line + h3.offsetHeight);
      const el = n >= 0 ? blocks[n] : h3.closest('.sum-topic-section');
      const r = el.getBoundingClientRect();
      return { key, n, off: Math.round(Math.max(0, r.top - line)), part: r.top < line ? +((line - r.top) / r.height).toFixed(3) : 0 };
    },
    restore(scroller, place) {
      if (!place) return false;
      const hit = summarySectionKeys(scroller).find(([, key]) => key === place.key);
      if (!hit) return false;
      const section = hit[0].closest('.sum-topic-section');
      const el = (place.n >= 0 && _placeBlocks(section)[place.n]) || section;
      const r = el.getBoundingClientRect();
      scroller.scrollTop += r.top + place.part * r.height - place.off - _placeLine(scroller);
      return true;
    },
    _all() { try { return JSON.parse(localStorage.getItem(_PLACE_KEY) || '{}') || {}; } catch (e) { return {}; } },
    _write(all) {
      const ids = Object.keys(all);
      if (ids.length > _PLACE_MAX) ids.sort((a, b) => all[a].at - all[b].at).slice(0, ids.length - _PLACE_MAX).forEach(id => delete all[id]);
      try { localStorage.setItem(_PLACE_KEY, JSON.stringify(all)); } catch (e) { /* 저장 불가 — 이어 읽기만 빠진다 */ }
    },
    saved(itemId) { return this._all()[itemId] || null; },
    /** 스크롤할 때 부른다 — 멈추고 0.4초 뒤에 적는다. */
    track(scroller, itemId) {
      this._pending = { scroller, itemId };
      clearTimeout(this._timer);
      this._timer = setTimeout(() => this.flush(), 400);
    },
    flush() {
      clearTimeout(this._timer);
      const p = this._pending;
      this._pending = null;
      if (!p || p.scroller.dataset.noteItem !== String(p.itemId) || !p.scroller.getClientRects().length) return;
      const place = this.get(p.scroller);
      if (place === undefined) return;
      const all = this._all();
      if (place) all[p.itemId] = { ...place, at: Date.now() };
      else if (all[p.itemId]) delete all[p.itemId];
      else return;
      this._write(all);
    },
    /** 요약 창을 닫거나 다른 것을 열 때 — 마지막 자리를 적고 이어 읽기 알림을 거둔다. */
    leave() {
      this.flush();
      if (this._toast && this._toast === _undo) _finishUndo(false);
      this._toast = null;
    },
    clear(itemId) {
      clearTimeout(this._timer);
      this._pending = null;
      const all = this._all();
      if (all[itemId]) { delete all[itemId]; this._write(all); }
    },
  };
  if (typeof window !== 'undefined' && window.addEventListener) window.addEventListener('pagehide', () => readPlace.flush());

  /** 요약을 연 직후 첫 자리 — 본문 검색으로 왔으면 찾은 단어로, 아니면 읽던 자리로. 옮겼으면 true. */
  function landSummary(scroller, itemId) {
    const words = itemSearch.words();
    const hits = markWords(scroller, words);
    if (words.length) {
      const own = el => !!el.closest('.summary-memo') === (itemSearch.scope === 'notes');
      const first = hits.find(el => own(el) && !el.closest('.ys-tldr')) || hits.find(own) || hits[0];
      if (!first) {
        if (itemSearch.scope === 'transcript') _ysToast('요약에는 없는 말입니다 — 카드 ⋯ 메뉴의 전사 보기에서 찾을 수 있습니다');
        return false;
      }
      const card = first.closest('details');
      if (card) card.open = true;
      scroller.scrollTop += first.getBoundingClientRect().top - scroller.getBoundingClientRect().top - scroller.clientHeight * 0.35;
      return true;
    }
    const back = readPlace.restore(scroller, readPlace.saved(itemId));
    if (back) {
      readPlace._toast = undoToast('읽던 곳부터 이어서 봅니다', { label: '처음부터', ms: 4000, raise: true, onUndo: () => { scroller.scrollTop = 0; } });
    }
    return back;
  }
  /** 전사 원문 — 전사 검색 중이면 찾은 말을 강조하고 첫 자리로 간다. */
  function showTranscript(el, text) {
    el.textContent = text;
    el.scrollTop = 0;
    const first = markWords(el, itemSearch.words())[0];
    if (first) el.scrollTop += first.getBoundingClientRect().top - el.getBoundingClientRect().top - el.clientHeight * 0.35;
  }
  /** 읽기 진행바 — 폭 대신 transform이라 스크롤할 때마다 배치를 다시 계산하지 않는다. */
  function paintProgress(bar, scroller) {
    const max = scroller ? scroller.scrollHeight - scroller.clientHeight : 0;
    bar.style.transform = `scaleX(${max > 4 ? Math.min(1, scroller.scrollTop / max) : 0})`;
  }

  /* ── 영상 모음 필터(2026-11-22 사용자 지시 — 채널 팝업의 '영상 모음' 탭) — PC·폰 공용 ──
     /collections/members로 모음마다 이름·요약된 이력 id를 받아 둔다. 상태는 histFilter.collection(슬러그). */
  let _collections = null, _collectionsAt = 0;
  const collections = {
    async load(force = false) {
      if (!force && _collections && Date.now() - _collectionsAt < 60000) return _collections;
      try {
        const d = await (await fetch('/collections/members', { cache: 'no-store' })).json();
        _collections = (d.collections || []).map(c => ({ ...c, ids: new Set(c.item_ids || []) }));
        _collectionsAt = Date.now();
      } catch (e) { _collections = _collections || []; }
      return _collections;
    },
    list() { return _collections || []; },
    get(slug) { return (_collections || []).find(c => c.slug === slug) || null; },
    has(slug, itemId) { const c = this.get(slug); return !c || c.ids.has(itemId); },   // 목록을 못 받았으면 거르지 않는다
  };

  /** YYYYMMDD → "YYYY-MM-DD" (그 외 형식은 원본 반환). */
  function fmtDate(d) {
    const s = String(d || '');
    const m = s.match(/^(\d{4})(\d{2})(\d{2})$/);
    return m ? `${m[1]}-${m[2]}-${m[3]}` : s;
  }

  /* ── 이력 카드 공용 표기(2026-11-20 사용자 승인 디자인 개선 — PC·폰·요약 메타가 서로 달랐다) ── */
  /** YYYYMMDD·YYYY-MM-DD·YYYY/MM/DD → "YY.MM.DD"(요약 메타와 같은 표기). 그 외는 원본. */
  function fmtDateShort(d) {
    const m = String(d || '').match(/^(\d{4})[-/]?(\d{2})[-/]?(\d{2})/);
    return m ? `${m[1].slice(2)}.${m[2]}.${m[3]}` : String(d || '');
  }
  /** 초 → "12:24"·"1:02:03"(영상 길이 배지 — PC·폰·영상 모음 공통). */
  function fmtClock(secs) {
    if (!secs || secs <= 0) return '';
    const h = Math.floor(secs / 3600), m = Math.floor((secs % 3600) / 60), x = Math.floor(secs % 60);
    const ss = String(x).padStart(2, '0');
    return h ? `${h}:${String(m).padStart(2, '0')}:${ss}` : `${m}:${ss}`;
  }
  /** 카드 제목 — 번역 제목이 있으면 그것을 크게, 원제를 아래 작게. 반환 {main, orig}(orig는 없으면 ''). */
  function cardTitles(item) {
    const ko = (item.title_ko || '').trim(), t = item.title || '';
    return ko && ko !== t ? { main: ko, orig: t } : { main: t, orig: '' };
  }
  /** 카드 ⋯ 메뉴 — 덜 쓰는 동작(전사·YouTube·삭제)을 한 곳에(블로그 발행 메뉴와 같은 모양).
   *  items: [{label, onClick, danger, disabled}] */
  function openCardMenu(anchorEl, items) {
    if (typeof document === 'undefined') return;
    const had = anchorEl._cardMenu && anchorEl._cardMenu.isConnected;
    document.querySelectorAll('.ys-blog-menu').forEach(m => m.remove());
    if (had) { anchorEl._cardMenu = null; return; }          // 같은 버튼을 다시 누르면 닫기
    const menu = document.createElement('div');
    menu.className = 'ys-blog-menu ys-card-menu';
    menu.setAttribute('role', 'menu');
    function close() {
      menu.remove();
      anchorEl._cardMenu = null;
      document.removeEventListener('keydown', onKey, true);
      document.removeEventListener('pointerdown', onOut, true);
      window.removeEventListener('scroll', close, true);
    }
    function onKey(e) { if (e.key === 'Escape') { e.stopPropagation(); close(); anchorEl.focus(); } }
    function onOut(e) { if (!menu.contains(e.target) && !anchorEl.contains(e.target)) close(); }
    for (const it of items) {
      const b = document.createElement('button');
      b.type = 'button';
      b.className = 'ys-blog-menu-item' + (it.danger ? ' danger' : '');
      b.setAttribute('role', 'menuitem');
      b.disabled = !!it.disabled;
      const t = document.createElement('span');
      t.className = 'ys-blog-menu-label';
      t.textContent = it.label;
      b.appendChild(t);
      if (!it.disabled) b.onclick = e => { e.stopPropagation(); close(); it.onClick(); };
      menu.appendChild(b);
    }
    menu.addEventListener('click', e => e.stopPropagation());   // 카드 클릭(요약 열기)으로 번지지 않게
    document.body.appendChild(menu);
    anchorEl._cardMenu = menu;
    const r = anchorEl.getBoundingClientRect();
    const h = menu.offsetHeight, w = menu.offsetWidth;
    let top = r.bottom + 6;
    if (top + h > window.innerHeight - 8) top = r.top - h - 6;
    menu.style.top = Math.max(8, top) + 'px';
    menu.style.left = Math.max(8, Math.min(r.right - w, window.innerWidth - w - 8)) + 'px';
    setTimeout(() => {
      document.addEventListener('keydown', onKey, true);
      document.addEventListener('pointerdown', onOut, true);
      window.addEventListener('scroll', close, true);
    }, 0);
    return menu;
  }

  /** YouTube URL → videoId ('' if 추출 실패). */
  function ytVideoId(url) {
    if (!url) return '';
    try {
      const u = new URL(url);
      const h = u.hostname.replace(/^www\./, '');
      if (h === 'youtu.be') return u.pathname.slice(1).split('/')[0];
      if (h.endsWith('youtube.com')) {
        const v = u.searchParams.get('v');
        if (v) return v;
        const m = u.pathname.match(/^\/(?:shorts|embed|v|live)\/([^/?#]+)/);
        if (m) return m[1];
      }
    } catch (_) {}
    return '';
  }

  // ── 이력 관련 API 호출(엔드포인트 경로를 한 곳에서 관리) ──────────
  function _historyRef(ref, legacyKey) {
    return Number.isInteger(ref) ? { item_id: ref } : { [legacyKey]: ref };
  }

  async function apiMarkRead(ref, isRead) {
    const r = await fetch('/history/mark_read', {
      method: 'PATCH',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ ..._historyRef(ref, 'txt_path'), is_read: isRead }),
    });
    if (r.ok && isRead) readPlace.clear(ref);
    return r.ok ? r.json() : null;
  }

  async function apiBookmark(ref, on) {
    const r = await fetch('/history/bookmark', {
      method: 'PATCH',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ ..._historyRef(ref, 'txt_path'), bookmark: on }),
    });
    return r.ok ? r.json() : null;
  }

  async function apiDeleteItem(ref) {
    const r = await fetch('/history/item', {
      method: 'DELETE',
      keepalive: true,   // 되돌리기 대기 뒤 페이지를 떠나며 보내는 경우에도 전송되게
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(_historyRef(ref, 'txt_path')),
    });
    return r.ok ? r.json() : null;
  }

  /* 발행한 블로그 글 삭제(2026-10-19). 확인은 호출하는 쪽이 받는다. */
  async function apiDeleteBlog(ref) {
    const r = await fetch('/history/delete-blog', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(_historyRef(ref, 'path')),
    });
    return r.json();
  }

  /* 요약을 블로그스팟에 발행(즉시 공개). 서버가 hermes_blogger로 올리고 items에 기록한다. */
  async function apiPublishBlog(ref, title, html) {
    const r = await fetch('/history/publish-blog', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ ..._historyRef(ref, 'path'), title, html }),
    });
    return r.json();
  }

  /** signal: 다른 영상을 열면 취소한다. 늦게 온 응답은 AbortError로 끝나 인물 목록도 건드리지 않는다. */
  async function apiSummaryContent(ref, { signal } = {}) {
    const r = await fetch('/summary/content', {
      method: 'POST', signal,
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(_historyRef(ref, 'path')),
    });
    const d = await r.json();
    if (signal) {
      signal.throwIfAborted();
      _people = Array.isArray(d && d.people) ? d.people : [];   // 인명 소개 토스트용(decoratePeople)
      _videoId = ytVideoId(d && d.webpage_url);                  // 캡처 확대 창의 '그 시점 보기'용
    }
    return d;
  }

  /* ── 인명 소개(2026-10-06) ─────────────────────────────────────────
     서버(name_fix)가 확인한 인물의 이 요약 속 표기(forms)를 찾아 **글 전체에서 첫 등장 한 번만**
     점선 밑줄로 표시하고, 누르면 그 낱말 바로 곁에 어두운 소개 창을 띄운다. 창의 '제외'는 그 인물을
     yt·td 인명 소개에서 모두 뺀다(각주 제외와 같은 방식, 되돌리기 가능). 소개는 서버 캐시에서 온다. */
  let _people = [], _videoId = '';
  // 제목(h1·메타정보 표의 제목 칸)은 인명 링크 대상이 아니다(2026-10-15 사용자 지시) — 메타정보 표는 통째로 건너뛴다.
  // 제목 머리 영역(원제 병기 .sum-title-orig·업로더 칩 줄 .ys-meta)도 건너뛴다(2026-10-31 사용자 지시) — 여기서 첫 등장을
  // 가져가면 본문의 같은 인명에는 소개가 안 붙었다(Robert Caro·Mustafa Suleyman·Daniela Amodei).
  // 한눈 요약(.ys-tldr 카드, 카드로 안 바뀐 '## 한눈 요약' 섹션)도 건너뛴다(같은 날 사용자 지시) — 기본 접힘이라
  // 첫 등장을 거기 붙이면 본문에서는 소개 링크가 안 보였다.
  // 제목·소제목(h1~h6)엔 인명 링크를 달지 않는다(소제목은 2026-11-01 사용자 지시) — 본문 첫 등장에 붙는다.
  const _PERSON_SKIP = 'h1, h2, h3, h4, h5, h6, a, code, pre, figcaption, .person-name, .term-note, .term-tip, .kf-strip, button, .ys-tldr-title, '
    + '.sum-head-sticky, .sum-title-orig, .ys-meta, .ys-tldr, [data-person-skip]';
  // 표기(forms)를 본문 텍스트에서 찾아 **글 전체에서 첫 등장 한 번만** makeSpan(표기, 목록 순번)으로 감싼다.
  // 화면(decoratePeople)과 블로그 내보내기(_bloggerPeople)가 같은 규칙을 쓴다. seen = 이미 표시한 순번.
  // '## 2. 한눈 요약' 섹션(카드로 안 바뀐 경우)과 '## 1. 메타정보' 바로 뒤 표(제목·업로더 칸)에 건너뛰기 표시를 단다.
  // 메타정보 표는 한글 표기 바꾸기(_koreanizePeople)도 건너뛴다(data-meta-skip — 제목은 인명 대상이 아니다).
  function _markPersonSkip(root) {
    root.querySelectorAll('h2, h3').forEach(h => {
      if (!/한눈\s*요약|TL;?DR/i.test(h.textContent || '')) return;
      for (let el = h.nextElementSibling; el && !/^H[1-6]$/.test(el.tagName); el = el.nextElementSibling) {
        el.dataset.personSkip = '1';
      }
    });
    root.querySelectorAll('h2, h3').forEach(h => {
      if (!/메타\s*정보/.test(h.textContent || '')) return;
      let el = h.nextElementSibling;
      while (el && !/^H[1-6]$/.test(el.tagName)) {
        if (el.matches('table') || el.querySelector('table')) { el.dataset.personSkip = '1'; el.dataset.metaSkip = '1'; break; }
        el = el.nextElementSibling;
      }
    });
  }
  /* 한글 표기를 고른 인물(2026-12-13 사용자 지시 '외국인이지만 내가 원하는 건 한글명으로', persons.prefer_korean, yt·td 공통) —
     서버가 준 display {본문 로마자 표기: 한글 표기}로 그려진 글자만 바꾼다(요약 원문·이름 교정은 그대로). 한눈 요약·소제목도
     바꾸고, 제목 머리·메타정보 표·코드는 두지 않는다. 화면(keep=true)은 원래 표기를 담은 .ko-name으로 감싸 되돌릴 수 있게 하고,
     블로그(keep=false)는 글자만 바꾼다. 바꾼 한글 표기를 forms에 더해 소개 밑줄이 그대로 붙는다. 바꾼 개수를 돌려준다. */
  const _KO_SKIP = 'h1, code, pre, .ko-name, .sum-head-sticky, .sum-title-orig, .ys-meta, [data-meta-skip]';
  function _koreanizePeople(root, people, keep) {
    const pairs = [];
    (people || []).forEach(p => {
      if (!p || !p.prefer_korean) return;
      Object.entries(p.display || {}).forEach(([f, ko]) => { if (f && ko) pairs.push({ f, ko, p }); });
    });
    if (!pairs.length) return 0;
    _markPersonSkip(root);
    pairs.sort((a, b) => b.f.length - a.f.length);
    const esc = x => x.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
    const re = new RegExp('(' + pairs.map(x => esc(x.f)).join('|') + ')', 'g');
    const byForm = new Map(pairs.map(x => [x.f, x]));
    let n = 0;
    const walk = (node) => {
      if (node.nodeType === 1) {
        if (node.matches && node.matches(_KO_SKIP)) return;
        Array.from(node.childNodes).forEach(walk);
        return;
      }
      if (node.nodeType === 11) { Array.from(node.childNodes).forEach(walk); return; }
      if (node.nodeType !== 3 || !node.nodeValue) return;
      const text = node.nodeValue;
      re.lastIndex = 0;
      let m, last = 0, out = null;
      while ((m = re.exec(text))) {
        if (!_koNameOk(text, m.index, m[0])) continue;
        const x = byForm.get(m[0]);
        out = out || [];
        out.push(text.slice(last, m.index));
        if (keep) {
          const span = document.createElement('span');
          span.className = 'ko-name';
          span.dataset.pid = String(x.p.id);
          span.dataset.orig = m[0];
          span.textContent = x.ko;
          out.push(span);
        } else out.push(x.ko);
        last = m.index + m[0].length;
        n++;
      }
      if (out) {
        out.push(text.slice(last));
        const frag = document.createDocumentFragment();
        out.forEach(v => frag.appendChild(typeof v === 'string' ? document.createTextNode(v) : v));
        node.parentNode.replaceChild(frag, node);
      }
    };
    walk(root);
    pairs.forEach(({ p, ko }) => { if (!(p.forms || []).includes(ko)) p.forms = [...(p.forms || []), ko]; });
    return n;
  }
  // 바꿔도 되는 자리인가 — 낱말 안이 아니고, 한 낱말 표기(성)는 앞에 다른 로마자 낱말이 붙으면(Melania Trump), 어떤 표기든 뒤에 대문자 낱말·Jr가 이어지면(Trump Media·Trump Jr.) 두고, 주소·해시태그 안도 건드리지 않는다(wm·sa·td와 같은 규칙).
  function _koNameOk(text, at, form) {
    const prev = text[at - 1] || ' ', next = text[at + form.length] || ' ';
    if (/[가-힣A-Za-z0-9_\/@#.]/.test(prev) || /[A-Za-z0-9_\/]/.test(next)) return false;
    // 하이픈은 건너편이 로마자·숫자일 때만 막는다(주소 Elon-Musk·Trump-Xi는 두고 Musk-트럼프는 바꾼다)
    if ((prev === '-' && /[A-Za-z0-9]/.test(text[at - 2] || '')) || (next === '-' && /[A-Za-z0-9]/.test(text[at + form.length + 1] || ''))) return false;
    if (/^\s+(?:[A-Z][a-z]|Jr\b|Sr\b)/.test(text.slice(at + form.length))) return false;
    return /\s/.test(form) || !/[A-Z][A-Za-z.]*\s+$/.test(text.slice(0, at));
  }
  function _unkoreanizePerson(pid) {
    document.querySelectorAll(`.ko-name[data-pid="${pid}"]`).forEach(el => {
      const pn = el.querySelector('.person-name');
      if (pn) pn.textContent = el.dataset.orig; else el.textContent = el.dataset.orig;
      const parent = el.parentNode;
      el.replaceWith(...el.childNodes);
      parent.normalize();
    });
  }
  function _wrapPeopleNames(root, list, seen, makeSpan) {
    const live = list.map((p, i) => ({ p, i })).filter(x => !x.p.excluded);
    const forms = [];
    live.forEach(({ p, i }) => (p.forms || []).forEach(f => { if (f && f.length >= 2) forms.push({ f, i }); }));
    if (!forms.length) return;
    forms.sort((a, b) => b.f.length - a.f.length);
    const esc = x => x.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
    const re = new RegExp('(' + forms.map(x => esc(x.f)).join('|') + ')', 'g');
    const byForm = new Map(forms.map(x => [x.f, x.i]));
    _markPersonSkip(root);
    const walk = (node) => {
      if (node.nodeType === 1) {
        if (node.matches && node.matches(_PERSON_SKIP)) return;
        Array.from(node.childNodes).forEach(walk);
        return;
      }
      if (node.nodeType === 11) { Array.from(node.childNodes).forEach(walk); return; }   // template.content
      if (node.nodeType !== 3 || !node.nodeValue) return;
      const text = node.nodeValue;
      re.lastIndex = 0;
      let m, last = 0, frag = null;
      while ((m = re.exec(text))) {
        const prev = text[m.index - 1] || ' ', next = text[m.index + m[0].length] || ' ';
        if (/[가-힣A-Za-z]/.test(prev) || /[A-Za-z]/.test(next)) continue;   // 낱말 안은 건너뜀
        const i = byForm.get(m[0]);
        if (seen.has(i)) continue;                                          // 한 글에서 한 번만
        seen.add(i);
        frag = frag || document.createDocumentFragment();
        frag.appendChild(document.createTextNode(text.slice(last, m.index)));
        frag.appendChild(makeSpan(m[0], i));
        last = m.index + m[0].length;
      }
      if (frag) {
        frag.appendChild(document.createTextNode(text.slice(last)));
        node.parentNode.replaceChild(frag, node);
      }
    };
    walk(root);
  }
  function decoratePeople(root, people) {
    if (!root) return;
    const all = people || _people || [];   // 렌더 직후엔 방금 받은 목록(같은 root를 다른 요약에 다시 쓰므로 root 값을 쓰지 않는다)
    root._allPeople = all;
    _peopleRoots.add(root);
    _koreanizePeople(root, all, true);
    const list = all.filter(p => p && p.bio && (p.forms || []).length);
    root._people = list;
    if (!list.some(p => !p.excluded)) return;
    const seen = new Set(root.querySelectorAll('.person-name').length
      ? [...root.querySelectorAll('.person-name')].map(e => Number(e.dataset.person)) : []);
    _wrapPeopleNames(root, list, seen, (form, i) => {
      const span = document.createElement('span');
      span.className = 'person-name';
      span.dataset.person = String(i);
      span.dataset.pid = String(list[i].id);
      span.textContent = form;
      return span;
    });
    if (!root._personClick) {
      root._personClick = true;
      root.addEventListener('click', (e) => {
        const el = e.target.closest && e.target.closest('.person-name');
        if (!el || !root.contains(el)) return;
        e.preventDefault(); e.stopPropagation();
        _showPersonToast(root, Number(el.dataset.person), el);
      });
    }
  }
  const _peopleRoots = new Set();          // 같은 요약을 그린 화면들(일반·몰입형) — 제외는 모두에 반영
  function _unwrapPerson(pid) {
    document.querySelectorAll(`.person-name[data-pid="${pid}"]`).forEach(el => {
      const parent = el.parentNode;
      el.replaceWith(document.createTextNode(el.textContent));
      parent.normalize();
    });
  }
  async function _setPersonExcluded(p, excluded) {
    try {
      const r = await fetch('/people/excluded', {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ person_id: p.id, excluded }),
      });
      return (await r.json()).ok;
    } catch (e) { return false; }
  }
  /* 설정 '인물 제외' 탭의 목록(2027-01-01 사용자 지시) — 소개 창의 '되돌리기'는 창이 닫히면 사라지므로
     여기서 언제든 되살린다. PC·모바일이 같은 목록을 그린다. 되살리면 다음에 글을 열 때부터 밑줄이 다시 붙는다. */
  async function renderExcludedPeople(box) {
    if (!box) return;
    let people;
    try {
      const r = await fetch('/people/excluded', { headers: { Accept: 'application/json' } });
      if (!r.ok) throw new Error('HTTP ' + r.status);
      people = (await r.json()).people || [];
    } catch (e) {
      box.innerHTML = '<span class="term-excl-empty">목록을 불러오지 못했습니다</span>';
      return;
    }
    box.innerHTML = people.length ? people.map((p, i) => {
      const sub = [p.english ? p.korean : '', p.affiliation].filter(Boolean).join(' · ');
      return `<div class="people-excl-row" title="${attrEscape(p.bio || '')}"><span class="people-excl-who"><b>${escapeHtml(p.english || p.korean || '')}</b>`
        + `${sub ? `<small>${escapeHtml(sub)}</small>` : ''}</span><button type="button" class="people-excl-back" data-i="${i}">되살리기</button></div>`;
    }).join('') : '<span class="term-excl-empty">없음 — 인물 소개 창에서 제외하면 여기에 쌓입니다</span>';
    box.querySelectorAll('.people-excl-back').forEach(b => b.addEventListener('click', async () => {
      const p = people[Number(b.dataset.i)], name = p.english || p.korean;
      b.disabled = true;
      if (!(await _setPersonExcluded(p, false))) { b.disabled = false; _ysToast('되살리지 못했습니다'); return; }
      await renderExcludedPeople(box);
      undoToast(`${name} 소개를 되살렸습니다`, { label: '다시 제외', onUndo: async () => {
        if (!(await _setPersonExcluded(p, true))) _ysToast('다시 제외하지 못했습니다');
        renderExcludedPeople(box);
      } });
    }));
  }
  // 소개 창의 '한글로 보기' 단추 — 원문 철자와 한글 표기가 모두 있는 외국인만(yt·td 공통, persons.prefer_korean)
  function _koButtonHtml(p) {
    if (!p.english || !p.korean || !Object.keys(p.display || {}).length) return '';
    return p.prefer_korean
      ? `<button type="button" class="pt-kobtn" title="원문 철자(${attrEscape(p.english)})로 되돌리기(yt·td 공통)" aria-label="원문 표기로">A</button>`
      : `<button type="button" class="pt-kobtn" title="'${attrEscape(p.korean)}'(한글)로 보기 — 화면·블로그, yt·td 공통, 요약 원문은 그대로" aria-label="한글로 보기">가</button>`;
  }
  async function _setPersonKorean(p, on) {
    try {
      const r = await fetch('/people/korean', {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ person_id: p.id, on }),
      });
      return (await r.json()).ok;
    } catch (e) { return false; }
  }
  function _placePop(t, anchor) {
    const r = anchor.getBoundingClientRect(), m = 12;
    t.style.left = '0px'; t.style.top = '0px';
    const w = t.offsetWidth, h = t.offsetHeight;
    let left = Math.min(Math.max(m, r.left + r.width / 2 - w / 2), window.innerWidth - w - m);
    const below = r.bottom + 8 + h <= window.innerHeight - m;
    const top = below ? r.bottom + 8 : Math.max(m, r.top - 8 - h);
    t.style.left = left + 'px'; t.style.top = top + 'px';
    t.classList.toggle('above', !below);
    t.style.setProperty('--arrow-x', Math.min(Math.max(14, r.left + r.width / 2 - left), w - 14) + 'px');
  }
  function _showPersonToast(root, i, anchor) {
    const p = (root._people || [])[i];
    if (!p) return;
    let t = document.getElementById('ys-person-toast');
    if (!t) {
      t = document.createElement('div');
      t.id = 'ys-person-toast';
      t.setAttribute('role', 'dialog');
      document.body.appendChild(t);
      const hide = () => t.classList.remove('show');
      document.addEventListener('click', (e) => {
        if (!e.target.closest('#ys-person-toast') && !e.target.closest('.person-name')) hide();
      }, true);
      document.addEventListener('keydown', (e) => { if (e.key === 'Escape') hide(); });
      document.addEventListener('scroll', (e) => { if (!t.contains(e.target)) hide(); }, true);
      window.addEventListener('resize', hide);
    }
    const name = p.english ? `${escapeHtml(p.english)}${p.korean ? ` <span class="pt-ko">${escapeHtml(p.korean)}</span>` : ''}`
                           : escapeHtml(p.korean || '');
    const src = (p.source && /^https?:\/\//.test(p.source)) ? `<a class="pt-src" href="${attrEscape(p.source)}" target="_blank" rel="noopener">출처</a>` : '';
    const when = /^\d{4}-\d{2}$/.test(p.checked || '') ? `<span class="pt-date">${p.checked.replace('-', '.')} 확인</span>` : '';
    t.innerHTML = `<div class="pt-name">${name}</div><div class="pt-bio">${escapeHtml(p.bio || '')}</div>`
      + `<div class="pt-foot">${src}${when}${_koButtonHtml(p)}<button type="button" class="pt-ex" title="인명 소개에서 빼기(yt·td 공통)" aria-label="인명 소개 제외"><svg viewBox="0 0 24 24" width="14" height="14" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="9" cy="8" r="4"/><path d="M2 21v-1a6 6 0 0 1 6-6h2a6 6 0 0 1 6 6v1"/><path d="M17 8h5"/></svg></button></div>`;
    const kb = t.querySelector('.pt-kobtn');
    if (kb) kb.onclick = async (e) => {
      e.stopPropagation();
      const on = !p.prefer_korean;
      if (!(await _setPersonKorean(p, on))) return;
      _peopleRoots.forEach(r => {
        if (!r.isConnected) return;
        (r._allPeople || []).forEach(x => { if (x.id === p.id) x.prefer_korean = on; });
        if (on) decoratePeople(r, r._allPeople);
      });
      p.prefer_korean = on;
      if (!on) _unkoreanizePerson(p.id);
      t.classList.remove('show');
    };
    t.querySelector('.pt-ex').onclick = async (e) => {
      e.stopPropagation();
      if (!(await _setPersonExcluded(p, true))) return;
      p.excluded = true;
      _unwrapPerson(p.id);
      t.querySelector('.pt-foot').innerHTML = `<span class="pt-done">제외했습니다</span><button type="button" class="pt-undo">되돌리기</button>`;
      t.querySelector('.pt-undo').onclick = async (ev) => {
        ev.stopPropagation();
        if (!(await _setPersonExcluded(p, false))) return;
        p.excluded = false;
        _peopleRoots.forEach(r => { if (r.isConnected && r._allPeople) decoratePeople(r, r._allPeople); });
        t.classList.remove('show');
      };
    };
    t.classList.add('show');
    _placePop(t, anchor);
  }

  /* ── 블로그 글의 인명 소개(2026-10-15 사용자 지시, B안: 앱과 같은 클릭 팝업) ──────────
     블로그 본문엔 앱 CSS·스크립트가 없어서 ① 인명 첫 등장을 인라인 점선 밑줄 span으로 감싸 소개를
     data-yp-* 속성에 싣고(스크립트가 안 도는 RSS·앱에선 title 툴팁이 대신한다) ② 글 끝에 작은 인라인
     스크립트 하나로 클릭 팝업을 띄운다. 홈 화면처럼 한 페이지에 글이 여럿이어도 리스너는 한 번만 단다.
     블로거 편집기가 &·< 를 바꿔도 깨지지 않게 스크립트에는 두 문자를 쓰지 않는다. 제외 버튼은 없다(읽기 전용). */
  const _BLOG_PEOPLE_JS = "(function(){var d=document,w=window;"
    + "var els=d.querySelectorAll('[data-yp-bio][title]');for(var k=0;k!==els.length;k++)els[k].removeAttribute('title');"
    + "if(w.__ypInit)return;w.__ypInit=1;var tip=null;"
    + "function hide(){if(tip)tip.style.display='none';}"
    + "function show(el){if(!tip){tip=d.createElement('div');tip.style.cssText='position:fixed;z-index:2147483000;display:none;padding:9px 12px 8px;border-radius:9px;background:#1f2329;color:#d5d8dc;border:1px solid #343a42;box-shadow:0 10px 30px rgba(0,0,0,.35);font-size:12.5px;line-height:1.55;word-break:keep-all;overflow-wrap:break-word;text-align:left;font-weight:400;';d.body.appendChild(tip);}"
    + "tip.textContent='';var n=d.createElement('div');n.style.cssText='font-weight:700;color:#fff;margin-bottom:3px;';n.textContent=el.getAttribute('data-yp-name')||el.textContent;"
    + "var ko=el.getAttribute('data-yp-ko');if(ko){var s=d.createElement('span');s.style.cssText='font-weight:400;color:#9aa0a6;margin-left:6px;font-size:.92em;';s.textContent=ko;n.appendChild(s);}"
    + "var b=d.createElement('div');b.textContent=el.getAttribute('data-yp-bio');tip.appendChild(n);tip.appendChild(b);"
    + "var src=el.getAttribute('data-yp-src');if(src){var a=d.createElement('a');a.href=src;a.target='_blank';a.rel='noopener';a.textContent='출처';a.style.cssText='display:inline-block;margin-top:5px;margin-right:8px;color:#8ab4f8;text-decoration:none;font-size:11.5px;';tip.appendChild(a);}"
    + "var dt=el.getAttribute('data-yp-date');if(dt){var q=d.createElement('span');q.style.cssText='display:inline-block;margin-top:5px;color:#7f868f;font-size:11.5px;';q.textContent=dt;tip.appendChild(q);}"
    + "tip.style.maxWidth=Math.min(260,w.innerWidth-24)+'px';tip.style.display='block';"
    + "var r=el.getBoundingClientRect(),tw=tip.offsetWidth,th=tip.offsetHeight;"
    + "var left=Math.max(12,Math.min(r.left+r.width/2-tw/2,w.innerWidth-tw-12));var top=r.bottom+8;"
    + "if(top+th>w.innerHeight-12)top=Math.max(12,r.top-8-th);tip.style.left=left+'px';tip.style.top=top+'px';}"
    + "d.addEventListener('click',function(e){var t=e.target;var el=t.closest?t.closest('[data-yp-bio]'):null;"
    + "if(el){e.preventDefault();show(el);return;}if(tip){if(!tip.contains(t))hide();}},true);"
    + "d.addEventListener('keydown',function(e){if(e.key==='Escape')hide();});"
    + "w.addEventListener('scroll',hide,true);w.addEventListener('resize',hide);})();";
  const _BLOG_PERSON_STYLE = 'border-bottom:1px dotted #8a8f98;cursor:pointer;';
  // root에 인명 span을 넣고, 하나라도 넣었으면 true. people은 /summary/content의 people.
  function _bloggerPeople(root, people) {
    _koreanizePeople(root, people, false);                    // 한글 표기를 고른 인물은 블로그에도 한글로
    const list = (people || []).filter(p => p && p.bio && (p.forms || []).length);
    if (!list.some(p => !p.excluded)) return false;
    let n = 0;
    _wrapPeopleNames(root, list, new Set(), (form, i) => {
      const p = list[i], name = (p.english || p.korean || form).trim();
      const span = document.createElement('span');
      span.setAttribute('data-yp-name', name);
      if (p.english && p.korean) span.setAttribute('data-yp-ko', p.korean);
      span.setAttribute('data-yp-bio', p.bio);
      if (p.source && /^https?:\/\//.test(p.source)) span.setAttribute('data-yp-src', p.source);
      if (/^\d{4}-\d{2}$/.test(p.checked || '')) span.setAttribute('data-yp-date', p.checked.replace('-', '.') + ' 확인');
      span.setAttribute('title', `${name} — ${p.bio}`);
      span.setAttribute('style', _BLOG_PERSON_STYLE);
      span.textContent = form;
      n++;
      return span;
    });
    return n > 0;
  }
  // 발행 직전에 그 요약의 인명 목록을 새로 받는다(다른 요약을 연 뒤의 전역 목록·방금 한 제외를 피해서).
  async function blogPeople(ref) {
    try { const d = await apiSummaryContent(ref); return Array.isArray(d && d.people) ? d.people : []; }
    catch (e) { return []; }                         // 인명 소개는 부가 기능 — 실패해도 발행은 그대로
  }

  /* ── 구글 블로거 포스팅용 변환 ────────────────────────────────────────
     블로거 본문은 외부 CSS/클래스를 못 쓰므로 **인라인 style**만 유효하다.
     이미지(kf-strip)는 /sframe 로컬 URL이라 블로그에서 깨지므로 제외한다.
     섹션·본문·강조·시각 라벨은 그대로 두고 서식만 입힌다.
     반환: {html, text} — 클립보드에 text/html + text/plain 동시 적재용. */
  const _BL = {           // 블로거 본문 인라인 스타일 팔레트(테마와 무관하게 읽히도록 보수적으로)
    h2:   'margin:2em 0 .7em;padding-bottom:.35em;border-bottom:2px solid #e8e3d8;font-size:1.35em;font-weight:700;line-height:1.4;',
    // 소제목: 본문보다 크게(18px/15px) 굵게 두어 구분한다. 형광펜 밑줄은 뺐다(2026-11-05 사용자 지시, wm과 통일).
    // inline-block이라 위아래 margin이 인접 문단과 상쇄되지 않으므로(블록끼리면 상쇄됨) 위 여백을 줄여 잡았다.
    h3:   'display:inline-block;margin:1.1em 0 .475em;'
        + 'font-size:18px;font-weight:700;line-height:1.45;color:#1a1a1a;',   // wm 블로그와 같은 크기(2026-11-05 지시, 화면은 그대로)
    // 본문은 font-weight를 명시한다 — 블로거 편집기가 붙여넣기 HTML을 span으로 재구성하면서
    // 소제목의 굵기(700)가 뒤따르는 본문까지 번지는 것을 막는다.
    // 본문 글자 크기는 여기서만 준다(2026-08-30 사용자 지시: 본문 15px). 래퍼는
    // 16px 그대로라 h2·푸터는 종전 크기를 유지한다 — 래퍼를
    // 줄이면 소제목까지 같이 작아진다.
    // 줄간격은 '글자 높이(1em) + 줄 사이 여백'이다. 문단 사이 간격(margin)은 그대로 두고
    // 줄 사이 여백만 2/3로 줄였다(0.9em → 0.6em, 2026-09-14 사용자 지시).
    p:    'margin:0 0 1.6em;line-height:1.6;font-weight:400;font-size:15px;',
    mark: 'font-size:.75em;font-weight:700;line-height:0;color:#3b82f6;',   // 본문 각주 별표(윗첨자, 2026-11-18)
    term: 'margin:-.85em 0 1.45em;padding-left:.4em;border-left:2px solid #d8dadd;'
        + 'font-size:12.5px;line-height:1.55;font-weight:400;color:#7a7f87;',
    termGroup: 'margin:-.85em 0 1.45em;padding:.28em .8em .28em .45em;border-left:2px solid #d8dadd;'
        + 'background:#f7f7f6;',
    termRow: 'margin:0;padding:0;font-size:12.5px;line-height:1.55;'
        + 'font-weight:400;color:#7a7f87;',
    originalTitle: 'margin:0 0 .25em;font-size:13px;font-weight:400;line-height:1.5;color:#7b8393;',
    li:   'margin:0 0 .7em;line-height:1.57;font-weight:400;font-size:15px;',
    ul:   'margin:0 0 1.6em;padding-left:1.3em;font-weight:400;',
    foot: 'margin:2.5em 0 0;padding-top:1em;border-top:1px solid #e8e3d8;font-size:.85em;color:#8a8279;line-height:1.5;',
  };

  /* 요약 md → 블로그 발행용 본문 DOM.
     남기는 것: '핵심 내용'의 소제목(h3)과 본문. 버리는 것: 이미지·마커·H1·메타표·한눈 요약·목차.
     반환: {root(DocumentFragment), title, url} */
  function _summaryBodyDom(md) {
    let src = String(md || '');
    // 1) 앱 전용 마커·이미지 스트립 제거(마커는 화면 칩용, 이미지는 로컬 URL이라 외부에서 깨짐)
    src = src.replace(/<!--\s*SUMMARY_(?:MODEL|COMPRESS):[\s\S]*?-->\s*/g, '');   // 화면 칩용 마커
    src = src.replace(/<div class="kf-strip">[\s\S]*?<\/div>\s*/g, '');
    src = src.replace(/^---\n[\s\S]*?\n---\n?/, '');            // YAML 프론트매터

    // 2) 마크다운 → HTML (앱 장식 없이 순수 변환. CJK 볼드·수식 보정은 공용 로직 재사용)
    src = _ensureGfmTables(_fixCjkEmphasis(src));
    const math = [];                                            // 수식은 KaTeX 대신 원문 유지(블로거엔 KaTeX 없음)
    src = src.replace(/\\\(([\s\S]+?)\\\)|\\\[([\s\S]+?)\\\]/g, (_, a, b) => {
      math.push(a || b); return '\x01M' + (math.length - 1) + '\x01';
    });
    let html = (global.marked && global.marked.parse) ? global.marked.parse(src) : escapeHtml(src);
    if (math.length) html = html.replace(/\x01M(\d+)\x01/g, (_, i) => '<i>' + escapeHtml(math[+i]) + '</i>');

    const tpl = document.createElement('template');
    tpl.innerHTML = html;
    const root = tpl.content;

    // 3) 섹션 정리: 본문(핵심 내용의 소제목+본문)만 남긴다.
    //    메타정보 표는 출처 URL만 뽑아 쓰고 제거, 한눈 요약·목차 섹션은 통째로 제거,
    //    '핵심 내용' 헤더는 그 아래 소제목만 남기면 되므로 헤더만 제거.
    let title = '', url = '', brief = null;   // brief = 한눈 요약 불릿(현재 내보내기에선 미사용)
    const h1 = root.querySelector('h1');
    if (h1) { title = h1.textContent.trim(); h1.remove(); }     // 제목은 블로거 '제목' 칸에 넣도록 본문에선 제외
    root.querySelectorAll('details').forEach(d => d.remove());  // 접이식 목차(있을 경우)

    const DROP_SEC = /한눈\s*요약|목\s*차|TL;?DR/i;              // 섹션 전체를 버릴 대상
    [...root.querySelectorAll('h2')].forEach(h => {
      const t = h.textContent.replace(/^\s*\d+\.\s*/, '');
      if (/메타\s*정보/.test(t)) {
        const tbl = h.nextElementSibling;
        if (tbl && tbl.tagName === 'TABLE') {
          const kv = {};
          tbl.querySelectorAll('tr').forEach(tr => {
            const c = tr.querySelectorAll('td,th');
            if (c.length >= 2) kv[c[0].textContent.trim()] = c[1].textContent.trim();
          });
          url = kv['URL'] || '';                                 // 출처 표기용으로만 보관
          tbl.remove();
        }
        h.remove();
      } else if (DROP_SEC.test(t)) {
        let n = h.nextElementSibling;                            // 다음 h2 전까지가 그 섹션
        const isTldr = /한눈\s*요약|TL;?DR/i.test(t);
        h.remove();
        while (n && n.tagName !== 'H2') {
          const nx = n.nextElementSibling;
          // 한눈 요약의 불릿은 버리지 않고 따로 보관한다(블로거 복사에서 상단 박스로 쓴다).
          if (isTldr && !brief && (n.tagName === 'UL' || n.tagName === 'OL')) brief = n.cloneNode(true);
          n.remove();
          n = nx;
        }
      } else if (/핵심\s*내용/.test(t)) {
        h.remove();                                              // 헤더만 제거, 하위 소제목·본문은 유지
      }
    });

    // 4) 소제목 정리 — 번호 접두어와 영상 시각([mm:ss])은 내보내기에 불필요
    root.querySelectorAll('h2').forEach(h => {
      h.textContent = h.textContent.replace(/^\s*\d+\.\s*/, '');
    });
    root.querySelectorAll('h3').forEach(h => {
      const m = h.textContent.match(/^([\s\S]*?)\s*\[\d{1,2}:\d{2}(?::\d{2})?\]\s*$/);
      if (m) h.textContent = m[1].trim();
    });
    root.querySelectorAll('img,figure,figcaption').forEach(el => el.remove());   // 잔여 이미지 방어
    _normalizeTermNotes(root);
    return { root, title, url, brief };
  }

  function mdToBloggerHtml(md, opts = {}) {
    const { root, title, url, brief } = _summaryBodyDom(md);
    summarySectionKeys(root).forEach(([h, key]) => h.setAttribute('data-summary-section', key));
    root.querySelectorAll('.sec-edit-btn, .sec-edit-box')
        .forEach(b => b.remove());                                   // 화면 전용 버튼·편집창
    _stripTermNoteWords(root);                                      // 각주 용어 클릭 표시

    // 블로거는 외부 CSS/클래스가 안 먹으므로 모든 서식을 인라인 style로 준다.
    root.querySelectorAll('h2').forEach(h => h.setAttribute('style', _BL.h2));
    root.querySelectorAll('h3').forEach(h => h.setAttribute('style', _BL.h3));
    root.querySelectorAll('p').forEach(p => p.setAttribute('style', _BL.p));
    root.querySelectorAll('.term-notes').forEach(box => box.setAttribute('style', _BL.termGroup));
    root.querySelectorAll('sup.term-mark').forEach(m => m.setAttribute('style', _BL.mark));
    root.querySelectorAll('p.term-note').forEach(p => {
      const grouped = p.parentElement && p.parentElement.classList.contains('term-notes');
      p.setAttribute('style', grouped ? _BL.termRow : _BL.term);
    });
    root.querySelectorAll('ul,ol').forEach(u => u.setAttribute('style', _BL.ul));
    root.querySelectorAll('li').forEach(li => li.setAttribute('style', _BL.li));
    root.querySelectorAll('a').forEach(a => {
      a.setAttribute('target', '_blank'); a.setAttribute('rel', 'noopener');
      a.setAttribute('style', 'color:#b0413e;text-decoration:underline;');
    });
    root.querySelectorAll('blockquote').forEach(b => b.setAttribute('style',
      'margin:0 0 1.3em;padding:.2em 0 .2em 1em;border-left:3px solid #e0d9cc;color:#666;'));
    root.querySelectorAll('code').forEach(c => c.setAttribute('style',
      'background:#f4f1eb;padding:.1em .35em;border-radius:3px;font-size:.92em;'));
    // 강조는 굵기를 명시(본문 400 지정과 짝을 이뤄 편집기 변환에도 살아남게)
    root.querySelectorAll('strong,b').forEach(s => s.setAttribute('style', 'font-weight:700;'));

    const hasPeople = _bloggerPeople(root, opts.people);   // 인명 첫 등장 → 클릭 소개(스크립트는 맨 끝에)

    // 5) 조립: 본문 → 출처 푸터
    const body = document.createElement('div');
    body.setAttribute('style', 'font-size:16px;font-weight:400;color:#242424;word-break:keep-all;');
    body.appendChild(root);
    // 섹션 제거로 남은 앞뒤 빈 텍스트 노드 정리(붙여넣기 시 불필요한 빈 줄 방지)
    while (body.firstChild && body.firstChild.nodeType === 3 && !body.firstChild.textContent.trim()) body.firstChild.remove();
    while (body.lastChild && body.lastChild.nodeType === 3 && !body.lastChild.textContent.trim()) body.lastChild.remove();
    const firstH = body.querySelector('h2,h3');   // 문서 첫 소제목은 위 여백 제거 (박스 삽입 전에 잡는다)
    if (firstH) firstH.setAttribute('style', firstH.getAttribute('style').replace(/margin:[^;]+;/, 'margin:0 0 .425em;'));

    // 한눈 요약은 블로거 복사에서 제외한다(2026-08-26) — 본문 소제목부터 시작.

    // 번역 제목은 Blogger 제목 필드에 쓰고, 원제는 원본 영상 링크와 함께 맨 아래 푸터에 둔다(2026-11-05).
    const translatedTitle = String(opts.translatedTitle || '').trim();
    const showOriginal = title && translatedTitle && title !== translatedTitle;
    if (showOriginal || url) {
      const foot = document.createElement('div');
      foot.setAttribute('style', _BL.foot);
      foot.setAttribute('data-summary-footer', '1');
      if (showOriginal) {
        const original = document.createElement('p');
        original.dataset.ysOriginalTitle = '1';
        original.setAttribute('style', _BL.originalTitle);
        original.textContent = `원제 : ${title}`;
        foot.appendChild(original);
      }
      if (url) {                                   // 출처는 원본 영상 링크만 남긴다
        const link = document.createElement('div');
        link.innerHTML = `원본 영상: <a href="${attrEscape(url)}" target="_blank" rel="noopener" style="color:#b0413e;">${attrEscape(url)}</a>`;
        foot.appendChild(link);
      }
      body.appendChild(foot);
    }

    // 6) 서식 붙여넣기가 안 되는 편집기를 위한 평문 대체본
    const text = body.textContent.replace(/\n{3,}/g, '\n\n').trim();
    if (hasPeople) {                               // 평문에 스크립트 글자가 섞이지 않게 text 다음에 붙인다
      const sc = document.createElement('script');
      sc.textContent = _BLOG_PEOPLE_JS;
      body.appendChild(sc);
    }
    return { html: body.outerHTML, text, title };
  }

  /* ── X 아티클용 복사(2026-12-14 사용자 지시) ──
     X 아티클 편집기는 제목 칸이 따로 있고, 본문은 소제목·굵게·기울임·취소선·링크·평평한 목록·인용만 받는다
     (표·중첩 목록·코드 블록·구분선 없음). 본문은 블로그 발행과 같다(_summaryBodyDom: 메타·한눈 요약·목차·캡처
     이미지 제외, 소제목 번호·시각 제거). 서식은 그 범위로 줄이고 class·style은 모두 뗀다 — 표는 행마다 한 줄
     불릿, 중첩 목록은 '– ' 줄로 펴고, 소제목은 단계 없이 h2 하나로 둔다. 제목은 맨 앞 h1 한 줄로 넣어 제목 칸으로
     옮겨 쓰게 하고, 원제·원본 영상 링크는 맨 끝에 둔다. 반환 {html, text}(text는 서식 없는 편집기용). */
  function mdToXArticle(md, opts = {}) {
    const { root, title, url } = _summaryBodyDom(md);
    root.querySelectorAll('.sec-edit-btn, .sec-edit-box, script, style, hr').forEach(el => el.remove());
    const cw = document.createTreeWalker(root, 128);           // 전사 모델 표시 같은 주석 마커(NodeFilter.SHOW_COMMENT)
    const comments = [];
    while (cw.nextNode()) comments.push(cw.currentNode);
    comments.forEach(c => c.remove());
    _stripTermNoteWords(root);
    _koreanizePeople(root, opts.people, false);                // 한글 표기를 고른 인물은 여기도 한글로
    const mk = (tag, txt) => { const n = document.createElement(tag); if (txt != null) n.textContent = txt; return n; };
    const retag = (el, tag) => { const n = mk(tag); while (el.firstChild) n.appendChild(el.firstChild); el.replaceWith(n); return n; };
    const unwrap = el => el.replaceWith(...el.childNodes);

    root.querySelectorAll('table').forEach(t => {
      const rows = [...t.querySelectorAll('tr')].map(tr => [...tr.children].map(c => c.textContent.trim()));
      const head = t.querySelector('thead tr') || (t.rows[0] && !t.rows[0].querySelector('td') ? t.rows[0] : null);
      const keys = head ? [...head.children].map(c => c.textContent.trim()) : null;
      const ul = mk('ul');
      rows.slice(head ? 1 : 0).forEach(cells => {
        const parts = cells.map((v, i) => (keys && keys[i] && i ? `${keys[i]}: ${v}` : v)).filter(v => v.trim());
        if (parts.length) ul.appendChild(mk('li', parts.join(' · ')));
      });
      t.replaceWith(ul);
    });
    // 중첩 목록 → 부모 항목 바로 뒤의 '– ' 항목(안쪽부터 펴야 여러 단계도 한 줄씩 남는다)
    [...root.querySelectorAll('li ul, li ol')].reverse().forEach(sub => {
      const li = sub.closest('li');
      let at = li;
      [...sub.children].forEach(item => {
        const n = mk('li');
        n.append('– ', ...item.childNodes);
        at.after(n); at = n;
      });
      sub.remove();
    });
    root.querySelectorAll('h1,h3,h4,h5,h6').forEach(h => retag(h, 'h2'));
    root.querySelectorAll('pre').forEach(p => { p.replaceWith(mk('p', p.textContent.trim())); });
    root.querySelectorAll('sup.term-mark').forEach(m => m.replaceWith('*'));
    root.querySelectorAll('a').forEach(a => {
      let u = null;
      try { u = new URL(a.getAttribute('href') || '', location.href); } catch (e) { /* 깨진 주소 */ }
      if (!u || !/^https?:$/.test(u.protocol) || u.origin === location.origin) unwrap(a);   // 내 서버 주소는 밖에서 안 열린다
    });
    root.querySelectorAll('span, div, sup, sub, code, mark, u, small, font').forEach(unwrap);
    root.querySelectorAll('*').forEach(el => {
      [...el.attributes].forEach(a => { if (!(el.tagName === 'A' && a.name === 'href')) el.removeAttribute(a.name); });
    });

    const body = document.createElement('div');
    const head = String(opts.translatedTitle || '').trim() || title;
    if (head) body.appendChild(mk('h1', head));
    body.appendChild(root);
    if (title && head !== title) body.appendChild(mk('p', `원제 : ${title}`));
    if (url) {
      const p = mk('p', '원본 영상: ');
      const a = mk('a', url); a.setAttribute('href', url);
      p.appendChild(a);
      body.appendChild(p);
    }
    // 서식 없는 대체본 — 블록마다 한 줄, 문단 사이는 빈 줄, 목록은 '• '
    const lines = [];
    body.querySelectorAll('h1,h2,p,li,blockquote').forEach(el => {
      if (el.parentElement.closest('li,blockquote')) return;   // 안쪽 블록은 바깥에서 한 번에
      const t = el.textContent.replace(/\s+/g, ' ').trim();
      if (!t) return;
      if (el.tagName === 'LI') {
        const bullet = t.startsWith('– ') ? '  ' + t : '• ' + t;
        const prevLi = el.previousElementSibling && el.previousElementSibling.tagName === 'LI';
        if (prevLi && lines.length) lines[lines.length - 1] += '\n' + bullet; else lines.push(bullet);
      } else {
        lines.push(el.tagName === 'BLOCKQUOTE' ? '> ' + t : t);
      }
    });
    return { html: body.innerHTML.replace(/>\s*\n\s*</g, '>\n<'), text: lines.join('\n\n') };
  }

  /* 서식 있는 본문(html)과 평문(text)을 함께 클립보드에 싣는다. copy 이벤트 방식을 먼저 쓴다 —
     Tailscale http처럼 보안 문맥이 아니어도 되고 동기라 클릭 직후 사용자 동작이 살아 있다. */
  async function copyRich(html, text) {
    let done = false;
    const onCopy = e => {
      e.clipboardData.setData('text/html', html);
      e.clipboardData.setData('text/plain', text);
      e.preventDefault();
      done = true;
    };
    // iOS Safari는 선택 영역이 없으면 copy 명령을 실행하지 않는다 — 보이지 않는 칸을 잠깐 선택한다
    // (실제로 실리는 내용은 copy 이벤트가 정한다).
    const active = document.activeElement;
    const ta = document.createElement('textarea');
    ta.value = text || ' ';
    ta.setAttribute('readonly', '');
    ta.style.cssText = 'position:fixed;top:0;left:0;width:1px;height:1px;opacity:0;font-size:16px;';
    document.body.appendChild(ta);
    try { ta.focus({ preventScroll: true }); } catch (e) { ta.focus(); }
    ta.select();
    try { ta.setSelectionRange(0, ta.value.length); } catch (e) { /* 무시 */ }
    document.addEventListener('copy', onCopy, true);
    try { document.execCommand('copy'); } catch (e) { /* 아래 방식으로 */ }
    document.removeEventListener('copy', onCopy, true);
    ta.remove();
    if (active && active.focus) try { active.focus({ preventScroll: true }); } catch (e) { /* 무시 */ }
    if (done) return true;
    if (navigator.clipboard && window.isSecureContext && global.ClipboardItem) {
      try {
        await navigator.clipboard.write([new ClipboardItem({
          'text/html': new Blob([html], { type: 'text/html' }),
          'text/plain': new Blob([text], { type: 'text/plain' }),
        })]);
        return true;
      } catch (e) { /* 실패 */ }
    }
    return false;
  }

  /* 외국어 제목이면 렌더된 본문의 H1을 '번역 제목 + 원문(작고 연하게)' 2단으로 바꾼다.
     원문은 지우지 않고 아래에 남겨, 검색·대조가 되게 한다. */
  function applyTitleTranslation(rootEl, titleKo) {
    const ko = (titleKo || '').trim();
    if (!rootEl || !ko) return false;
    const h1 = rootEl.querySelector('h1');
    if (!h1) return false;
    const orig = h1.textContent.trim();
    if (!orig || orig === ko) return false;
    h1.textContent = ko;
    // 원제가 이미 한국어면 병기할 '원문'이 없다 — 제작자가 한국어 제목을 고친
    // 경우라 옛 제목이 원문인 양 밑에 붙는다(2026-09-19). 제목만 바꾸고 끝낸다.
    if (/[가-힣]/.test(orig)) return true;
    const sub = document.createElement('div');
    sub.className = 'sum-title-orig';
    sub.textContent = orig;
    h1.insertAdjacentElement('afterend', sub);
    return true;
  }

  /* 요약 창 상단 고정 영역에 제목 밑 메타 칩 줄(.ys-meta: 채널·날짜·길이·모델)까지 넣는다.
     PC 팝업(2026-11-21)·폰 요약 창(2026-11-27) 공통. 공용 렌더러는 제목(+원제)만 감싸므로 화면이 옮긴다 —
     모음·내보내기 파일은 그대로. */
  function pinMetaToHead(rootEl) {
    const head = rootEl && rootEl.querySelector(':scope > .sum-head-sticky');
    const meta = rootEl && rootEl.querySelector(':scope > .ys-meta');
    if (head && meta) head.appendChild(meta);
  }

  /** 요약 원문은 보존하고 팝업에서만 중복 안내 요소를 제거한다. */
  function stripSummaryPopupChrome(rootEl) {
    if (!rootEl) return;
    rootEl.querySelectorAll('.sum-toc').forEach(el => el.remove());
    // YouTube 링크는 팝업 최상단 액션으로 제공하므로 본문 메타에서 중복 제거한다.
    rootEl.querySelectorAll('.ys-chip-link').forEach(el => el.remove());
    rootEl.querySelectorAll('.ys-meta-row').forEach(row => {
      if (!row.children.length) row.remove();
    });
    rootEl.querySelectorAll('.ys-meta').forEach(meta => {
      if (!meta.children.length) meta.remove();
    });
    [...rootEl.querySelectorAll('h2')].forEach(h => {
      const label = h.textContent.replace(/\s+/g, '').replace(/^\d+[.)]?/, '');
      if (label === '핵심내용') h.remove();
    });
  }

  /* ── 요약을 HTML 파일 하나로 내보내기(2026-11-17 사용자 지시 '상세팝업을 아는 사람에게 html 파일로') ──
     받는 사람은 이 서버(Tailscale 안)에 들어올 수 없으므로 파일 하나에 모두 담는다: 화면과 같은 렌더러로 본문을
     만들고(제목 번역·목차 생략 포함), 캡처 이미지는 data URI로 넣고, PC 화면 스타일(index.css)을 그대로 싣는다.
     화면 전용 버튼·편집기·내 메모·인명 소개는 넣지 않는다. 서버 주소로 가는 링크는 받는 쪽에서 열리지 않으므로 뗀다.
     전달: 휴대폰 공유 시트가 파일을 받을 수 있으면(https 등 보안 환경) 공유, 아니면 파일로 저장. */
  function _blobToDataUrl(blob) {
    return new Promise((resolve, reject) => {
      const r = new FileReader();
      r.onload = () => resolve(r.result);
      r.onerror = () => reject(r.error);
      r.readAsDataURL(blob);
    });
  }

  async function _exportCss() {
    const parts = await Promise.all(['/reader-fonts/ui/hermes-theme.css', '/static/css/index.css'].map(async u => {
      try { const r = await fetch(u, { cache: 'no-cache' }); return r.ok ? await r.text() : ''; } catch (e) { return ''; }
    }));
    // 캡처 줄·한눈 요약·메타 칩 스타일은 common.js가 화면에 주입한다(ys-kf-style) — 그것도 싣는다.
    if (!document.getElementById('ys-kf-style')) _setupKeyframeUI();
    const injected = (document.getElementById('ys-kf-style') || {}).textContent || '';
    // 서버 글꼴·외부 import는 받는 쪽에서 못 불러오므로 뺀다(시스템 글꼴로 보인다).
    return (parts.join('\n') + '\n' + injected).replace(/@font-face\s*{[^}]*}/g, '').replace(/@import[^;]+;/g, '');
  }

  const _EXPORT_CSS = `
html, body { margin: 0; padding: 0; height: auto !important; overflow: auto !important; background: var(--surface, #fff); }
.ys-export { max-width: 860px; margin: 0 auto; padding: 28px 22px 56px; box-sizing: border-box; }
.ys-export .sum-panel { animation: none !important; position: static !important; display: block !important; max-width: none; max-height: none !important;
  height: auto !important; width: auto; border: 0 !important; box-shadow: none !important; background: transparent; }
.ys-export #sum-panel-body { overflow: visible !important; max-height: none !important; padding: 0 !important; }
.ys-export .sum-head-sticky, .ys-export [class*="sticky"] { position: static !important; }
.ys-export .sum-md { font-family: -apple-system, BlinkMacSystemFont, "Apple SD Gothic Neo", "Pretendard", "Noto Sans KR", "Malgun Gothic", sans-serif; }
.ys-export img { max-width: 100%; height: auto; }
.ys-export .kf-strip img { cursor: default; }
.ys-export-foot { margin-top: 2.2rem; padding-top: 1rem; border-top: 1px solid var(--border, #e5e5e5);
  font: 13px/1.6 -apple-system, BlinkMacSystemFont, "Apple SD Gothic Neo", sans-serif; color: var(--text-muted, #777); }
.ys-export-foot a { color: inherit; }
@media (max-width: 640px) { .ys-export { padding: 18px 14px 44px; } }
`;

  function _exportFileName(title) {
    const base = String(title || '요약').replace(/[\\/:*?"<>|\u0000-\u001f]+/g, ' ').replace(/\s+/g, ' ').trim().slice(0, 80);
    return (base || '요약') + '.html';
  }

  /* opts: {md, titleKo, webpageUrl} → {html, filename, title} */
  async function buildSummaryHtmlFile(opts) {
    const body = document.createElement('div');
    body.id = 'sum-panel-body';
    body.className = 'sum-panel-body sum-md';
    body.innerHTML = renderMarkdown(opts.md || '');
    applyTitleTranslation(body, opts.titleKo || '');
    stripSummaryPopupChrome(body);
    setupStickySummarySections(body);                    // 팝업과 같은 섹션 구조(고정은 파일에선 끈다)
    body.querySelectorAll('details.ys-tldr').forEach(d => d.setAttribute('open', ''));   // 받는 사람에겐 한눈 요약을 펼쳐서
    body.querySelectorAll('button, script, .sec-edit-btn, .sec-edit-box, .sum-note, .sum-notes')
        .forEach(el => el.remove());
    _stripTermNoteWords(body);
    body.querySelectorAll('*').forEach(el => {
      [...el.attributes].forEach(a => { if (/^on/i.test(a.name)) el.removeAttribute(a.name); });
    });
    await Promise.all([...body.querySelectorAll('img')].map(async img => {
      const src = img.getAttribute('src') || '';
      img.removeAttribute('loading'); img.removeAttribute('srcset');
      if (!src || src.startsWith('data:')) return;
      try {
        const r = await fetch(new URL(src, location.href));
        if (!r.ok) throw new Error(String(r.status));
        img.setAttribute('src', await _blobToDataUrl(await r.blob()));
      } catch (e) {
        img.remove();                                   // 못 받은 이미지는 깨진 그림 대신 뺀다
      }
    }));
    body.querySelectorAll('a[href]').forEach(a => {
      let u;
      try { u = new URL(a.getAttribute('href'), location.href); } catch (e) { a.removeAttribute('href'); return; }
      if (u.origin === location.origin) { a.removeAttribute('href'); return; }   // 내 서버 주소 — 받는 쪽에선 안 열린다
      a.setAttribute('target', '_blank'); a.setAttribute('rel', 'noopener');
    });
    const h1 = body.querySelector('h1');
    const title = (opts.titleKo || (h1 && h1.textContent) || '요약').trim();
    const url = String(opts.webpageUrl || '').trim();
    const made = new Date().toLocaleString('ko-KR', { dateStyle: 'medium', timeStyle: 'short' });
    const foot = '<footer class="ys-export-foot">'
      + (url ? `원본 영상: <a href="${attrEscape(url)}" target="_blank" rel="noopener">${escapeHtml(url)}</a><br>` : '')
      + `요약 파일 만든 때: ${escapeHtml(made)}</footer>`;
    const css = await _exportCss();
    const html = '<!doctype html>\n<html lang="ko" data-theme="light">\n<head>\n<meta charset="utf-8">\n'
      + '<meta name="viewport" content="width=device-width, initial-scale=1">\n'
      + `<title>${escapeHtml(title)}</title>\n<style>\n${css}\n${_EXPORT_CSS}</style>\n</head>\n<body>\n`
      + `<main class="ys-export"><div class="sum-panel">${body.outerHTML}</div>${foot}</main>\n</body>\n</html>\n`;
    return { html, title, filename: _exportFileName(title) };
  }

  /* 파일을 만들어 공유 시트(가능할 때) 또는 내려받기로 넘긴다. 반환: 'shared' | 'downloaded' | 'cancelled' */
  async function exportSummaryFile(opts) {
    const { html, title, filename } = await buildSummaryHtmlFile(opts);
    const file = new File([html], filename, { type: 'text/html' });
    try {
      if (navigator.canShare && navigator.canShare({ files: [file] })) {
        await navigator.share({ files: [file], title });
        return 'shared';
      }
    } catch (e) {
      if (e && e.name === 'AbortError') return 'cancelled';
    }
    const a = document.createElement('a');
    a.href = URL.createObjectURL(file);
    a.download = filename;
    document.body.appendChild(a);
    a.click();
    setTimeout(() => { URL.revokeObjectURL(a.href); a.remove(); }, 4000);
    return 'downloaded';
  }

  /* ── 채널 모니터 모델 선택기(데스크톱·모바일 공용) ─────────────────────
     화면은 공통 렌더러(ModelSelector, static/js/model-selector.js — wm과 같은 파일)가
     그리고, 여기서는 상태·저장만 맡는다.
     요약: 슬롯 1~5개(슬롯마다 구체 모델+추론 수준, 같은 계열 여러 번 가능), 라운드로빈.
     캡처는 따로 고르지 않는다 — 그 영상을 요약한 모델이 맡는다(서버 app._capture_order).
     인명 확인: 판별·검색(웹) 두 칸(2026-10-08 사용자 지시). Claude·GPT만, 빈 값 = 모듈 기본값.
     전사: 우선순위 슬롯 1~5칸(2026-12-11 사용자 지시, 12-13 3→5칸) — 카탈로그 전사 목록(whisper·Gemini 무료·유료·Cohere). 1번이 먼저, 실패하면 다음 칸.
     60분 이상 영상은 Gemini 무료 칸을 건너뛴다(서버 yt_asr.plan). */
  const _mm = {
    slots: [], nextIndex: 0, limits: { min: 1, max: 5 },
    options: [], notes: [], path: [], status: '',
    efforts: [],
    // 인명 확인 — 빈 문자열 = 기본값(name_resolver.default_choice, 예: Haiku 5.5)
    name: { detect: { model: '', effort: '' }, lookup: { model: '', effort: '' } },
    nameOptions: [], nameDefault: { model: '', effort: 'default', label: 'Haiku 5.5' },
    tr: { slots: [], options: [], limits: { min: 1, max: 5 }, freeMaxMin: 60 },
    root: null, onSaved: null,
  };

  function mmLoad(d) {
    if (!d) return;
    if (Array.isArray(d.summary_slots)) _mm.slots = d.summary_slots.map(x => ({ ...x }));
    if (typeof d.summary_next_index === 'number') _mm.nextIndex = d.summary_next_index;
    if (d.slot_limits) _mm.limits = d.slot_limits;
    if (d.model_options) _mm.options = d.model_options;
    if (d.reasoning_options) _mm.efforts = d.reasoning_options;
    if (d.model_notes) _mm.notes = d.model_notes;
    if (d.model_path) _mm.path = d.model_path;
    if (Array.isArray(d.name_model_options)) _mm.nameOptions = d.name_model_options;
    if (d.name_model_default) _mm.nameDefault = d.name_model_default;
    if (Array.isArray(d.transcribe_slots)) _mm.tr.slots = d.transcribe_slots.slice();
    if (Array.isArray(d.transcribe_options)) _mm.tr.options = d.transcribe_options;
    if (d.transcribe_limits) _mm.tr.limits = d.transcribe_limits;
    if (d.transcribe_free_max_min) _mm.tr.freeMaxMin = d.transcribe_free_max_min;
    ['detect', 'lookup'].forEach(k => {   // 빈 값도 의미가 있다(기본값) — undefined만 건너뛴다
      if (d['name_' + k + '_model'] !== undefined) _mm.name[k].model = d['name_' + k + '_model'] || '';
      if (d['name_' + k + '_effort'] !== undefined) _mm.name[k].effort = d['name_' + k + '_effort'] || '';
    });
  }
  /** 페이지 캐시에 되써 둘 필드만 추린다(모달을 다시 열 때 최신 상태로 그리게). */
  function mmFields(d) {
    const out = {};
    ['summary_slots', 'summary_next_index', 'slot_limits',
     'model_options', 'reasoning_options', 'model_notes', 'model_path',
     'name_model_options', 'name_model_default', 'name_detect_model', 'name_detect_effort',
     'name_lookup_model', 'name_lookup_effort',
     'transcribe_slots', 'transcribe_options', 'transcribe_limits', 'transcribe_free_max_min']
      .forEach(k => { if (d && d[k] !== undefined) out[k] = d[k]; });
    return out;
  }

  /** 인명 확인 블록 — 판별·검색(웹) 두 행. 맨 위는 '기본값' 선택지. */
  function mmNameBlock() {
    const esc = s => String(s == null ? '' : s).replace(/[&<>"']/g, c =>
      ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
    const opt = (v, label, cur, dis) => `<option value="${esc(v)}"${v === cur ? ' selected' : ''}${dis ? ' disabled' : ''}>${esc(label)}</option>`;
    const choices = _mm.nameOptions;
    const row = (kind, label) => {
      const cur = _mm.name[kind];
      let models = global.ModelSelector.selectHead(choices)
        + opt('', `기본값 (${_mm.nameDefault.label || 'Haiku 5.5'})`, cur.model)
        + global.ModelSelector.modelOptions(choices, cur.model, { disabled: o => o.enabled === false });
      if (cur.model && !choices.some(o => o.value === cur.model)) models += opt(cur.model, cur.model + ' (기존 설정·선택 불가)', cur.model, true);
      let levels;
      if (!cur.model) {
        levels = opt('', '기본값', '');
      } else {
        const hit = choices.find(o => o.value === cur.model);
        let list = hit && hit.reasoning ? _mm.efforts.filter(e => hit.reasoning.includes(e.value)) : _mm.efforts;
        const eff = cur.effort || 'default';
        if (!list.some(e => e.value === eff)) list = list.concat([{ value: eff, label: eff + ' (기존 설정)' }]);
        levels = list.map(e => opt(e.value, e.label, eff)).join('');
      }
      // 공통 디자인의 '서비스 고유 행'(라벨 · 모델 · 추론) — 라벨이 짧아 첫 칸만 좁힌다(공용 CSS는 그대로)
      return `<div class="msel-row is-lead" style="grid-template-columns:56px minmax(0,1fr) 104px">`
        + `<span class="msel-tag">${label}</span>`
        + `<select id="mmName_${kind}_model" aria-label="인명 ${label} 모델">${models}</select>`
        + `<select id="mmName_${kind}_effort" aria-label="인명 ${label} 추론 수준"${cur.model ? '' : ' disabled'}>${levels}</select></div>`;
    };
    return `<section class="msel-block">`
      + `<div class="msel-head"><strong>인명 확인</strong><span class="msel-tag">Claude·GPT</span></div>`
      + row('detect', '판별') + row('lookup', '검색(웹)')
      + `<p class="msel-hint">요약 속 인명을 찾는 모델(판별)과 처음 보는 인물의 원문 철자·소개를 웹에서 확인하는 모델(검색). 웹 검색 도구가 있는 Claude·GPT만 고를 수 있다.</p>`
      + `</section>`;
  }

  /** 전사 블록 — 우선순위 슬롯(모델만, 추론 없음). 공통 디자인(.msel-block/.msel-row)으로 그리는 yt 고유 블록. */
  function mmTranscribeBlock() {
    const esc = s => String(s == null ? '' : s).replace(/[&<>"']/g, c =>
      ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
    const t = _mm.tr, MS = global.ModelSelector;
    const rows = t.slots.map((value, i) => {
      let models = MS.modelOptions(t.options, value, { disabled: o => o.enabled === false || (o.value !== value && t.slots.includes(o.value)) });
      if (!t.options.some(o => o.value === value)) models = `<option value="${esc(value)}" selected disabled>${esc(value)} (기존 설정·선택 불가)</option>` + models;
      return `<div class="msel-row has-remove${i === 0 ? ' is-next' : ''}" style="grid-template-columns:20px minmax(0,1fr) 22px">`
        + `<span class="msel-step">${i + 1}</span>`
        + `<select data-mmtr="model" data-index="${i}" aria-label="전사 ${i + 1}번 슬롯 모델">${MS.selectHead(t.options)}${models}</select>`
        + `<button type="button" class="msel-remove" data-mmtr="remove" data-index="${i}"${t.slots.length > t.limits.min ? '' : ' disabled'}`
        + ` aria-label="전사 ${i + 1}번 슬롯 빼기" title="슬롯 빼기">×</button></div>`;
    }).join('');
    const free = t.options.some(o => o.target === 'free');
    const add = t.slots.length < t.limits.max && t.options.some(o => o.enabled !== false && !t.slots.includes(o.value))
      ? `<button type="button" class="msel-add" data-mmtr="add">+ 슬롯 추가 <span>${t.slots.length}/${t.limits.max}</span></button>` : '';
    return `<section class="msel-block">`
      + `<div class="msel-head"><strong>전사</strong><span class="msel-tag">우선순위</span></div>`
      + rows + add
      + `<p class="msel-hint">1번 슬롯이 먼저 전사하고, 실패하면 다음 슬롯이 받는다.`
      + (free ? ` ${t.freeMaxMin}분 이상 영상은 Gemini 무료를 건너뛰고 다음 슬롯으로 넘어간다.` : '') + `</p>`
      + `</section>`;
  }

  /** 맨 위 '다음 영상 처리 경로' — 지금 설정에서 실제로 부를 모델을 순서대로(서버 model_path). */
  function mmPathBlock() {
    return `<section class="msel-block mm-path"><div class="msel-head"><strong>다음 영상 처리 경로</strong></div><dl>`
      + _mm.path.map(p => `<div><dt>${escapeHtml(p.label)}</dt><dd>${p.steps.map(escapeHtml).join(' <i>→</i> ')}</dd></div>`).join('')
      + `</dl></section>`;
  }
  /** 예외 규칙 — 접어 두고 필요할 때 편다. */
  function mmNotesBlock() {
    return _mm.notes.length ? `<details class="mm-notes"><summary>예외 규칙 ${_mm.notes.length}개</summary><ul>`
      + _mm.notes.map(n => `<li><b>${escapeHtml(n.rule)}</b> ${escapeHtml(n.detail)}</li>`).join('') + `</ul></details>` : '';
  }

  function mmRender() {
    const MS = global.ModelSelector;
    if (!_mm.root || !MS) return;
    MS.render(_mm.root, {
      slots: _mm.slots, nextIndex: _mm.nextIndex, limits: _mm.limits,
      versions: _mm.options, efforts: _mm.efforts,
      hint: '영상마다 시작 슬롯을 한 칸씩 넘기고, 실패하면 다음 슬롯이 받는다. 같은 모델을 여러 슬롯에 두면 그만큼 자주 먼저 쓰인다(실패 폴백에서는 같은 모델을 다시 부르지 않는다).',
      status: _mm.status, extra: mmTranscribeBlock() + mmNameBlock() + mmNotesBlock(),
    }, {
      onSlotModel(i, value) {
        mmSave(() => { const option = _mm.options.find(o => o.value === value);
          const previous = _mm.slots[i];
          const effort = option && option.reasoning && !option.reasoning.includes(previous.effort) ? 'default' : previous.effort;
          _mm.slots[i] = { ...previous, model: value, effort };
          if (effort !== previous.effort) _mm.status = '모델에 맞게 추론 수준을 기본값으로 변경했습니다'; });
      },
      onSlotEffort(i, value) {
        mmSave(() => { _mm.slots[i] = { ..._mm.slots[i], effort: value }; });
      },
      onAddSlot() {
        if (_mm.slots.length >= _mm.limits.max) return;
        // 아직 안 쓴 모델을 먼저 제안한다(다 쓰였으면 첫 모델).
        const used = new Set(_mm.slots.map(x => x.model));
        const fresh = _mm.options.find(o => o.enabled !== false && !used.has(o.value)) || _mm.options.find(o => o.enabled !== false);
        if (!fresh) return;
        mmSave(() => { _mm.slots.push({ model: fresh.value, effort: 'default' }); });
      },
      onRemoveSlot(i) {
        if (_mm.slots.length <= _mm.limits.min) return;
        mmSave(() => { _mm.slots.splice(i, 1); });
      },
    });
    if (_mm.path.length) _mm.root.querySelector('.msel').insertAdjacentHTML('afterbegin', mmPathBlock());
    _mm.root.querySelectorAll('select[data-msel="slot-model"]').forEach(select => {
      const current = _mm.slots[Number(select.dataset.index)].model;
      const choices = _mm.options;
      if (![...select.options].some(o => o.value === current)) {
        const preserved = new Option(current + ' (기존 설정·선택 불가)', current, true, true);
        preserved.disabled = true;
        select.insertBefore(preserved, select.querySelector('optgroup, option'));   // 첫 자식은 표지용 button(selectHead)
      }
      [...select.options].forEach(o => {
        const choice = choices.find(c => c.value === o.value);
        if (!choice || choice.enabled === false) o.disabled = true;
      });
    });
    _mm.root.querySelectorAll('select[data-mmtr="model"]').forEach(select => {
      select.onchange = () => mmSave(() => { _mm.tr.slots[Number(select.dataset.index)] = select.value; });
    });
    _mm.root.querySelectorAll('button[data-mmtr]').forEach(btn => {
      btn.onclick = () => {
        if (btn.disabled) return;
        if (btn.dataset.mmtr === 'remove') {
          if (_mm.tr.slots.length <= _mm.tr.limits.min) return;
          mmSave(() => { _mm.tr.slots.splice(Number(btn.dataset.index), 1); });
        } else {
          const fresh = _mm.tr.options.find(o => o.enabled !== false && !_mm.tr.slots.includes(o.value));
          if (fresh) mmSave(() => { _mm.tr.slots.push(fresh.value); });
        }
      };
    });
    ['detect', 'lookup'].forEach(kind => {
      const nModel = _mm.root.querySelector(`#mmName_${kind}_model`);
      const nEffort = _mm.root.querySelector(`#mmName_${kind}_effort`);
      if (nModel) nModel.onchange = () => mmSave(() => {
        const cur = _mm.name[kind];
        const hit = _mm.nameOptions.find(o => o.value === nModel.value);
        if (!nModel.value) { _mm.name[kind] = { model: '', effort: '' }; return; }
        let effort = cur.effort || 'default';
        if (hit && hit.reasoning && !hit.reasoning.includes(effort)) {
          effort = 'default';
          _mm.status = '모델에 맞게 추론 수준을 기본값으로 변경했습니다';
        }
        _mm.name[kind] = { model: nModel.value, effort };
      });
      if (nEffort) nEffort.onchange = () => mmSave(() => { _mm.name[kind] = { ..._mm.name[kind], effort: nEffort.value }; });
    });
  }

  /** 변경을 적용하고 바로 저장한다. 실패하면 적용 전 상태로 되돌린다. */
  async function mmSave(mutate) {
    const snapshot = JSON.stringify([_mm.slots, _mm.name, _mm.tr.slots]);
    _mm.status = '';
    mutate();
    const adjustment = _mm.status;
    _mm.status = '저장 중…';
    mmRender();
    _mm.root.querySelectorAll('select, button').forEach(el => { el.disabled = true; });
    const body = { summary_slots: _mm.slots, transcribe_slots: _mm.tr.slots };
    ['detect', 'lookup'].forEach(k => {
      body['name_' + k + '_model'] = _mm.name[k].model;
      body['name_' + k + '_effort'] = _mm.name[k].effort;
    });
    try {
      const r = await fetch('/channels/model-orders', {
        method: 'PATCH', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body),
      });
      const d = await r.json();
      if (d.error) throw new Error(d.error);
      mmLoad(d);
      _mm.status = adjustment || '저장됨';
      if (_mm.onSaved) _mm.onSaved(d);
    } catch (e) {
      [_mm.slots, _mm.name, _mm.tr.slots] = JSON.parse(snapshot);
      _mm.status = '저장 실패';
      alert('모델 설정 저장 실패: ' + e.message);
    } finally {
      mmRender();
      setTimeout(() => {
        if (_mm.status === '저장됨') { _mm.status = ''; global.ModelSelector && global.ModelSelector.setStatus(_mm.root, ''); }
      }, 1400);
    }
  }

  function mmMount(root, opts) {
    _mm.root = root;
    _mm.onSaved = (opts && opts.onSaved) || null;
    mmRender();
  }

  /* 최근 N일 필터(2026-11-07 사용자 지시 — 영상 게시일 기준, 게시일이 없으면 전사 처리일).
     오늘 포함 N일: N=7이면 오늘과 앞 6일. 날짜는 YYYYMMDD 문자열이라 문자열 비교로 충분하다. */
  function withinRecentDays(item, days) {
    const d = String((item && (item.upload_date || item.date)) || '');
    if (!/^\d{8}$/.test(d)) return false;
    const t = new Date(); t.setHours(0, 0, 0, 0); t.setDate(t.getDate() - (days - 1));
    const from = `${t.getFullYear()}${String(t.getMonth() + 1).padStart(2, '0')}${String(t.getDate()).padStart(2, '0')}`;
    return d >= from;
  }

  /* ── PC·모바일 공용 목록 도우미(2026-11-16 리팩토링 3단계 — index.js·mobile.js에 같은 글로 두 벌 있던 것) ── */
  // 안읽은 영상 길이 합계 표시: '10시간 34분'·'45분'(분 단위 반올림, 0이면 빈 문자열)
  function fmtUnreadDur(secs) {
    const m = Math.round((Number(secs) || 0) / 60);
    if (!m) return '';
    const h = Math.floor(m / 60);
    return h ? `${h}시간${m % 60 ? ' ' + (m % 60) + '분' : ''}` : `${m}분`;
  }
  // 큐 시작 시각 표시: 'H:MM:SS' 또는 'M:SS'
  function hms(sec) {
    const s = Math.max(0, Math.floor(sec)), h = Math.floor(s / 3600),
          m = Math.floor((s % 3600) / 60), x = s % 60;
    const p = n => String(n).padStart(2, '0');
    return h ? `${h}:${p(m)}:${p(x)}` : `${m}:${p(x)}`;
  }
  // 썸네일 사본이 없으면 '썸네일 없음' 자리표시로 바꾼다(img onerror)
  function thumbFallback(img) {
    img.onerror = null;
    const ph = document.createElement('div');
    ph.className = 'hist-thumb-placeholder';
    ph.textContent = '썸네일 없음';
    img.replaceWith(ph);
  }
  // 각주 제외 칩의 tooltip — 뜻 단위 제외면 그 뜻, 직접 입력이면 모든 뜻
  function termSenseTitle(t) {
    const senses = global.YS.termSenses(t);
    return senses.length ? '이 뜻일 때만 뺌: ' + senses.join(' / ') : '모든 뜻에서 뺌(직접 입력)';
  }
  /* 채널 선택 팝업의 통계·정렬(2026-10-15·10-29 사용자 지시): 안읽은 개수 / 안읽은 영상 길이 합계 / 평균 길이.
     고른 기준은 localStorage ytUploaderSort(PC·모바일 공유). 동점이면 다른 쪽 값 → 채널 이름순. */
  const UP_SORT_KEYS = {
    unread: s => [s.unread, s.unreadSecs],
    secs:   s => [s.unreadSecs, s.unread],
    avg:    s => [s.unread ? s.unreadSecs / s.unread : 0, s.unread],
  };
  const uploaderSort = {
    keys: UP_SORT_KEYS,
    mode() {
      let m = 'unread';
      try { m = localStorage.getItem('ytUploaderSort') || m; } catch (e) {}
      return UP_SORT_KEYS[m] ? m : 'unread';
    },
    set(mode) {                      // 알 수 없는 기준이면 false(호출측은 다시 그리지 않는다)
      if (!UP_SORT_KEYS[mode]) return false;
      try { localStorage.setItem('ytUploaderSort', mode); } catch (e) {}
      return true;
    },
    stats(items) {                   // 채널명 → {total, unread, unreadSecs}
      const stats = new Map();
      for (const it of items) {
        const u = it.uploader;
        if (!u || u === '—') continue;
        const s = stats.get(u) || { total: 0, unread: 0, unreadSecs: 0 };
        s.total += 1;
        if (!it.is_read) { s.unread += 1; s.unreadSecs += Number(it.duration) || 0; }
        stats.set(u, s);
      }
      return stats;
    },
    order(stats, mode) {             // 채널명 정렬
      const key = UP_SORT_KEYS[mode] || UP_SORT_KEYS.unread;
      return [...stats.keys()].sort((a, b) => {
        const x = key(stats.get(a)), y = key(stats.get(b));
        return (y[0] - x[0]) || (y[1] - x[1]) || a.localeCompare(b, 'ko');
      });
    },
    durText(s, mode) {               // 행 오른쪽 길이 — 평균 기준이면 '평균 N분', 아니면 합계(없으면 '')
      if (!s.unread) return '';
      if (mode === 'avg') {
        const d = fmtUnreadDur(s.unreadSecs / s.unread);
        return d ? `평균 ${d}` : '';
      }
      return fmtUnreadDur(s.unreadSecs);
    },
  };
  /* 처리 큐 항목 조작 API — 화면 갱신은 호출측(PC refreshQueueModal·모바일 loadQueueM)이 한다. */
  const queueApi = {
    async requeue(id) {
      const d = await (await fetch(`/queue/items/${id}/requeue`, { method: 'POST' })).json();
      if (!d.ok) alert(d.error || '복귀 실패');
      return d;
    },
    async setFlags(id, flags) {      // {capture: bool} 또는 {distill: bool}
      await fetch(`/queue/items/${id}`, {
        method: 'PATCH', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(flags),
      });
    },
    async move(id, direction) {
      await fetch(`/queue/items/${id}/move`, {
        method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ direction }),
      });
    },
    async cancel(id) {               // 확인창에서 취소하면 false
      if (!confirm('이 영상을 큐에서 취소할까요?')) return false;
      await fetch(`/queue/items/${id}`, { method: 'DELETE' });
      return true;
    },
  };

  /* 꺼진 채널 영상(2026-12-13 사용자 지시) — 큐 팝업의 둘째 탭, PC·폰 공용.
     자동처리를 끈 채널의 최근 3일(서버 db.OFF_FEED_DAYS) 영상 메타(channel_monitor가 10분마다 모은다)를 보여 주고 바로 큐에 넣는다.
     큐에 넣기는 손으로 넣는 것과 같은 POST /queue/items라 캡처·증류는 그 채널을 지난번에 넣은 설정을 따른다.
     render(host, {onChange})가 칩(채널 거르기)·추가 버튼을 스스로 처리하고, 추가가 되면 onChange()를 부른다. */
  const OF_WAITING = ['pending', 'processing', 'kf_retry', 'deferred'];
  const OF_STATE = { history: '전사됨', pending: '큐 대기', processing: '처리 중', kf_retry: '캡처 재시도', deferred: '보류' };
  /* 영상 후보 한 줄(썸네일·제목·보조 줄·버튼) — 꺼진 채널 영상과 추가 큐가 함께 쓴다 */
  function videoRow(v, { url, dur = '', sub, note = '', ctl, done = false }) {
    return `<div class="of-row${done ? ' of-done' : ''}">
        <a class="of-thumb" href="${attrEscape(url)}" target="_blank" rel="noopener" title="YouTube에서 보기">
          <img src="https://i.ytimg.com/vi/${encodeURIComponent(v.yt_id)}/mqdefault.jpg" alt="" loading="lazy">${dur ? `<span class="of-dur">${dur}</span>` : ''}</a>
        <div class="of-main"><a class="of-title" href="${attrEscape(url)}" target="_blank" rel="noopener">${escapeHtml(v.title || v.yt_id)}</a>
          <div class="of-sub">${escapeHtml(sub)}</div>${note ? `<div class="of-memo">${escapeHtml(note)}</div>` : ''}</div>
        <div class="of-ctl">${ctl}</div></div>`;
  }
  /* 후보를 처리 큐에 넣는다. 캡처·증류는 서버가 그 채널을 지난번에 넣은 설정으로 채운다. 이미 전사됐거나 대기 중이면 그 응답을 그대로 준다. */
  async function enqueueCandidate(url, title) {
    const r = await fetch('/queue/items', {
      method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ url, title }),
    });
    const d = await r.json();
    if (!d.ok && !d.duplicate) throw new Error(d.error || '등록 실패');
    return d;
  }
  const offFeed = {
    data: null, channel: '',
    async load() {
      const d = await (await fetch('/queue/off-feed')).json();
      this.data = d;
      return d;
    },
    addable(v) { return v.state !== 'history' && !OF_WAITING.includes(v.state); },
    count() { return this.data ? this.data.items.filter(v => this.addable(v)).length : 0; },
    _ago(iso) {
      const t = Date.parse(iso || '');
      if (!t) return '';
      const m = Math.max(0, (Date.now() - t) / 60000);
      if (m < 60) return `${Math.max(1, Math.round(m))}분 전`;
      if (m < 1440) return `${Math.round(m / 60)}시간 전`;
      return `${Math.round(m / 1440)}일 전`;
    },
    _views(n) {
      if (n == null) return '';
      return n >= 10000 ? `조회 ${(n / 10000).toFixed(n >= 100000 ? 0 : 1)}만` : `조회 ${n.toLocaleString()}`;
    },
    _row(v) {
      const url = `https://www.youtube.com/watch?v=${encodeURIComponent(v.yt_id)}`;
      const dur = fmtClock(v.duration);
      const sub = [v.channel_name, this._ago(v.published), this._views(v.views)].filter(Boolean).join(' · ');
      const ctl = this.addable(v)
        ? `<button type="button" class="of-add" data-of-add="${attrEscape(v.yt_id)}">큐에 넣기</button>`
        : `<span class="of-state of-${attrEscape(v.state)}">${OF_STATE[v.state] || v.state}</span>`;
      return videoRow(v, { url, dur, sub, ctl, done: !this.addable(v) });
    },
    render(host, opts = {}) {
      const d = this.data;
      if (!host) return;
      if (!d || !d.ok) { host.innerHTML = '<div class="of-empty">불러오지 못했습니다.</div>'; return; }
      const names = [...new Set(d.items.map(v => v.channel_name).filter(Boolean))];
      if (this.channel && !names.includes(this.channel)) this.channel = '';
      const rows = d.items.filter(v => !this.channel || v.channel_name === this.channel);
      const chip = (name, label, n) => `<button type="button" class="of-chip${this.channel === name ? ' sel' : ''}" data-of-ch="${attrEscape(name)}">${escapeHtml(label)}<span>${n}</span></button>`;
      const chips = names.length > 1 ? `<div class="of-chips">${chip('', '전체', d.items.length)}${names.map(n =>
        chip(n, n, d.items.filter(v => v.channel_name === n).length)).join('')}</div>` : '';
      const offNames = d.channels || [];
      host.innerHTML = `<p class="of-note">자동처리를 끈 채널 ${offNames.length}곳의 최근 ${d.days}일 영상입니다. 메타만 모아 두고(10분마다, 쇼츠·공개 전 라이브 제외) ${d.days}일이 지나면 지웁니다.</p>`
        + chips
        + (rows.length ? `<div class="of-list">${rows.map(v => this._row(v)).join('')}</div>`
                       : `<div class="of-empty">${offNames.length ? '최근 영상이 없습니다.' : '자동처리를 끈 채널이 없습니다.'}</div>`);
      host.onclick = async (e) => {
        const ch = e.target.closest('[data-of-ch]');
        if (ch) { this.channel = ch.dataset.ofCh; this.render(host, opts); return; }
        const btn = e.target.closest('[data-of-add]');
        if (btn) await this.add(btn, host, opts);
      };
    },
    async add(btn, host, opts) {
      const v = this.data.items.find(x => x.yt_id === btn.dataset.ofAdd);
      if (!v) return;
      btn.disabled = true;
      btn.textContent = '넣는 중…';
      try {
        const d = await enqueueCandidate(`https://www.youtube.com/watch?v=${v.yt_id}`, v.title);
        v.state = d.duplicate === 'history' ? 'history' : 'pending';
        this.render(host, opts);
        if (opts.onChange) opts.onChange(d);
      } catch (e) {
        btn.disabled = false;
        btn.textContent = '큐에 넣기';
        alert('큐에 넣지 못했습니다: ' + e.message);
      }
    },
  };

  /* 추가 큐(2027-01-02 사용자 지시) — 큐 팝업의 셋째 탭, PC·폰 공용. 외부에서 POST /queue/inbox로 올린 영상을 보여 주고,
     '큐에 넣기'를 누르면 처리 큐로 옮긴다(목록에서 빠진다). ×로 지운 영상은 다시 올라와도 나타나지 않는다. */
  const inbox = {
    data: null,
    async load() {
      this.data = await (await fetch('/queue/inbox')).json();
      return this.data;
    },
    count() { return this.data?.items?.length || 0; },
    _row(v) {
      const t = Number((/[?&]t=(\d+)/.exec(v.url) || [])[1] || 0);
      const added = offFeed._ago(v.added_at);
      const sub = [v.channel, v.source, added && `${added} 추가`, t ? `${fmtClock(t)}부터` : ''].filter(Boolean).join(' · ');
      const id = attrEscape(v.yt_id);
      return videoRow(v, { url: v.url, sub, note: v.note,
        ctl: `<button type="button" class="of-add" data-in-add="${id}">큐에 넣기</button>`
          + `<button type="button" class="of-del" data-in-del="${id}" title="추가 큐에서 지우기" aria-label="추가 큐에서 지우기">×</button>` });
    },
    render(host, opts = {}) {
      if (!host) return;
      if (!this.data?.ok) { host.innerHTML = '<div class="of-empty">불러오지 못했습니다.</div>'; return; }
      const rows = this.data.items;
      host.innerHTML = '<p class="of-note">외부에서 API(<code>POST /queue/inbox</code>)로 올린 영상입니다. [큐에 넣기]를 눌러야 처리합니다.</p>'
        + (rows.length ? `<div class="of-list">${rows.map(v => this._row(v)).join('')}</div>` : '<div class="of-empty">올라온 영상이 없습니다.</div>');
      host.onclick = async (e) => {
        const btn = e.target.closest('[data-in-add], [data-in-del]');
        if (!btn) return;
        const add = 'inAdd' in btn.dataset;
        const v = this.data.items.find(x => x.yt_id === (add ? btn.dataset.inAdd : btn.dataset.inDel));
        if (!v || (!add && !confirm('이 영상을 추가 큐에서 지울까요?'))) return;
        btn.disabled = true;
        try {
          if (add) await enqueueCandidate(v.url, v.title);
          else if (!(await fetch(`/queue/inbox/${encodeURIComponent(v.yt_id)}`, { method: 'DELETE' })).ok) throw new Error('목록을 새로고침해 주세요.');
          this.data.items = this.data.items.filter(x => x.yt_id !== v.yt_id);
          this.render(host, opts);
          if (opts.onChange) opts.onChange();
        } catch (err) {
          btn.disabled = false;
          alert((add ? '큐에 넣지 못했습니다: ' : '지우지 못했습니다: ') + err.message);
        }
      };
    },
  };

  global.YS = {
    fmtUnreadDur, hms, thumbFallback, termSenseTitle, uploaderSort, queueApi, offFeed, inbox,
    monitorModels: { load: mmLoad, mount: mmMount, fields: mmFields },
    withinRecentDays,
    renderMarkdown,
    normalizeModelLabel,
    mdToBloggerHtml,
    mdToXArticle,
    copyRich,
    buildSummaryHtmlFile,
    exportSummaryFile,
    blogPeople,
    escapeHtml,
    attrEscape,
    fmtDate,
    collections,
    queueFlag,
    queueResult,
    queueStatus,
    queueNote,
    queueTitle,
    queueBadge,
    SEARCH_SCOPES,
    itemSearch,
    filterChips,
    readPlace,
    markWords,
    landSummary,
    showTranscript,
    paintProgress,
    toast: _ysToast,
    fmtDateShort,
    fmtClock,
    cardTitles,
    openCardMenu,
    ytVideoId,
    apiMarkRead,
    apiBookmark,
    apiDeleteItem,
    undoToast,
    deleteWithUndo,
    isPendingDelete,
    apiSummaryContent,
    decoratePeople,
    termNotesToTips,
    apiPublishBlog,
    apiDeleteBlog,
    ensureReaderAssets,
    applyTitleTranslation,
    stripSummaryPopupChrome,
    pinMetaToHead,
    ensureTermExclusions,
    apiTermExclusion,
    renderExcludedPeople,
    applyTermExclusions,
    stripBriefMarks: _stripBriefMarks,
    setupStickySummarySections,
    setSummaryNotes,
    attachSummaryNotes,
    splitSummarySections,
    attachSectionEditors,
    openBlogMenu,
    askConfirm,
    listTermExclusions: () => [..._termExcl],
    termSenses: (term) => _termSenses[term] || [],
  };

  // ── 키프레임 스트립(가로 스크롤) + 라이트박스(원본 보기) ────────────
  // 요약 md에 주입된 <div class="kf-strip">…</div> 를 모든 요약 뷰어에서 공통 처리.
  function _setupKeyframeUI() {
    if (document.getElementById("ys-kf-style")) return;
    const css = `
.kf-strip{display:flex;gap:.7rem;overflow-x:auto;padding:.5rem .15rem .9rem;margin:.6rem 0 1.2rem;-webkit-overflow-scrolling:touch;}
.kf-strip figure{margin:0;flex:0 0 auto;width:280px;border:1px solid var(--border,#e5e5e5);border-radius: 2px;overflow:hidden;background:var(--surface,#fff);box-shadow:0 1px 3px rgba(0,0,0,.07);transition:transform .18s ease,box-shadow .18s ease,border-color .18s ease;}
.kf-strip figure:hover{transform:translateY(-2px);box-shadow:0 8px 22px rgba(0,0,0,.16);border-color:var(--border-strong,var(--border,#ccc));}
.kf-strip img{display:block;width:100%;height:158px;object-fit:cover;cursor:zoom-in;}
/* 세로 영상(쇼츠 등) 캡처는 비율을 유지한다(2026-11-20 사용자 지시, yt 2076) — 16:9 상자에 넣으면 위아래가 잘렸다.
   figure.kf-portrait는 이미지가 실린 뒤 _markPortraitKf가 붙인다. 높이를 정하고 폭은 비율대로. */
.kf-strip figure.kf-portrait{width:auto;}
.kf-strip figure.kf-portrait img{width:auto;height:min(420px,62vh);aspect-ratio:auto;object-fit:contain;}
/* 캡처 아래 캡션은 보이지 않는다(2026-10-24 사용자 지시) — 예전 요약 md에 남은 figcaption도 화면에서 숨긴다 */
.kf-strip figcaption{display:none;}
.kf-strip figcaption b{color:var(--highlight,var(--accent,#2563eb));font-family:ui-monospace,monospace;font-size:.68rem;font-weight:600;flex-shrink:0;background:var(--highlight-soft,rgba(99,102,241,.1));padding:.06rem .38rem;border-radius: 2px;}
/* ── 외국어 제목의 원문 병기(번역 제목이 H1, 원문은 그 아래 작게) ── */
.sum-title-orig{margin:-.55rem 0 1.15rem;font-size:.8em;font-weight:400;line-height:1.5;color:var(--muted,#8a8279);opacity:.85;word-break:keep-all;}
/* ── 제목 고정 래퍼(h1 + 원문 병기) — 배경·패딩은 각 화면 CSS가 지정 ── */
.sum-head-sticky{position:sticky;top:0;z-index:6;}
/* 상·하 여백은 래퍼 패딩이 전담한다. 내부 마진을 남기면 원문 병기 유무에 따라
   아래쪽만 달라진다(h1 margin-bottom vs 병기의 음수 margin-top이 상쇄). */
.sum-head-sticky h1{margin:0 !important;}
.sum-head-sticky .sum-title-orig{margin:.08rem 0 0 !important;}   /* 한글 제목-원문 간격 .28→.08rem (2026-09-10 지시) */
/* ── 메타 칩 헤더(메타정보 표 → 변환) ── */
.ys-meta{display:flex;flex-wrap:wrap;align-items:center;gap:.3rem;margin:.42rem 0 .95rem;padding-bottom:.68rem;border-bottom:1px solid var(--border,#e5e5e5);}
.ys-meta-compact{gap:.26rem;}
.ys-meta-row{display:flex;flex-wrap:wrap;align-items:center;gap:.26rem;width:100%;}
.ys-chip{display:inline-flex;align-items:center;gap:.28em;font-size:.75rem;color:var(--muted,#666);background:var(--surface2,#f3f0e9);border:1px solid var(--border,#e5e5e5);border-radius:2px;padding:.19rem .52rem;line-height:1.2;}
.ys-chip-up{color:var(--text,#222);font-weight:600;}
.ys-chip-date,.ys-chip-dur,.ys-chip-model{font-family:inherit;font-size:.75rem;letter-spacing:normal;}
.ys-model-mark{width:13px;height:13px;object-fit:contain;flex:none;border-radius:2px;}
.ys-model-mark-wait:empty{display:none;}
.ys-chip-arrow{opacity:.6;margin:0 .06em;}
.ys-chip a{color:inherit;text-decoration:none;}
a.ys-chip-link{color:var(--highlight,#2563eb);border-color:color-mix(in oklab,var(--highlight,#2563eb) 38%,transparent);background:var(--highlight-soft,rgba(99,102,241,.08));text-decoration:none;font-weight:600;transition:filter .15s;}
a.ys-chip-link:hover{filter:brightness(1.12);text-decoration:none;}
/* ── 한눈 요약 callout ── 소제목(h3: 왼쪽 막대+그라데이션 띠)과 다른 모양 — 사방 테두리 카드, 채운 배지, 번호 요점 */
.ys-tldr{position:relative;margin:1.2rem 0 .8rem;padding:.7rem .9rem;background:var(--surface2,#f6f3ec);border:1px solid var(--border,#e5e5e5);border-radius:8px;}
.ys-tldr-label{list-style:none;cursor:pointer;user-select:none;display:flex;align-items:center;gap:.55rem;}
.ys-tldr-label::-webkit-details-marker{display:none;}
.ys-tldr-badge{display:inline-flex;align-items:center;font-size:.72rem;font-weight:700;letter-spacing:.04em;line-height:1;color:#fff;background:var(--highlight,#2563eb);border-radius:999px;padding:.32rem .7rem;}
.ys-tldr-count{font-size:.75rem;color:var(--muted,#666);}
.ys-tldr-chev{margin-left:auto;font-size:.7rem;line-height:1;color:var(--muted,#666);transition:transform .15s;}
.ys-tldr[open] .ys-tldr-chev{transform:rotate(90deg);}
.ys-tldr[open] .ys-tldr-label{margin-bottom:.7rem;padding-bottom:.6rem;border-bottom:1px dashed var(--border,#e5e5e5);}
.ys-tldr ul{margin:0 !important;padding-left:0 !important;list-style:none;counter-reset:ys-tldr;}
.ys-tldr li{position:relative;list-style:none;margin-bottom:.4rem !important;padding-left:1.9rem;counter-increment:ys-tldr;}  /* font-size/line-height는 본문 .sum-md li 규칙을 물려받아 동일 크기(일반·몰입 모두) */
.ys-tldr li:last-child{margin-bottom:0;}
.ys-tldr li::before{content:counter(ys-tldr);position:absolute;left:0;top:.2em;width:1.3rem;height:1.3rem;border-radius:50%;display:flex;align-items:center;justify-content:center;font-size:.7rem;font-weight:700;color:var(--highlight,#2563eb);border:1px solid color-mix(in oklab,var(--highlight,#2563eb) 45%,transparent);background:var(--surface,#fff);}
.ys-tldr li::marker{content:none;}
/* 번호 클릭 → 해당 소제목 이동(2026-11-23). 이어진 요점만 번호 원이 눌리는 모양이다. */
.ys-tldr li[data-brief]::before{cursor:pointer;transition:background .15s,color .15s;}
/* 도착한 소제목은 테두리 빛으로 잠깐 표시 — h3에 그라데이션 띠가 있어 배경색은 안 보인다 */
@keyframes ys-brief-hit{0%,40%{box-shadow:0 0 0 2px color-mix(in oklab,var(--highlight,#2563eb) 70%,transparent);}100%{box-shadow:0 0 0 2px transparent;}}
.ys-brief-hit{animation:ys-brief-hit 1.6s ease-out;}
.ys-lb{position:fixed;inset:0;background:rgba(0,0,0,.92);display:none;z-index:99999;cursor:zoom-out;}
.ys-lb.open{display:block;}
.ys-lb-viewport{position:absolute;inset:0;overflow:hidden;touch-action:pinch-zoom;}
.ys-lb-track{display:flex;height:100%;will-change:transform;transition:transform .3s cubic-bezier(.22,.61,.36,1);}
.ys-lb-track.dragging{transition:none;}
.ys-lb-slide{flex:0 0 100%;height:100%;display:flex;align-items:center;justify-content:center;padding:1.5rem;}
.ys-lb-slide img{max-width:88vw;max-height:92vh;border-radius: 2px;box-shadow:0 6px 40px rgba(0,0,0,.5);pointer-events:none;-webkit-user-drag:none;user-select:none;}
.ys-lb-nav{position:fixed;top:50%;transform:translateY(-50%);background:rgba(0,0,0,.4);color:#fff;border:none;font-size:2.2rem;line-height:1;width:52px;height:72px;border-radius: 2px;cursor:pointer;display:flex;align-items:center;justify-content:center;user-select:none;}
.ys-lb-nav:hover{background:rgba(0,0,0,.7);}
.ys-lb-prev{left:1.2rem;} .ys-lb-next{right:1.2rem;}
.ys-lb-count{position:fixed;bottom:1.2rem;left:50%;transform:translateX(-50%);color:rgba(255,255,255,.85);font-size:13px;font-family:ui-monospace,monospace;background:rgba(0,0,0,.5);padding:.15rem .65rem;border-radius: 2px;}
.ys-lb-cap{position:fixed;bottom:3rem;left:50%;transform:translateX(-50%);max-width:80vw;text-align:center;color:rgba(255,255,255,.92);font-size:13.5px;line-height:1.5;background:rgba(0,0,0,.5);padding:.4rem .85rem;border-radius: 2px;}
.ys-lb-cap:empty{display:none;}
.ys-lb-cap b{color:#9db4ff;font-family:ui-monospace,monospace;margin-right:.4rem;}
.ys-lb-jump{position:fixed;top:1.1rem;left:50%;transform:translateX(-50%);display:inline-flex;align-items:center;gap:.4rem;padding:.45rem .9rem;border-radius:999px;background:rgba(0,0,0,.6);border:1px solid rgba(255,255,255,.28);color:#fff;font-size:13px;text-decoration:none;white-space:nowrap;}
.ys-lb-jump:hover{background:rgba(255,255,255,.16);}
.ys-lb-jump[hidden]{display:none;}
.kf-ico{display:none;}  /* 좌측 강조 바가 마커 역할 — 글리프 중복 제거 */
/* 인명 소개(어두운 소개 창, 누른 낱말 곁) */
.person-name{cursor:pointer;text-decoration:underline dotted;text-decoration-color:var(--muted,#999);text-underline-offset:3px;}
.person-name:hover{text-decoration-style:solid;}
#ys-person-toast{position:fixed;left:0;top:0;opacity:0;pointer-events:none;transform:translateY(4px);transition:opacity .14s,transform .14s;z-index:10050;width:max-content;max-width:min(260px,calc(100vw - 24px));word-break:keep-all;overflow-wrap:break-word;background:#1f2329;color:#e8eaed;border:1px solid #343a42;box-shadow:0 10px 30px rgba(0,0,0,.35);border-radius:9px;padding:.6rem .75rem .5rem;font-size:11.5px;line-height:1.5;}
#ys-person-toast.show{opacity:1;transform:none;pointer-events:auto;}
#ys-person-toast::before{content:"";position:absolute;left:calc(var(--arrow-x,50%) - 6px);top:-6px;width:10px;height:10px;background:#1f2329;border-left:1px solid #343a42;border-top:1px solid #343a42;transform:rotate(45deg);}
#ys-person-toast.above::before{top:auto;bottom:-6px;transform:rotate(225deg);}
#ys-person-toast .pt-name{font-weight:700;margin-bottom:.2rem;color:#fff;}
#ys-person-toast .pt-ko{font-weight:400;color:#9aa0a6;margin-left:.35rem;font-size:.92em;}
#ys-person-toast .pt-bio{color:#d5d8dc;}
#ys-person-toast .pt-foot{display:flex;align-items:center;gap:.5rem;margin-top:.4rem;font-size:10.5px;}
#ys-person-toast .pt-src{color:#8ab4f8;text-decoration:none;}
#ys-person-toast .pt-date{color:#7f868f;}
#ys-person-toast .pt-ex,#ys-person-toast .pt-undo,#ys-person-toast .pt-kobtn{margin-left:auto;background:transparent;border:1px solid #444b55;color:#b8bec6;border-radius:6px;padding:.05rem .45rem;font-size:10.5px;cursor:pointer;}
#ys-person-toast .pt-ex:hover,#ys-person-toast .pt-undo:hover,#ys-person-toast .pt-kobtn:hover{border-color:#6b7380;color:#fff;}
#ys-person-toast .pt-kobtn+.pt-ex{margin-left:0;}
#ys-person-toast .pt-ex,#ys-person-toast .pt-kobtn{display:inline-flex;align-items:center;justify-content:center;width:26px;height:22px;padding:0;font-size:12px;font-weight:700;line-height:1;flex:none;}
#ys-person-toast .pt-done{color:#9aa0a6;}
/* 용어 툴팁(요약 팝업 화면 전용, 2026-12-07 — td term-tips와 같은 모양·인명과 같은 회색 점선 밑줄) */
.term-tip{cursor:pointer;text-decoration:underline dotted;text-decoration-color:var(--muted,#999);text-underline-offset:3px;}
.term-tip:hover,.term-tip:focus-visible{text-decoration-style:solid;outline:none;}
#ys-term-tip{position:fixed;left:0;top:0;opacity:0;pointer-events:none;transform:translateY(4px);transition:opacity .14s,transform .14s;z-index:10050;width:max-content;max-width:min(260px,calc(100vw - 24px));word-break:keep-all;overflow-wrap:break-word;background:#1f2329;color:#e8eaed;border:1px solid #343a42;box-shadow:0 10px 30px rgba(0,0,0,.35);border-radius:9px;padding:.6rem .75rem .5rem;font-size:11.5px;line-height:1.5;text-align:left;}
#ys-term-tip.show{opacity:1;transform:none;pointer-events:auto;}
#ys-term-tip::before{content:"";position:absolute;left:calc(var(--arrow-x,50%) - 6px);top:-6px;width:10px;height:10px;background:#1f2329;border-left:1px solid #343a42;border-top:1px solid #343a42;transform:rotate(45deg);}
#ys-term-tip.above::before{top:auto;bottom:-6px;transform:rotate(225deg);}
#ys-term-tip .tt-name{font-weight:700;margin-bottom:.2rem;color:#fff;}
#ys-term-tip .tt-sub{font-weight:400;color:#9aa0a6;margin-left:.3rem;font-size:.92em;}
#ys-term-tip .tt-def{color:#d5d8dc;}
#ys-term-tip .tt-foot{display:flex;align-items:center;gap:.5rem;margin-top:.4rem;font-size:10.5px;}
#ys-term-tip .tt-done{color:#9aa0a6;}
#ys-term-tip .tt-ex,#ys-term-tip .tt-undo{margin-left:auto;background:transparent;border:1px solid #444b55;color:#b8bec6;border-radius:6px;padding:.05rem .45rem;font-size:10.5px;cursor:pointer;font-family:inherit;}
#ys-term-tip .tt-ex:hover,#ys-term-tip .tt-undo:hover{border-color:#6b7380;color:#fff;}
/* PC는 본문과 비슷한 크기로(2026-12-16 사용자 지시 "PC에서 글자가 너무 작아") — td·sa 창과 같은 값 */
@media (min-width:681px){
#ys-person-toast,#ys-term-tip{max-width:340px;padding:.75rem .9rem .65rem;font-size:14px;line-height:1.55;}
#ys-person-toast .pt-foot,#ys-person-toast .pt-undo,#ys-term-tip .tt-foot,#ys-term-tip .tt-ex,#ys-term-tip .tt-undo{font-size:12.5px;}
#ys-person-toast .pt-ex,#ys-person-toast .pt-kobtn{width:30px;height:26px;font-size:13px;}
}
/* 소제목 우측 시각 pill은 표시하지 않는다(2026-09-03 사용자 지시). 요소는 남긴다 —
   목차(_tocLabel)와 시각 이동이 이 값을 읽는다. */
.kf-time{display:none;}
/* 요약 소제목(h3) 리본: 좌측 강조 바 + 틴트. flex로 두지 않는다 — 제목 안의 인명·굵게·코드가 각각 칸이 되어
   문장이 벌어지고 칸마다 따로 줄바꿈된다(2026-12-31). */
.sum-md h3,.md-body h3,.markdown h3{display:block;background:linear-gradient(90deg,var(--highlight-soft,rgba(99,102,241,.1)),transparent 88%);border-left:3px solid var(--highlight,var(--accent,#6366f1));padding:.5rem .8rem;border-radius: 2px;margin:1.7rem 0 .75rem;}
.ys-tldr + .sum-topic-section > h3{margin-top:.5rem;}   /* 한눈 요약 카드 바로 아래 첫 소제목 — 카드 여백과 겹쳐 벌어지지 않게 */
/* 뷰어에서 JS가 h3별로 만든 경계 안에서만 소제목을 고정한다. */
.sum-topic-section{display:flow-root;min-width:0;}
.sum-topic-section>h3{position:sticky;top:calc(var(--sum-topic-sticky-top,0px) + 8px);z-index:5;background:linear-gradient(90deg,var(--highlight-soft,rgba(99,102,241,.1)),transparent 88%),var(--sum-topic-sticky-bg,var(--surface,#fff));box-shadow:0 -8px 0 var(--sum-topic-sticky-bg,var(--surface,#fff)),0 8px 10px -12px rgba(0,0,0,.45);transition:opacity .15s ease;}
.sum-topic-section>h3.sum-topic-leaving{opacity:0;pointer-events:none;}
/* 구간 수정 버튼 — 메모 상자 안에서는 .summary-memo button 모양(메모 버튼과 나란히)을 따르고 글자만 흐리게. */
.sec-edit-btn{flex:none;cursor:pointer;color:var(--muted,#8a8f95) !important;}
h3 > .sec-edit-btn{float:right;padding:0 .42em;border:0;border-radius:5px;background:none;font-size:.8em;line-height:1.6;opacity:.55;}
.sec-edit-btn:hover:not([disabled]){color:var(--text,#34443a) !important;}
.sec-edit-btn[disabled]{opacity:.4;cursor:default;}
.sec-edit-box{margin:.5rem 0 1rem;}
.sec-edit-box textarea{display:block;box-sizing:border-box;width:100%;resize:vertical;font-family:ui-monospace,SFMono-Regular,Menlo,monospace;font-size:.86rem;line-height:1.6;padding:10px;border:1px solid var(--border,#ccd5ce);border-radius:7px;background:var(--surface,#fff);color:var(--text,#242424);}
.sec-edit-bar{display:flex;align-items:center;gap:6px;margin-top:6px;}
.sec-edit-bar button{font:inherit;font-size:.8rem;padding:6px 12px;border:1px solid var(--border,#d9deda);border-radius:6px;background:var(--surface,#fff);color:var(--text,#34443a);cursor:pointer;}
.sec-edit-status{font-size:.78rem;color:var(--muted,#7a7f87);}
.ys-blog-menu{position:fixed;z-index:9999;min-width:180px;padding:4px;border:1px solid var(--border,#d9deda);border-radius:9px;background:var(--surface,#fff);box-shadow:0 10px 24px -12px rgba(0,0,0,.45);display:flex;flex-direction:column;gap:1px;}
.ys-blog-menu-item{display:flex;align-items:center;justify-content:space-between;gap:12px;width:100%;padding:7px 10px;border:0;border-radius:6px;background:none;color:var(--text,#242424);font:inherit;font-size:.86rem;text-align:left;cursor:pointer;white-space:nowrap;}
.ys-blog-menu-item:hover:not([disabled]){background:var(--surface2,#f3f5f3);}
.ys-blog-menu-item[disabled]{opacity:.45;cursor:default;}
.ys-blog-menu-item.danger .ys-blog-menu-label{color:var(--error,#c0392b);}
.ys-blog-menu-hint{font-size:.72rem;color:var(--muted,#7a7f87);}
.ys-blog-menu-head{padding:5px 10px 6px;margin-bottom:2px;border-bottom:1px solid var(--border,#e4e7e4);font-size:.72rem;color:var(--muted,#7a7f87);}
/* 블로그 발행 확인 팝업 — wm #pubModal과 같은 배치(머리·안내문·오른쪽 버튼), 모바일도 가운데 */
.ys-confirm{position:fixed;inset:0;z-index:10000;display:flex;align-items:center;justify-content:center;padding:16px;background:rgba(16,24,40,.45);}
.ys-confirm-card{width:100%;max-width:400px;display:flex;flex-direction:column;gap:14px;padding:20px 22px;border:1px solid var(--border,#e4e4e7);border-radius:var(--radius-lg,12px);background:var(--surface,#fff);color:var(--text,#18181b);box-shadow:0 18px 48px -16px rgba(0,0,0,.45);font-family:var(--font-sans,inherit);}
.ys-confirm-head{display:flex;justify-content:space-between;align-items:center;gap:12px;font-size:16px;font-weight:700;letter-spacing:-.01em;}
.ys-confirm-close{flex:none;width:30px;height:30px;border-radius:10px;border:1px solid var(--border,#e4e4e7);background:var(--surface2,#f1f3f5);color:var(--muted,#71717a);font-size:13px;line-height:1;cursor:pointer;}
.ys-confirm-close:hover{color:var(--text,#18181b);}
.ys-confirm-msg{margin:0;font-size:14px;line-height:1.6;color:var(--text,#18181b);white-space:pre-line;word-break:keep-all;}
.ys-confirm-actions{display:flex;justify-content:flex-end;gap:8px;}
.ys-confirm-actions button{height:34px;padding:0 16px;border-radius:6px;font:inherit;font-size:14px;cursor:pointer;border:1px solid var(--border,#e4e4e7);background:var(--surface2,#f1f3f5);color:var(--text,#18181b);}
.ys-confirm-actions .ys-confirm-ok{background:var(--highlight,#D45A12);border-color:var(--highlight,#D45A12);color:#fff;font-weight:600;}
.ys-confirm-actions .ys-confirm-ok.danger{background:var(--error,#c0392b);border-color:var(--error,#c0392b);}
.ys-confirm-actions .ys-confirm-ok:hover{filter:brightness(1.07);}
/* 메모 = 노란 메모지 카드(2026-11-07, 블로그 발행본 _include_blog_notes와 같은 모양). 다크 모드는 바탕색에 섞어 맞춘다. */
.summary-memo{margin:1rem 0;padding:12px 16px;border:1px solid color-mix(in srgb,var(--surface,#fff) 62%,#d9b94a);border-radius:10px;background:color-mix(in srgb,var(--surface,#fff) 86%,#f5d36a);box-shadow:0 1px 3px rgba(120,100,40,.12);font-family:inherit;}
/* 메모가 없을 때는 버튼만 — 상자 테두리·배경·그림자를 모두 뺀다(2026-11-19 그림자가 남아 상자처럼 보였다). */
.summary-memo.empty{padding:0;border:0;background:none;box-shadow:none;border-radius:0;}
.summary-memo-text{white-space:pre-wrap;overflow-wrap:anywhere;font-size:.95em;line-height:1.65;margin-bottom:5px;}
/* 본문 첫 글자 앞의 전구 — 텍스트에 섞이지 않아 복사·검색에 걸리지 않는다. */
.summary-memo-text::before{content:"💡";margin-right:.35em;}
.summary-memo button{font:inherit;font-size:.8rem;white-space:nowrap;padding:7px 12px;margin-right:6px;border:1px solid var(--border,#d9deda);border-radius:6px;background:var(--surface,#fff);color:var(--text,#34443a);cursor:pointer;}
.summary-memo textarea{display:block;box-sizing:border-box;width:100%;resize:vertical;font:inherit;line-height:1.6;padding:10px;margin:8px 0;border:1px solid var(--border,#ccd5ce);border-radius:6px;background:var(--surface,#fff);color:var(--text,#242424);}
/* 본문 각주 별표 — sa·td 용어 툴팁·wm과 같은 파란 굵은 윗첨자(2026-11-18). relative 이동이라 줄 간격이 안 벌어진다. */
.term-mark{position:relative;top:-.45em;vertical-align:baseline;margin-left:1px;font-size:.75em;font-weight:700;line-height:0;color:#3b82f6;}
/* 섹션별 용어 해설 묶음. 좌측 인용선은 컨테이너 하나에만 두고 각 용어는 행으로 나눈다. */
.sum-md .term-note,.md-body .term-note,.markdown .term-note{font-size:.82em!important;line-height:1.55;color:var(--muted,#7a7f87)!important;margin:-.28rem 0 1rem!important;padding-left:.4rem;border-left:2px solid var(--border,#d8dadd);}
.sum-md .term-notes,.md-body .term-notes,.markdown .term-notes{margin:-.2rem 0 1.15rem;padding:.25rem .72rem .25rem .4rem;border-left:2px solid var(--border,#d8dadd);background:color-mix(in oklab,var(--surface2,#f5f5f4) 72%,transparent);}
.sum-md .term-notes .term-note,.md-body .term-notes .term-note,.markdown .term-notes .term-note{margin:0!important;padding:0!important;border-left:0!important;}
.sum-md .term-note strong,.md-body .term-note strong,.markdown .term-note strong{color:inherit;}
.term-note .term-note-word{cursor:pointer;border-radius:3px;transition:color .12s,background .12s;}
.term-note .term-note-word:hover,.term-note .term-note-word:focus-visible{color:#c0392b!important;text-decoration:line-through;outline:none;}
#ys-toast{position:fixed;left:50%;bottom:28px;transform:translateX(-50%);background:#222;color:#fff;padding:.5rem .95rem;border-radius:6px;font-size:.85rem;z-index:99999;opacity:0;transition:opacity .2s;pointer-events:none;width:max-content;max-width:88vw;box-sizing:border-box;}
#ys-toast.on{opacity:.93;}`;
    const st = document.createElement("style");
    st.id = "ys-kf-style"; st.textContent = css;
    document.head.appendChild(st);

    const lb = document.createElement("div");
    lb.className = "ys-lb"; lb.id = "ys-lb";
    lb.innerHTML = '<div class="ys-lb-viewport"><div class="ys-lb-track"></div></div>'
                 + '<button class="ys-lb-nav ys-lb-prev" aria-label="이전">‹</button>'
                 + '<button class="ys-lb-nav ys-lb-next" aria-label="다음">›</button>'
                 + '<a class="ys-lb-jump" target="_blank" rel="noopener noreferrer" hidden></a>'
                 + '<div class="ys-lb-cap"></div>'
                 + '<span class="ys-lb-count"></span>';
    document.body.appendChild(lb);
    const lbViewport = lb.querySelector(".ys-lb-viewport");
    const lbTrack = lb.querySelector(".ys-lb-track");
    const lbPrev = lb.querySelector(".ys-lb-prev");
    const lbNext = lb.querySelector(".ys-lb-next");
    const lbCount = lb.querySelector(".ys-lb-count");
    const lbCap = lb.querySelector(".ys-lb-cap");
    const lbJump = lb.querySelector(".ys-lb-jump");
    let lbList = [], lbCaps = [], lbIdx = 0;   // 현재 섹션 이미지 src·캡션 목록 + 인덱스

    function _lbBuild() {                       // 현재 섹션 이미지로 슬라이드 트랙 구성
      lbTrack.innerHTML = lbList
        .map((src) => `<div class="ys-lb-slide"><img alt="" src="${src}"></div>`)
        .join("");
    }
    function _lbPos(instant) {                  // 트랙을 현재 인덱스 위치로(instant=애니메이션 없이)
      if (instant) lbTrack.classList.add("dragging");
      lbTrack.style.transform = `translateX(${-lbIdx * 100}%)`;
      if (instant) { void lbTrack.offsetWidth; lbTrack.classList.remove("dragging"); }
    }
    function lbShow(i, instant) {
      if (!lbList.length) return;
      lbIdx = Math.max(0, Math.min(i, lbList.length - 1));   // 클램프(순환 안 함)
      _lbPos(instant);
      lbCap.innerHTML = lbCaps[lbIdx] || "";   // 이미지 하단 캡션(넘버링 위)
      const at = /\/kf_(\d+)\.jpg/.exec(lbList[lbIdx]);                     // 파일 이름의 숫자 = 영상 속 초
      lbJump.hidden = !(at && _videoId);
      if (!lbJump.hidden) {
        lbJump.href = `https://www.youtube.com/watch?v=${_videoId}&t=${Number(at[1])}s`;
        lbJump.textContent = `▶ 영상 ${hms(Number(at[1]))}부터 보기`;
      }
      const multi = lbList.length > 1;
      lbPrev.style.display = (multi && lbIdx > 0) ? "" : "none";                 // 처음이면 이전 숨김
      lbNext.style.display = (multi && lbIdx < lbList.length - 1) ? "" : "none"; // 끝이면 다음 숨김
      lbCount.style.display = multi ? "" : "none";
      lbCount.textContent = multi ? `${lbIdx + 1}/${lbList.length}` : "";
    }
    // 라이트박스 history 연동 + 스와이프 상태
    let lbPushed = false;   // 라이트박스용 history 상태 push 여부
    let lbAbsorb = false;   // 사용자 닫기로 생기는 정리 popstate 1회 흡수
    let lbSwiped = false;   // 스와이프 직후 click(닫기) 억제
    function lbClose() {
      if (!lb.classList.contains("open")) return;
      lb.classList.remove("open");
      if (lbPushed) { lbPushed = false; lbAbsorb = true; history.back(); }  // push했던 상태 정리(popstate는 아래서 흡수)
    }

    lb.addEventListener("click", (e) => {
      if (lbSwiped) { lbSwiped = false; return; }      // 스와이프/드래그 끝에서 따라오는 click은 무시
      if (e.target.closest(".ys-lb-cap, .ys-lb-jump")) return;   // 캡션·영상 링크는 닫지 않는다
      lbClose();                                       // 그 외(배경/이미지) 탭 → 닫기(화살표는 stopPropagation)
    });
    lbPrev.addEventListener("click", (e) => { e.stopPropagation(); lbShow(lbIdx - 1); });
    lbNext.addEventListener("click", (e) => { e.stopPropagation(); lbShow(lbIdx + 1); });

    // 세로 캡처 표시 — load는 거품이 안 올라와 캡처 단계에서 받는다(어느 화면에서 그린 요약이든 한 곳에서)
    const _markPortraitKf = (im) => {
      if (!im.naturalWidth) return;
      const fig = im.closest(".kf-strip figure");
      if (fig) fig.classList.toggle("kf-portrait", im.naturalHeight > im.naturalWidth * 1.05);
    };
    document.addEventListener("load", (e) => {
      const im = e.target;
      if (im && im.tagName === "IMG" && im.closest && im.closest(".kf-strip")) _markPortraitKf(im);
    }, true);
    document.querySelectorAll(".kf-strip img").forEach((im) => { if (im.complete) _markPortraitKf(im); });

    // 이벤트 위임: 스트립 이미지 클릭 → 같은 섹션 이미지들로 라이트박스 구성
    document.addEventListener("click", (e) => {
      const im = e.target.closest && e.target.closest(".kf-strip img");
      if (!im) return;
      const strip = im.closest(".kf-strip");
      const imgs = strip ? [...strip.querySelectorAll("img")] : [im];
      lbList = imgs.map((x) => x.src);
      lbCaps = imgs.map(() => "");               // 크게 보기에도 캡션은 띄우지 않는다(2026-10-24 사용자 지시)
      _lbBuild();
      lbShow(imgs.indexOf(im), true);       // 열 때는 애니메이션 없이 해당 이미지로
      lb.classList.add("open");
      lbPushed = true;
      history.pushState({ ysLb: 1 }, "");   // 뒤로가기 1회 = (아래 모달이 아니라) 라이트박스만 닫기
    });
    // 캡처 단계 등록 → 다른 모달의 ESC 핸들러(버블)보다 먼저 가로챔.
    // 라이트박스가 열려 있을 때만 처리하고 stopPropagation으로 이벤트를 막아,
    // ESC가 아래의 요약/전사 팝업까지 닫는 것을 방지(라이트박스만 닫힘).
    document.addEventListener("keydown", (e) => {
      if (!lb.classList.contains("open")) return;
      if (e.key === "Escape") { e.stopPropagation(); lbClose(); }
      else if (e.key === "ArrowLeft") { e.stopPropagation(); lbShow(lbIdx - 1); }
      else if (e.key === "ArrowRight") { e.stopPropagation(); lbShow(lbIdx + 1); }
    }, true);

    // 뒤로가기(popstate): 라이트박스가 열려 있으면 그것만 닫고 아래 모달 핸들러는 막는다.
    // 캡처 단계 + stopImmediatePropagation → 등록 순서와 무관하게 모바일 모달 popstate보다 우선.
    window.addEventListener("popstate", (e) => {
      if (lbAbsorb) { lbAbsorb = false; e.stopImmediatePropagation(); return; }   // 사용자 닫기 정리 pop 흡수
      if (lb.classList.contains("open")) {
        lb.classList.remove("open"); lbPushed = false;
        e.stopImmediatePropagation();   // 아래 모달까지 닫히지 않게
      }
    }, true);

    // 모바일: 손가락을 따라 트랙이 움직이고, 놓으면 다음/이전으로 스냅(부드러운 전환)
    let _tx = 0, _ty = 0, _drag = false, _moved = false;
    lb.addEventListener("touchstart", (e) => {
      if (!lbList.length || e.touches.length > 1) { _drag = false; lbTrack.classList.remove("dragging"); return; }  // 핀치는 브라우저에 양보
      const t = e.changedTouches[0];
      _tx = t.clientX; _ty = t.clientY; _drag = true; _moved = false;
      lbTrack.classList.add("dragging");           // 드래그 중엔 전환 끄고 즉시 추종
    }, { passive: true });
    lb.addEventListener("touchmove", (e) => {
      if (!_drag) return;
      if (e.touches.length > 1) { _drag = false; lbTrack.classList.remove("dragging"); lbShow(lbIdx); return; }  // 핀치 시작 → 드래그 취소·제자리
      const t = e.changedTouches[0], dx = t.clientX - _tx, dy = t.clientY - _ty;
      if (!_moved && Math.abs(dx) < Math.abs(dy)) { _drag = false; lbTrack.classList.remove("dragging"); return; }  // 세로 제스처
      if (Math.abs(dx) > 6) _moved = true;
      const atEnd = (lbIdx === 0 && dx > 0) || (lbIdx === lbList.length - 1 && dx < 0);
      const off = atEnd ? dx * 0.35 : dx;          // 양 끝에선 저항(고무줄)
      lbTrack.style.transform = `translateX(calc(${-lbIdx * 100}% + ${off}px))`;
    }, { passive: true });
    lb.addEventListener("touchend", (e) => {
      if (!_drag) return;
      _drag = false; lbTrack.classList.remove("dragging");
      const dx = e.changedTouches[0].clientX - _tx;
      const w = lbViewport.clientWidth || 1;
      if (_moved) lbSwiped = true;                 // 드래그였으면 직후 click(닫기) 억제
      if (Math.abs(dx) > Math.min(60, w * 0.18)) lbShow(lbIdx + (dx < 0 ? 1 : -1));  // 임계 넘으면 이동
      else lbShow(lbIdx);                           // 아니면 제자리 스냅(애니메이션)
    }, { passive: true });
  }
  if (document.body) _setupKeyframeUI();
  else document.addEventListener("DOMContentLoaded", _setupKeyframeUI);
  _setupTermNoteUI();                       // 각주 용어 클릭(제외) — 위임 리스너라 시점 무관
  _setupTermTipUI();                        // 요약 팝업 용어 툴팁(termNotesToTips) — 위임 리스너

  // 캡처 이미지 재시도: 원격(Tailscale) 접속에서 여러 장을 한꺼번에 받다가 일부 요청이 서버에
  // 닿지도 못하고 실패하면 브라우저는 깨진 그림으로 두고 다시 받지 않는다(2026-10-02 '스타십'
  // 요약: 휴대폰에서 두 번째 캡처 묶음 3장만 요청 기록 없이 깨짐). 실패하면 조금 쉬었다가 3번까지
  // 다시 받는다. error는 버블링되지 않아 캡처 단계 위임으로 받는다.
  document.addEventListener("error", (e) => {
    const img = e.target;
    if (!(img instanceof HTMLImageElement) || !/\/sframe\//.test(img.src)) return;
    const n = Number(img.dataset.retry || 0);
    if (n >= 3) return;
    img.dataset.retry = String(n + 1);
    setTimeout(() => {
      const u = new URL(img.src, location.href);
      u.searchParams.set("r", String(n + 1));
      img.src = u.toString();
    }, 800 * (n + 1));
  }, true);

  // 목록 카드 좌하단 #id(내부 DB item_id) — 클릭하면 숫자만 복사(2026-10-10 사용자 지시, sa·td·wm과 같은 기능).
  // 카드 자체가 클릭으로 요약을 여므로 캡처 단계에서 받아 카드 클릭으로 번지지 않게 한다.
  document.addEventListener("click", (e) => {
    const el = e.target.closest && e.target.closest(".hist-card-id");
    if (!el) return;
    e.preventDefault();
    e.stopPropagation();
    const id = String(el.dataset.id || "");
    const txt = `yt ${id}`;   // 서비스 약칭을 붙여 복사(2026-10-12 사용자 지시 — 'yt 1111')
    const flash = () => {
      el.textContent = "복사됨 ✓";
      el.classList.add("copied");
      clearTimeout(el._t);
      el._t = setTimeout(() => { el.textContent = "#" + id; el.classList.remove("copied"); }, 1000);
    };
    const legacy = () => {
      const ta = document.createElement("textarea");
      ta.value = txt;
      ta.style.cssText = "position:fixed;opacity:0;top:0;left:0";
      document.body.appendChild(ta);
      ta.select();
      try { document.execCommand("copy"); } catch (_) {}
      ta.remove();
      flash();
    };
    if (navigator.clipboard && window.isSecureContext) navigator.clipboard.writeText(txt).then(flash).catch(legacy);
    else legacy();
  }, true);

  global.YS.setupKeyframeUI = _setupKeyframeUI;
})(window);

/* ── 팝업이 열려 있는 동안 뒤 화면 스크롤 막기(2026-10-14 사용자 지시, td와 같은 방식) ──
   html의 overflow-x:clip 때문에 body overflow:hidden이 화면 스크롤로 전달되지 않는다. body를 고정하거나
   html overflow를 막으면 상단 고정 영역(sticky)이 배경 뒤에서 사라져서, 스크롤 입력만 막는다. */
(function () {
  const OPEN = '.modal-overlay.open, #ys-lb.open, #modal.open, #sum-overlay:not([hidden]), #queue-overlay:not([hidden]), #trans-overlay:not([hidden]), #prompt-overlay:not([hidden]), #channels-overlay:not([hidden])';
  // 화면 배치는 건드리지 않고(상단 고정 영역 유지) 팝업이 열려 있는 동안 휠·터치 스크롤이 뒤 화면을 움직이지
  // 못하게 막는다. 팝업 안의 스크롤 영역은 그 방향으로 더 움직일 수 있을 때만 허용(끝에 닿으면 뒤로 안 번짐).
  let active = false, touchY = 0;
  // 휠은 한 번 굴릴 때 수십 번 온다 — 같은 자리에서 이어지는 동안은 스크롤 영역을 다시 찾지 않는다(스타일 계산이 부담이었다).
  let seen = null, boxes = [], seenAt = 0;
  function scrollBoxes(target) {
    const now = performance.now();
    if (target !== seen || now - seenAt > 400) {
      seen = target; boxes = [];
      for (let el = target; el && el !== document.body && el !== document.documentElement; el = el.parentElement) {
        if (/(auto|scroll)/.test(getComputedStyle(el).overflowY)) boxes.push(el);
        if (el.matches(OPEN)) break;
      }
    }
    seenAt = now;
    return boxes;
  }
  function block(e, dy) {
    if (!dy) return;
    const free = scrollBoxes(e.target).some(el => dy > 0
      ? el.scrollTop + el.clientHeight < el.scrollHeight - 1 : el.scrollTop > 0);
    if (!free && e.cancelable) e.preventDefault();
  }
  const onWheel = (e) => block(e, e.deltaY);
  const onTouchStart = (e) => { touchY = e.touches[0] ? e.touches[0].clientY : 0; };
  const onTouchMove = (e) => { const y = e.touches[0] ? e.touches[0].clientY : touchY; block(e, touchY - y); touchY = y; };
  // 키로 움직일 팝업 스크롤 영역: 마우스가 올라가 있는 영역(휠과 같다 — 몰입형은 캡처 열·본문 중 마우스 쪽),
  // 마우스가 스크롤 영역 밖이면 맨 위 팝업에서 가장 긴 영역(본문).
  let pointerX = -1, pointerY = -1;
  const onPointer = (e) => { pointerX = e.clientX; pointerY = e.clientY; };
  function popupScroller(roots) {
    const inView = pointerX >= 0 && pointerX < innerWidth && pointerY >= 0 && pointerY < innerHeight;
    const hit = document.elementFromPoint(inView ? pointerX : innerWidth / 2, inView ? pointerY : innerHeight / 2);
    const root = roots.find(r => hit && r.contains(hit));
    if (!root || root.id === 'ys-lb') return null;   // 캡처 확대 창은 ←→만 쓴다
    const scrollable = (el) => /(auto|scroll)/.test(getComputedStyle(el).overflowY) && el.scrollHeight > el.clientHeight + 1;
    for (let el = hit; el && el !== root.parentElement; el = el.parentElement) if (scrollable(el)) return el;
    return [...root.querySelectorAll('*')].filter(scrollable).sort((a, b) => b.scrollHeight - a.scrollHeight)[0] || null;
  }
  // 포커스가 팝업 밖(보통 body)이거나 팝업 안이라도 스크롤 영역 밖(머리줄 버튼 등)이면 키 스크롤이 갈 곳이 없어
  // 뒤 화면으로 가거나 아무 일도 없다 — 막고 팝업 본문을 직접 움직인다
  // (2026-12-08 — 막기만 해서 요약 창·몰입형에서 ↑↓·PageDown·Space가 먹지 않았다).
  const onKey = (e) => {
    if (!['PageDown', 'PageUp', 'End', 'Home', ' ', 'ArrowDown', 'ArrowUp'].includes(e.key)) return;
    if (e.altKey || e.ctrlKey || e.metaKey) return;
    const t = e.target;
    if (t.closest && t.closest('input, textarea, select, [contenteditable="true"]')) return;
    const roots = [...document.querySelectorAll(OPEN)];
    const own = roots.find(r => r.contains(t));
    if (own) {
      if (e.key === ' ' && t.closest('button, a[href], summary, [role="button"]')) return;   // Space = 버튼 누르기
      for (let el = t; el && el !== own.parentElement; el = el.parentElement) {
        if (/(auto|scroll)/.test(getComputedStyle(el).overflowY) && el.scrollHeight > el.clientHeight + 1) return;   // 브라우저 기본 스크롤이 통한다
      }
    }
    e.preventDefault();
    const sc = popupScroller(roots);
    if (!sc) return;
    const page = sc.clientHeight * 0.85;
    if (e.key === 'Home') sc.scrollTo({ top: 0, behavior: 'smooth' });
    else if (e.key === 'End') sc.scrollTo({ top: sc.scrollHeight, behavior: 'smooth' });
    else {
      const up = e.key === 'ArrowUp' || e.key === 'PageUp' || (e.key === ' ' && e.shiftKey);
      const arrow = e.key.startsWith('Arrow');   // 화살표는 꾹 누를 때 연달아 오므로 즉시 이동(부드럽게 하면 서로 끊긴다)
      sc.scrollBy({ top: (up ? -1 : 1) * (arrow ? 60 : page), behavior: arrow ? 'auto' : 'smooth' });
    }
  };
  function sync() {
    const open = !!document.querySelector(OPEN);
    if (open === active) return;
    active = open;
    const fn = open ? 'addEventListener' : 'removeEventListener';
    window[fn]('wheel', onWheel, { passive: false });
    window[fn]('touchstart', onTouchStart, { passive: true });
    window[fn]('touchmove', onTouchMove, { passive: false });
    window[fn]('keydown', onKey);
  }
  document.addEventListener('pointermove', onPointer, { passive: true });
  const start = () => new MutationObserver(sync).observe(document.body,
    { subtree: true, attributes: true, attributeFilter: ['class', 'hidden'] });
  if (document.body) start(); else document.addEventListener('DOMContentLoaded', start);
})();
