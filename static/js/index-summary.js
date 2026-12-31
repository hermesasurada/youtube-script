/* 유튜브 스크립트 PC 화면 — 요약 창 — 본문·블로그·몰입 보기·글자 크기·글꼴.
   전역 범위를 함께 쓰는 일반 스크립트다. templates/index.html이 index.js → index-history → index-queue →
   index-summary → index-boot 순서로 읽는다(2026-11-17 index.js에서 분리). */
/* ── Summary Modal ── (marked.js 설정은 공유 모듈 common.js에서 일원화) */
let _summaryMd = '';      // 현재 열린 요약 원문(마크다운) — 몰입형 재구성·블로거 복사에 사용
let _titleKo = '';        // 현재 열린 요약의 번역 제목(외국어 제목일 때만 값이 있다)
let _summaryItemId = 0;   // 현재 열린 요약의 DB ID — 경로를 브라우저에 노출하지 않는다
let _summaryRead = false;

function _setSummaryVideoLinks(url) {
  const link = document.getElementById('sum-youtube-link');
  if (!link) return;
  const href = String(url || '').trim();
  link.hidden = !href;
  link.href = href || '#';
}

let _distill = null;      // 현재 영상의 증류 상태 {override, channel, effective}

/* 증류 토글 표시 — d = {override, channel, effective} | null(미조회).
   채널 따름일 때는 그 채널이 실제로 어떤 값인지(포함/제외) 옆에 함께 보여준다. */
function _setDistillUI(d) {
  const box = document.getElementById('sum-distill-ctrl');
  if (!box) return;
  _distill = d || null;
  const ov = d ? d.override : null;
  const set = ov !== null && ov !== undefined;
  box.classList.toggle('set', set);
  if (!d) {
    box.textContent = '증류 —';
    box.title = '';
    return;
  }
  const chan = d.channel ? '포함' : '제외';
  // 자동수집 채널이 아니면 따를 채널 설정 자체가 없다 → '채널'이 아니라 '기본'으로 표기한다.
  const reg  = d.registered !== false;
  const src  = reg ? '채널' : '기본';
  const srcDesc = reg ? `채널 설정을 따름 → 현재 ${chan}`
                      : `자동수집 채널이 아니라 기본값 적용 → ${chan}`;
  if (!set) {
    box.textContent = `증류 ↪ ${chan}`;      // 모바일과 같은 짧은 표기('따름'은 ↪, 근거는 툴팁) — 2026-11-18 하단 버튼 정리
    box.title = `${srcDesc}. 클릭하면 이 영상만 '포함'으로 지정`;
  } else if (ov) {
    box.textContent = '증류 ✓ 포함';
    box.title = `이 영상만 포함으로 지정됨(${src} 설정은 ${chan}). 클릭하면 '제외'로`;
  } else {
    box.textContent = '증류 ✕ 제외';
    box.title = `이 영상만 제외로 지정됨(${src} 설정은 ${chan}). 클릭하면 '${src} 따름'으로`;
  }
}

/* 클릭할 때마다 채널 따름 → 포함 → 제외 → 채널 따름 순으로 돈다. */
function cycleItemDistill() {
  const ov = _distill ? _distill.override : null;
  const next = (ov === null || ov === undefined) ? true : (ov ? false : null);
  setItemDistill(next);
}

/* 영상 단위 증류 설정 변경 — null=미설정(채널 따름), true=포함, false=제외 */
async function setItemDistill(value) {
  if (!_summaryItemId) return;
  const itemId = _summaryItemId;
  try {
    const r = await fetch('/history/distill', {
      method: 'PATCH', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ item_id: itemId, distill: value }),
    });
    const d = await r.json();
    if (d.error) throw new Error(d.error);
    if (itemId === _summaryItemId) _setDistillUI(d);
    // 목록의 증류 대상 표시·필터도 바로 맞춘다
    const it = _historyItems.find(i => i.item_id === itemId);
    if (it && d.effective !== undefined) { it.distill = !!d.effective; if (_histDistillOnly) applyHistoryFilter(true); }
  } catch (e) {
    alert('증류 설정 실패: ' + e.message);
  }
}

/* 블로그 발행 — '블로거용 복사'를 대체(2026-09-05). 같은 렌더러(mdToBloggerHtml)로 만든
   HTML을 서버에 보내 hermes_blogger로 바로 공개 발행한다(wm과 토큰 공유). 발행된 영상은
   버튼이 '🔗 블로그에서 보기'가 되고 누르면 글을 연다. */
let _blogUrl = '';
let _blogState = { stale: false, changed_at: '', published_at: '' };

function _setPubBtn(url, state) {
  _blogUrl = url || '';
  if (state) _blogState = state;
  if (!_blogUrl) _blogState = { stale: false, changed_at: '', published_at: '' };
  const b = document.getElementById('sum-publish-btn');
  if (!b) return;
  const l = b.querySelector('.pub-label');
  if (l) l.textContent = _blogUrl ? '발행됨' : '블로그 발행';
  const stamp = (_blogState.published_at || '').slice(0, 16);
  b.title = _blogUrl
    ? (stamp ? `${stamp} 게시됨` : '게시 시각 기록 없음')
      + (_blogState.stale ? ' — 이후 내용이 바뀜, 열기 또는 수정' : ' — 열기 또는 수정')
    : '요약을 내 블로그스팟에 바로 발행 (즉시 공개)';
  b.classList.toggle('published', !!_blogUrl);
  b.classList.toggle('stale', !!(_blogUrl && _blogState.stale));
  b.style.color = '';
  b.disabled = false;
}

/* 지금 보이는 본문 스크롤 영역(일반형 본문 또는 몰입형 오른쪽 글) */
function _sumScroller() {
  return _immersive ? document.querySelector('#sum-immersive-body .imm-text') : document.getElementById('sum-panel-body');
}
/* 렌더한 본문 꾸미기 — 일반형·몰입형 공통 */
function _dressSummary(root) {
  YS.setupStickySummarySections(root);      // 소제목은 해당 h3 섹션 안에서만 고정
  YS.termNotesToTips(root);                 // 각주 → 용어 툴팁(화면 전용, 블로그·파일은 각주 유지)
  YS.decoratePeople(root);                  // 인명 클릭 소개(토스트)
  YS.attachSummaryNotes(root, _summaryItemId);
  _attachSectionEditors(root);
}
function _parseSummary(root) {
  root.innerHTML = YS.renderMarkdown(_summaryMd);
  YS.applyTitleTranslation(root, _titleKo);   // 제목을 번역본으로, 원문은 아래 병기
  YS.stripSummaryPopupChrome(root);           // '핵심 내용' 머리말·목차는 팝업에서 생략
  YS.pinMetaToHead(root);                     // 메타 칩 줄도 상단 고정 영역에
}
let _normalMd = null;      // 일반형 본문이 그리고 있는 글 — 몰입형에서 고친 뒤 돌아오면 다시 그린다
function _renderNormal() {
  const body = document.getElementById('sum-panel-body');
  _parseSummary(body);
  _dressSummary(body);
  _normalMd = _summaryMd;
}

/* 소제목 구간 직접 편집(✏️). 저장되면 화면을 지금 내용으로 다시 그린다. */
function _attachSectionEditors(rootEl) {
  if (!rootEl || !_summaryItemId) return;
  const itemId = _summaryItemId;
  YS.attachSectionEditors(rootEl, {
    md: _summaryMd, itemId,
    onSaved: (content, blog) => {
      loadHistory(true);
      if (itemId !== _summaryItemId) return;               // 저장하는 사이 닫았거나 다른 영상을 열었다
      _summaryMd = content || _summaryMd;
      if (blog && _blogUrl) _setPubBtn(_blogUrl, blog);
      const place = YS.readPlace.get(_sumScroller());
      if (_immersive) _setImmersive(true);
      else { _renderNormal(); YS.markWords(_sumScroller(), YS.itemSearch.words()); }
      YS.readPlace.restore(_sumScroller(), place);
    },
  });
}

/* 메모 저장/삭제 즉시 발행 버튼 상태를 갱신한다(common.js가 알림). */
document.addEventListener('ys:blog-state', e => {
  const { itemId, blog } = e.detail || {};
  if (_blogUrl && String(itemId) === String(_summaryItemId)) _setPubBtn(_blogUrl, blog);
});

/* 발행된 글을 지금 요약·메모로 덮어쓴다. URL은 그대로고 발행시각만 갱신된다. */
async function _updateBlogPost(btn) {
  if (!_summaryMd || !_summaryItemId) return;
  if (!await YS.askConfirm({ title: '블로그 글 수정', message: '발행된 글을 지금 요약·메모로 수정할까요? (주소는 그대로입니다)', ok: '수정' })) return;
  const label = btn && btn.querySelector('.pub-label');
  const setLbl = (t, color) => { if (label) label.textContent = t; if (btn) btn.style.color = color || ''; };
  const itemId = _summaryItemId;             // 기다리는 사이 다른 영상을 열어도 처음 누른 글만 고친다
  const { html, title } = YS.mdToBloggerHtml(_summaryMd, { translatedTitle: _titleKo, people: await YS.blogPeople(itemId) });
  if (btn) btn.disabled = true;
  setLbl('수정 중…');
  try {
    const r = await fetch('/history/publish-blog', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ item_id: itemId, mode: 'update', html, title }),
    });
    const d = await r.json();
    if (itemId !== _summaryItemId) return;
    if (d && d.status === 'updated') {
      _setPubBtn(d.url || _blogUrl, d.blog);
      if (typeof loadHistory === 'function') loadHistory(true);
      return;
    }
    setLbl(d && d.code === 'not_configured' ? '연동 미설정' : '수정 실패', 'var(--error)');
    console.warn('[blog]', d);
  } catch (e) {
    if (itemId !== _summaryItemId) return;
    setLbl('수정 실패', 'var(--error)'); console.warn('[blog]', e);
  }
  setTimeout(() => { if (itemId === _summaryItemId) _setPubBtn(_blogUrl, _blogState); }, 2200);
}

/* 발행한 블로그 글을 지우고 '블로그 발행' 상태로 되돌린다(2026-10-19). */
async function _deleteBlogPost(btn) {
  if (!_summaryItemId || !_blogUrl) return;
  if (!await YS.askConfirm({ title: '블로그 글 삭제', message: '블로그에서 이 글을 삭제할까요? (공개된 글이 지워지고 되돌릴 수 없습니다)', ok: '삭제', danger: true })) return;
  const label = btn && btn.querySelector('.pub-label');
  const itemId = _summaryItemId;
  if (btn) btn.disabled = true;
  if (label) label.textContent = '삭제 중…';
  try {
    const d = await YS.apiDeleteBlog(itemId);
    if (itemId !== _summaryItemId) return;
    if (d && d.status === 'deleted') {
      _setPubBtn('');
      if (typeof loadHistory === 'function') loadHistory(true);
      return;
    }
    if (label) label.textContent = d && d.code === 'not_configured' ? '연동 미설정' : '삭제 실패';
    if (btn) btn.style.color = 'var(--error)';
    console.warn('[blog]', d);
  } catch (e) {
    if (itemId !== _summaryItemId) return;
    if (label) label.textContent = '삭제 실패';
    if (btn) btn.style.color = 'var(--error)';
    console.warn('[blog]', e);
  }
  setTimeout(() => { if (itemId === _summaryItemId) _setPubBtn(_blogUrl, _blogState); }, 2200);
}

async function publishSummaryToBlog(btn) {
  // 이미 발행된 글은 바로 열지 않고 '보기 / 수정' 중에서 고르게 한다.
  if (_blogUrl) {
    YS.openBlogMenu(btn, {
      url: _blogUrl, stale: !!_blogState.stale, changedAt: _blogState.changed_at || '',
      publishedAt: _blogState.published_at || '',
      contentChanged: !!_blogState.content_changed, outdatedRender: !!_blogState.outdated_render,
      onUpdate: () => _updateBlogPost(btn),
      onDelete: () => _deleteBlogPost(btn),
    });
    return;
  }
  if (!_summaryMd || !_summaryItemId) return;
  const label = btn && btn.querySelector('.pub-label');
  const setLbl = (t, color) => { if (label) label.textContent = t; if (btn) btn.style.color = color || ''; };
  if (!await YS.askConfirm({ title: '블로그 발행', message: '블로그스팟에 바로 발행할까요? (초안이 아니라 즉시 공개됩니다)', ok: '발행' })) return;
  const itemId = _summaryItemId, titleKo = _titleKo;
  const { html, title } = YS.mdToBloggerHtml(_summaryMd, { translatedTitle: titleKo, people: await YS.blogPeople(itemId) });
  const settle = () => setTimeout(() => { if (itemId === _summaryItemId) _setPubBtn(''); }, 2200);
  btn.disabled = true; setLbl('발행 중…');
  try {
    const d = await YS.apiPublishBlog(itemId, titleKo || title, html);
    if (itemId !== _summaryItemId) return;
    if (d && (d.status === 'ok' || d.status === 'exists')) {
      _setPubBtn(d.url, d.blog);
      if (typeof loadHistory === 'function') loadHistory(true);
    } else {
      setLbl(d && d.code === 'not_configured' ? '연동 미설정' : '발행 실패', 'var(--error)');
      console.warn('[blog]', d);
      settle();
    }
  } catch (e) {
    if (itemId !== _summaryItemId) return;
    setLbl('발행 실패', 'var(--error)'); console.warn('[blog]', e);
    settle();
  }
}

/* 내보내기 메뉴(2026-12-31) — HTML 파일·X 아티클 복사·X 표지를 한 버튼으로 묶었다. 진행·결과는 버튼 글자로 알린다. */
function openExportMenu(btn) {
  if (_xcPop) { _closeXCover(); return; }
  YS.openCardMenu(btn, [
    { label: 'HTML 파일로 저장', onClick: () => exportSummaryHtml(btn) },
    { label: 'X 아티클 본문 복사', onClick: () => copySummaryForX(btn) },
    { label: 'X 표지 이미지', onClick: () => openXCover(btn) },
  ]);
}

/* X 아티클용 복사(2026-12-14 사용자 지시) — 블로그 발행과 같은 본문을 X 아티클 편집기가 받는 서식으로 줄여
   클립보드에 싣는다(YS.mdToXArticle). 인명 한글 표기는 지금 화면의 인물 목록을 쓴다 — 서버를 다시 부르면
   클릭 직후의 복사 권한이 끊길 수 있다. */
async function copySummaryForX(btn) {
  if (!_summaryMd) return;
  const label = btn && btn.querySelector('.exp-label');
  const people = (document.getElementById('sum-panel-body') || {})._allPeople || [];
  const { html, text } = YS.mdToXArticle(_summaryMd, { translatedTitle: _titleKo, people });
  const ok = await YS.copyRich(html, text);
  if (!label) return;
  label.textContent = ok ? '복사됨' : '복사 실패';
  if (btn) btn.style.color = ok ? '' : 'var(--error)';
  setTimeout(() => { label.textContent = '내보내기'; if (btn) btn.style.color = ''; }, 1800);
}

/* X 아티클 표지 이미지(2026-12-14 사용자 지시 '썸네일로 쓸 이미지도 필요') — 영상 썸네일을 X가 권하는 5:2로 잘라 받는다.
   썸네일마다 얼굴·글자 위치가 달라 가운데만 자르면 잘리므로, 버튼 위 작은 창에서 미리보기를 보며 자르는 위치를
   위아래로 옮긴 뒤(슬라이더 또는 그림 끌기) 저장한다. 미리보기는 원본(?full=1)을 CSS로 잘라 보이고, 저장할 때만
   서버가 같은 위치(?y=)로 자른다(/x-cover/<글 번호>.jpg). */
let _xcPop = null;
function _closeXCover() { if (_xcPop) { _xcPop.remove(); _xcPop = null; } }
function openXCover(btn) {
  if (_xcPop) { _closeXCover(); return; }
  if (!_summaryItemId) return;
  const id = _summaryItemId;
  const pop = _xcPop = document.createElement('div');
  pop.className = 'xc-pop';
  pop.setAttribute('role', 'dialog');
  pop.setAttribute('aria-label', 'X 아티클 표지 이미지');
  pop.innerHTML = `
    <div class="xc-frame"><img alt="" draggable="false"><span class="xc-state">불러오는 중…</span></div>
    <div class="xc-row"><span>위</span><input type="range" min="0" max="100" value="50" aria-label="자르는 위치"><span>아래</span></div>
    <div class="xc-foot"><span class="xc-hint">그림을 위아래로 끌어 자를 위치를 고르세요</span>
      <button type="button" class="sum-action-btn xc-save" disabled>저장</button></div>`;
  document.body.appendChild(pop);
  const r = btn.getBoundingClientRect();
  pop.style.left = Math.max(12, Math.min(r.left, window.innerWidth - pop.offsetWidth - 12)) + 'px';
  pop.style.bottom = (window.innerHeight - r.top + 8) + 'px';
  const frame = pop.querySelector('.xc-frame'), img = pop.querySelector('img'), state = pop.querySelector('.xc-state');
  const range = pop.querySelector('input'), save = pop.querySelector('.xc-save'), hint = pop.querySelector('.xc-hint');
  const setY = (y) => { range.value = Math.round(Math.max(0, Math.min(100, y))); img.style.objectPosition = `50% ${range.value}%`; };
  img.onload = () => {
    state.remove(); save.disabled = false;
    hint.textContent = `${img.naturalWidth}×${Math.round(img.naturalWidth * 2 / 5)} · 그림을 위아래로 끌어 위치를 고르세요`;
  };
  img.onerror = () => { state.textContent = '이 영상의 썸네일을 찾지 못했습니다'; };
  img.src = `/x-cover/${id}.jpg?full=1`;
  range.addEventListener('input', () => setY(Number(range.value)));
  // 그림 끌기: 아래로 끌면 그림이 내려와 윗부분이 보인다(위치 값은 줄어든다)
  let drag = null;
  frame.addEventListener('pointerdown', (e) => { if (!img.naturalWidth) return; drag = { y0: e.clientY, v0: Number(range.value) }; frame.setPointerCapture(e.pointerId); });
  frame.addEventListener('pointermove', (e) => {
    if (!drag) return;
    const extra = frame.clientWidth * img.naturalHeight / img.naturalWidth - frame.clientHeight;   // 보이지 않는 세로 여분(px)
    if (extra > 0) setY(drag.v0 - (e.clientY - drag.y0) / extra * 100);
  });
  const endDrag = () => { drag = null; };
  frame.addEventListener('pointerup', endDrag);
  frame.addEventListener('pointercancel', endDrag);
  save.addEventListener('click', async () => {
    save.disabled = true; save.textContent = '받는 중…';
    try {
      const res = await fetch(`/x-cover/${id}.jpg?y=${range.value}`);
      if (!res.ok) throw new Error('받기 실패');
      const url = URL.createObjectURL(await res.blob());
      const a = document.createElement('a');
      a.href = url; a.download = `x-cover-${id}.jpg`;
      document.body.appendChild(a); a.click(); a.remove();
      setTimeout(() => URL.revokeObjectURL(url), 10_000);
      save.textContent = '저장됨';
      setTimeout(() => { if (_xcPop === pop) _closeXCover(); }, 900);
    } catch (e) {
      save.disabled = false; save.textContent = '다시 저장';
      hint.textContent = e.message || '받기 실패'; hint.style.color = 'var(--error)';
    }
  });
}
document.addEventListener('click', (e) => {
  if (_xcPop && !_xcPop.contains(e.target) && !e.target.closest('#sum-export-btn')) _closeXCover();
});
document.addEventListener('keydown', (e) => { if (e.key === 'Escape' && _xcPop) { e.stopPropagation(); _closeXCover(); } }, true);

function _setSummaryReadUI(isRead) {
  _summaryRead = !!isRead;
  const btn = document.getElementById('sum-read-btn');
  if (!btn) return;
  btn.classList.toggle('active', _summaryRead);
  btn.querySelector('.read-label').textContent = _summaryRead ? '읽음' : '읽음 처리';
  btn.title = _summaryRead ? '읽음 상태입니다. 클릭하면 안읽음으로 변경' : '읽음으로 표시';
  btn.disabled = false;
}

async function toggleSummaryRead(btn) {
  if (!_summaryItemId) return;
  const next = !_summaryRead, itemId = _summaryItemId, ctl = _openCtl;
  btn.disabled = true;
  try {
    const result = await YS.apiMarkRead(itemId, next);
    if (!result) throw new Error('상태 변경 실패');
    if (result.revision) _historyRevision = result.revision;
    const item = _historyItems.find(i => i.item_id === itemId);
    if (item) item.is_read = next;
    if (itemId === _summaryItemId) _setSummaryReadUI(next);
    applyHistoryFilter(true);
    // 다 읽었다는 표시이므로 목록으로 돌려보낸다. 안읽음으로 되돌리는 경우는
    // 계속 보려는 것이라 닫지 않는다(2026-09-20 사용자 지시). 그사이 새로 연 창은 닫지 않는다.
    if (next && ctl === _openCtl) closeSummaryModal();
  } catch (e) {
    YS.toast('읽음 상태를 바꾸지 못했습니다');
    if (itemId === _summaryItemId) btn.disabled = false;
  }
}
let _immersive = false;
const IMM_MIN_FIGS = 3;      // 캡처가 이보다 적은 글은 몰입형 기억이 있어도 일반형으로 연다
let _immAuto = false;        // 지금 글이 보기 상태 기억을 따르는가(캡처 IMM_MIN_FIGS장 이상)

/* ── 본문 글자크기 배율(−/+) — 일반/몰입 두 본문 공통, 소제목(h2·h3)도 따라가고 제목·표는 고정. 로컬 저장 ── */
const _READER_MIN = 0.8, _READER_MAX = 1.6, _READER_STEP = 0.08;
let _readerScale = parseFloat(localStorage.getItem('sumReaderScale')) || 1;
if (!(_readerScale >= _READER_MIN && _readerScale <= _READER_MAX)) _readerScale = 1;
function _applyReaderScale() {
  const panel = document.getElementById('sum-panel');
  if (panel) panel.style.setProperty('--reader-scale', _readerScale.toFixed(3));
}
function adjustReaderFs(dir) {
  const next = Math.min(_READER_MAX, Math.max(_READER_MIN, _readerScale + dir * _READER_STEP));
  _readerScale = Math.round(next * 1000) / 1000;
  localStorage.setItem('sumReaderScale', String(_readerScale));
  _applyReaderScale();
}


/* ── 본문 글꼴 선택 — 일반/몰입 공통, localStorage 기억 ── */
// 목록·글꼴 값은 공용 hermes-reader-fonts/fonts.js가 정본(2026-11-01 사용자 지시) — 공용 목록에 글꼴을 더하면
// 여기 고칠 것 없이 나타난다. 옛 저장값 'sans'는 Noto Sans KR이었다. 목록에 없는 값(지운 글꼴)은 기본값으로.
const _RF = window.HermesReaderFonts
  || {list: [], get: () => null, resolve: () => null, apply() {}, fillSelect() {}, ensureWeb() {}};
let _readerFont = _RF.resolve(localStorage.getItem('sumReaderFont'), {legacy: {sans: 'noto'}, fallback: 'noto'});
function _applyReaderFont() {
  _RF.apply(document.getElementById('sum-panel'), _readerFont);
  const sel = document.getElementById('sum-font-select');
  if (sel && !sel.options.length) _RF.fillSelect(sel);
  if (sel && sel.value !== _readerFont) sel.value = _readerFont;
}
function setReaderFont(key) {
  if (!_RF.get(key)) return;
  _readerFont = key;
  localStorage.setItem('sumReaderFont', key);
  _applyReaderFont();
}


/* 읽기 진행바: 활성 스크롤 컨테이너(일반=sum-panel-body, 몰입=imm-text) 기준 */
function _updateSumProgress(el) {
  YS.paintProgress(document.getElementById('sum-progress'), el);
}
function _onSumScroll() {
  if (this !== _sumScroller()) return;
  _updateSumProgress(this);
  YS.readPlace.track(this, _summaryItemId);
}
document.getElementById('sum-panel-body').addEventListener('scroll', _onSumScroll, { passive: true });
document.querySelector('#sum-immersive-body .imm-text').addEventListener('scroll', _onSumScroll, { passive: true });

let _openCtl = null;      // 지금 연 창의 요약·전사 요청 — 다른 영상을 열거나 닫으면 취소해 늦은 응답이 화면을 덮지 않는다
/* 열린 글 번호도 비운다 — 저장·읽음·증류·발행 응답은 '누를 때의 번호 === _summaryItemId'일 때만 화면을 고친다. */
function _newOpen() {
  if (_openCtl) _openCtl.abort();
  _summaryItemId = 0;
  _summaryMd = '';
  return _openCtl = new AbortController();
}

async function openSummaryModal(itemId, title) {
  const bodyEl   = document.getElementById('sum-panel-body');

  YS.readPlace.leave();
  const ctl = _newOpen();
  _summaryItemId = itemId;                              // 증류 설정 변경 대상
  _titleKo = '';
  _setPubBtn('');
  _setSummaryReadUI(false);
  _setSummaryVideoLinks('');
  _setDistillUI(null);                                   // 값 로드 전에는 기본 표시
  bodyEl.innerHTML    = '<p class="sum-loading">불러오는 중…</p>';
  document.getElementById('sum-panel-footer').hidden = true;
  openDialog('sum-overlay');
  _applyReaderScale();                                   // 저장된 글자크기 배율 반영
  _applyReaderFont();                                    // 저장된 본문 글꼴 반영
  _setImmersive(false);                                  // 항상 일반 보기로 시작
  document.getElementById('sum-immersive-btn').hidden = true;

  try {
    const [data] = await Promise.all([
      YS.apiSummaryContent(itemId, { signal: ctl.signal }),
      YS.ensureReaderAssets(),
      YS.ensureTermExclusions(),                           // 제외 용어를 렌더 전에 확보
    ]);
    if (ctl !== _openCtl) return;
    if (data.error) throw new Error(data.error);
    _summaryMd = data.content || '';
    YS.setSummaryNotes(itemId, data.notes);
    _titleKo   = data.title_ko || '';                      // 외국어 제목의 한국어 번역
    _setPubBtn(data.blog_url, data.blog);                               // 발행 여부에 따라 📤 / 🔗
    _setSummaryReadUI(data.is_read);
    _setDistillUI(data.distill);                           // 서버가 함께 준 증류 설정 반영
    _setSummaryVideoLinks(data.webpage_url);
    _renderNormal();
    bodyEl.scrollTop = 0;
    _updateSumProgress(bodyEl);
    // 캡처 이미지가 있을 때만 몰입형 버튼 노출
    const figs = bodyEl.querySelectorAll('.kf-strip figure').length;
    _immAuto = figs >= IMM_MIN_FIGS;
    document.getElementById('sum-immersive-btn').hidden = !figs;
    document.getElementById('sum-panel-footer').hidden = false;
    // 마지막으로 고른 보기 상태를 기억(기본 'immersive'). 버튼이 보이는 폭(>900px)에서만 자동 몰입(되돌리기 보장).
    // 캡처가 2장 이하면 기억과 상관없이 일반형으로 연다(2026-12-26 사용자 지시)
    const pref = localStorage.getItem('immViewMode') || 'immersive';
    if (_immAuto && window.innerWidth > 900 && pref === 'immersive') _setImmersive(true);
    YS.landSummary(_sumScroller(), itemId);                // 검색한 단어 또는 읽던 자리로
  } catch (e) {
    if (ctl !== _openCtl) return;                          // 다른 영상을 열었거나 닫았다
    _summaryMd = '';
    bodyEl.innerHTML = `<p class="sum-error">오류: ${e.message}</p>`;
  }
}

function toggleImmersive() {
  const place = YS.readPlace.get(_sumScroller());
  _setImmersive(!_immersive);
  YS.readPlace.restore(_sumScroller(), place);             // 보던 소제목·문단 그대로
  // 사용자 선택을 로컬에 기억 — 캡처가 적어 일반형으로 연 글에서 누른 것은 그 글에만 쓴다(다른 글의 기억을 바꾸지 않는다)
  if (_immAuto) localStorage.setItem('immViewMode', _immersive ? 'immersive' : 'normal');
}

/** 일반 ↔ 몰입형 전환. 몰입형은 좌측 이미지 갤러리 + 우측 텍스트(스트립 제거)로 재구성. */
function _setImmersive(on) {
  _immersive = on;
  const panel  = document.getElementById('sum-panel');
  const normal = document.getElementById('sum-panel-body');
  const imm    = document.getElementById('sum-immersive-body');
  const btn    = document.getElementById('sum-immersive-btn');
  panel.classList.toggle('immersive', on);
  normal.hidden = on;
  imm.hidden    = !on;
  btn.textContent = on ? '⊠ 일반 보기' : '⊟ 몰입형 읽기';
  if (!on) {
    if (_summaryMd) {
      if (_normalMd !== _summaryMd) _renderNormal();
      else { YS.attachSummaryNotes(normal, _summaryItemId); _attachSectionEditors(normal); }
      YS.markWords(normal, YS.itemSearch.words());
    }
    normal.scrollTop = 0;
    _updateSumProgress(normal);
    return;
  }

  const tmp = document.createElement('div');
  _parseSummary(tmp);
  const figs = [...tmp.querySelectorAll('.kf-strip figure')];   // 모든 캡처 수집(좌측으로)
  // 스트립 자리에 빈 표식을 남긴다 — 본문을 읽어 내려가면 그 자리의 첫 캡처로 갤러리를 따라 움직인다(_syncImmGallery)
  let figNo = 0;
  tmp.querySelectorAll('.kf-strip').forEach(s => {
    const n = s.querySelectorAll('figure').length;
    if (n) {
      const mark = document.createElement('div');
      mark.className = 'imm-kf-anchor';
      mark.dataset.fig = figNo;
      s.before(mark);
    }
    figNo += n;
    s.remove();
  });
  // 이미지가 모두 좌측으로 이동했으니 빈 '기타 자료 캡처' 부록 제목 제거
  [...tmp.querySelectorAll('h2')].forEach(h => {
    if (h.textContent.replace(/\s+/g, '').includes('기타자료캡처')) h.remove();
  });
  const gal = imm.querySelector('.imm-gallery');
  const txt = imm.querySelector('.imm-text');
  gal.innerHTML = figs.length
    ? `<div class="kf-strip">${figs.map(f => f.outerHTML).join('')}</div>`   // kf-strip 유지 → 라이트박스 동작
    : '<p class="imm-empty">캡처 이미지가 없습니다.</p>';
  txt.innerHTML = tmp.innerHTML;
  _dressSummary(txt);
  YS.markWords(txt, YS.itemSearch.words());
  gal.scrollTop = txt.scrollTop = 0;   // 위에서 시작하고, 읽던 자리로 옮기는 것은 부른 쪽이 한다
  _immMap = null;
  _paintImmCount();
  _updateSumProgress(txt);
}

/* 몰입형: 본문을 스크롤하면 왼쪽 갤러리가 읽는 자리의 캡처를 따라 움직인다(2026-12-20 사용자 지시).
   캡처 묶음 자리(.imm-kf-anchor)마다 '본문 위치 → 그 묶음 첫 캡처의 갤러리 위치' 짝을 만들고, 그 사이는 비례로 잇는다
   (한 섹션에 캡처가 여러 장이면 섹션을 읽는 동안 차례로 넘어간다). 첫 묶음 전은 맨 위, 본문 끝은 갤러리 끝.
   갤러리를 손으로 넘겨도 본문을 다시 스크롤하면 읽는 자리로 돌아온다. */
let _immMap = null, _galByHand = false;
/* 위치 짝과 캡처 위치를 재 둔다 — 글·갤러리의 크기가 달라졌을 때만(그림이 실리거나 창·글자 크기가 바뀜) 다시 잰다. */
function _measureImm(txt, gal) {
  const key = [txt.scrollHeight, txt.clientHeight, gal.scrollHeight, gal.clientHeight].join();
  if (_immMap && _immMap.key === key) return _immMap;
  const figs = [...gal.querySelectorAll('.kf-strip figure')];
  const galMax = gal.scrollHeight - gal.clientHeight, txtMax = txt.scrollHeight - txt.clientHeight;
  const tTop = txt.getBoundingClientRect().top - txt.scrollTop, gTop = gal.getBoundingClientRect().top - gal.scrollTop;
  const pad = parseFloat(getComputedStyle(gal).paddingTop) || 0;
  const tops = figs.map(f => f.getBoundingClientRect().top - gTop - pad);
  // (본문 위치, 갤러리 위치) 짝 — 둘 다 늘어나는 순서
  const pts = [[0, 0]];
  for (const m of txt.querySelectorAll('.imm-kf-anchor')) {
    const top = tops[Number(m.dataset.fig)];
    if (top === undefined) continue;
    const ty = m.getBoundingClientRect().top - tTop, gy = Math.min(galMax, Math.max(0, top));
    if (ty > pts[pts.length - 1][0] && gy >= pts[pts.length - 1][1]) pts.push([ty, gy]);
  }
  pts.push([Math.max(txtMax + txt.clientHeight * 0.35, pts[pts.length - 1][0] + 1), galMax]);
  return _immMap = { key, pts, tops, galMax };
}
function _syncImmGallery() {
  if (!_immersive) return;
  const imm = document.getElementById('sum-immersive-body');
  const txt = imm.querySelector('.imm-text'), gal = imm.querySelector('.imm-gallery');
  const { pts, tops, galMax } = _measureImm(txt, gal);
  if (!tops.length || galMax <= 0 || pts.length < 3) return;
  const reading = txt.scrollTop + txt.clientHeight * 0.35;          // 읽는 자리 = 본문 창 위에서 35%
  let i = 1;
  while (i < pts.length - 1 && reading > pts[i][0]) i++;
  const [x0, y0] = pts[i - 1], [x1, y1] = pts[i];
  const r = Math.min(1, Math.max(0, (reading - x0) / (x1 - x0)));
  gal.scrollTop = y0 + (y1 - y0) * r;
}
/* 갤러리 왼쪽 아래 '4 / 16' — 갤러리 창 위에서 40% 높이에 걸친 캡처 번호. 끝까지 내리면 마지막 번호. */
function _paintImmCount() {
  const imm = document.getElementById('sum-immersive-body'), gal = imm.querySelector('.imm-gallery');
  const { tops, galMax } = _measureImm(imm.querySelector('.imm-text'), gal);
  const badge = imm.querySelector('.imm-count');
  badge.hidden = tops.length < 2;
  if (badge.hidden) return;
  const line = gal.scrollTop + gal.clientHeight * 0.4;
  const at = gal.scrollTop > 0 && gal.scrollTop >= galMax - 2 ? tops.length : Math.max(1, tops.filter(t => t <= line).length);
  const text = `${at} / ${tops.length}`;
  if (badge.textContent !== text) badge.textContent = text;   // 같은 번호를 다시 쓰면 스크롤마다 배치를 다시 계산한다
}
// 스크롤 이벤트는 화면 프레임마다 한 번꼴이라 바로 계산한다
document.querySelector('#sum-immersive-body .imm-text').addEventListener('scroll', () => { _galByHand = false; _syncImmGallery(); }, { passive: true });
{
  const gal = document.querySelector('#sum-immersive-body .imm-gallery');
  gal.addEventListener('scroll', _paintImmCount, { passive: true });
  ['wheel', 'pointerdown', 'touchstart'].forEach(ev => gal.addEventListener(ev, () => { _galByHand = true; }, { passive: true }));
  // 그림이 실리면 높이가 달라진다 — 손으로 넘기는 중이 아니면 읽는 자리에 다시 맞춘다(읽던 자리로 열 때)
  gal.addEventListener('load', () => { if (!_galByHand) _syncImmGallery(); _paintImmCount(); }, true);
}


function closeSummaryModal() {
  YS.readPlace.leave();
  _newOpen();                                            // 받는 중이던 요약은 버린다
  closeDialog('sum-overlay');
  _setImmersive(false);                                  // 다음 열림을 위해 초기화
}

function handleSumOverlayClick(e) {
  if (e.target === document.getElementById('sum-overlay')) closeSummaryModal();
}

/* 전사 원문 보기 */
async function openTranscriptModal(itemId, title) {
  const titleEl  = document.getElementById('trans-panel-title');
  const bodyEl   = document.getElementById('trans-panel-body');

  const ctl = _newOpen();
  titleEl.textContent = title;
  bodyEl.textContent  = '불러오는 중…';
  openDialog('trans-overlay');

  try {
    const res  = await fetch('/history/text', {
      method:  'POST',
      headers: { 'Content-Type': 'application/json' },
      body:    JSON.stringify({ item_id: itemId }),
      signal:  ctl.signal,
    });
    const data = await res.json();
    if (ctl !== _openCtl) return;
    if (data.error) throw new Error(data.error);
    YS.showTranscript(bodyEl, data.text || '(내용 없음)');
  } catch (e) {
    if (ctl !== _openCtl) return;
    bodyEl.textContent = '오류: ' + e.message;
  }
}

function closeTranscriptModal() {
  _newOpen();
  closeDialog('trans-overlay');
}

function handleTransOverlayClick(e) {
  if (e.target === document.getElementById('trans-overlay')) closeTranscriptModal();
}

/* 요약을 HTML 파일 하나로 내보내기(2026-11-17) — 아는 사람에게 보내는 용도. 만들기는 공용 YS.exportSummaryFile. */
async function exportSummaryHtml(btn) {
  if (!_summaryMd) return;
  const label = btn && btn.querySelector('.exp-label');
  if (btn) btn.disabled = true;
  if (label) label.textContent = '만드는 중…';
  let done = '';
  try {
    const r = await YS.exportSummaryFile({ md: _summaryMd, titleKo: _titleKo, webpageUrl: (document.getElementById('sum-youtube-link') || {}).hidden ? '' : (document.getElementById('sum-youtube-link') || {}).href });
    done = r === 'shared' ? '보냈습니다' : r === 'downloaded' ? '저장했습니다' : '';
  } catch (e) {
    console.warn('[export]', e);
    done = '만들기 실패';
  }
  if (btn) btn.disabled = false;
  if (label) {
    label.textContent = done || '내보내기';
    if (done) setTimeout(() => { label.textContent = '내보내기'; }, 2200);
  }
}
