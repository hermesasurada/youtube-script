// 실제 PC·폰 화면에서 늦게 온 응답·이어 읽기·캡처 번호를 확인한다. tests/test_browser_ui.py가 시험용 서버를 띄우고 부른다.
// BASE=http://127.0.0.1:<port> NODE_PATH=<playwright가 있는 node_modules> PW_CHANNEL=chrome node tools/test_late_responses.cjs
// 정적 파일만 서버에서 받고 API는 모두 여기서 답한다.
const { chromium } = require('playwright');
const assert = require('node:assert/strict');
const BASE = process.env.BASE;
const FIG = '<div class="kf-strip"><figure><img src="/sframe/x.jpg" width="640" height="360"></figure></div>\n\n';
const md = (name, sections, figs = 0) => `# ${name}\n\n## 메타정보\n\n| 항목 | 내용 |\n|---|---|\n| 업로더 | 채널 |\n\n## 핵심 내용\n\n`
  + Array.from({ length: sections }, (_, i) => `### ${name} 소제목 ${i + 1}\n\n` + FIG.repeat(figs)
    + `${name} 본문 문장입니다. `.repeat(20) + '\n\n' + `${name} 둘째 문단입니다. `.repeat(20)).join('\n\n');
const DOCS = { 1: md('Alpha', 4), 2: md('Beta', 10), 3: md('Gamma', 6, 3) };
const NAME = { 1: 'Alpha', 2: 'Beta', 3: 'Gamma' };

async function open(browser, path, viewport) {
  const page = await browser.newPage({ viewport });
  page.setDefaultTimeout(5000);
  const errors = [], held = [];
  page.on('pageerror', e => errors.push(String(e)));
  await page.route('**/*', async route => {
    const url = new URL(route.request().url()), p = url.pathname;
    if (url.origin !== BASE) return route.abort();
    if (p === path || p.startsWith('/static/') || p.startsWith('/reader-fonts/')) return route.continue();
    if (p.startsWith('/sframe/')) return route.fulfill({ contentType: 'image/svg+xml', body: '<svg xmlns="http://www.w3.org/2000/svg" width="640" height="360"/>' });
    const body = route.request().method() === 'GET' ? {} : route.request().postDataJSON() || {};
    if (p === '/history') return route.fulfill({ json: { revision: 'r', items: [1, 2, 3].map(id => ({
      item_id: id, title: NAME[id], title_ko: `${NAME[id]} 번역`, uploader: '채널', date: '2026-12-31', is_read: false, has_summary: true, distill: false })) } });
    if (p === '/summary/content') return route.fulfill({ json: { content: DOCS[body.item_id], title_ko: `${NAME[body.item_id]} 번역`,
      is_read: false, notes: {}, people: [], distill: { override: null, channel: false, effective: false }, blog_url: '', webpage_url: '' } });
    const late = { '/summary/section': { content: DOCS[1].replace('Alpha 소제목 1', 'Alpha 고친 소제목') },
      '/history/mark_read': { ok: true, revision: 'r2' }, '/history/distill': { override: true, channel: false, effective: true } }[p];
    if (late) { held.push(() => route.fulfill({ json: late })); return; }
    if (p === '/queue/items') return route.fulfill({ json: { waiting: [], recent: [], hold: null } });
    return route.fulfill({ json: ['/queue/off-feed', '/queue/inbox'].includes(p) ? { items: [] } : {} });
  });
  await page.goto(BASE + path);
  await page.waitForFunction(() => (typeof ALL !== 'undefined' ? ALL : _historyItems).length === 3);
  const release = async () => { assert.equal(held.length, 1, '붙잡은 요청'); await held.shift()(); await page.waitForTimeout(150); };
  return { page, release, errors };
}

async function check(browser, ui, failed) {
  const step = async (name, run) => {          // 항목마다 새 화면에서 — 하나가 실패해도 나머지를 본다
    const { page, release, errors } = await open(browser, ui.path, ui.viewport);
    const show = async id => {
      await page.evaluate(([fn, id]) => { window[fn](id, ''); }, [ui.open, id]);
      await page.locator(`${ui.body} h3`, { hasText: NAME[id] }).first().waitFor({ state: 'attached' });
    };
    const close = () => page.evaluate(fn => { window[fn](); }, ui.close);
    const shown = () => page.evaluate(([body, box]) => ({ id: _summaryItemId, h3: document.querySelectorAll(`${body} h3`).length,
      alpha: document.querySelector(body).textContent.includes('Alpha'), md: _summaryMd.includes('Alpha'),
      open: document.querySelector(box).matches('.open, .sum-overlay:not([hidden])') }), [ui.body, ui.box]);
    const beta = { id: 2, h3: 10, alpha: false, md: false, open: true };
    const editAlpha = async () => {
      await show(1);
      await page.locator('.sec-edit-btn').first().click();
      await page.locator('.sec-edit-box textarea').fill('### Alpha 고친 소제목\n\n본문');
      await page.locator('.sec-edit-box button', { hasText: '저장' }).click();
    };
    try { await run({ page, release, show, close, shown, beta, editAlpha }); assert.deepEqual(errors, []); }
    catch (e) { failed.push(`${ui.path} ${name}: ${e.message}`); }
    finally { await page.close(); }
  };

  // 구간 저장 응답이 다른 영상을 연 뒤에 온다
  await step('구간 저장', async ({ page, release, show, close, shown, beta, editAlpha }) => {
    await editAlpha(); await close(); await show(2); await release();
    assert.deepEqual(await shown(), beta);
    await close();
  });
  // 닫은 뒤 큐를 열었을 때도 큐 화면을 덮지 않는다
  await step('큐', async ({ page, release, show, close, shown, beta, editAlpha }) => {
    await editAlpha(); await close();
    await page.evaluate(fn => { window[fn](); }, ui.queue);
    await release();
    assert.equal(await page.evaluate(s => document.querySelector(s).textContent.includes('고친 소제목'), ui.queueBody), false);
    await page.evaluate(fn => { window[fn](); }, ui.queueClose);
  });
  // 그 영상을 그대로 보고 있으면 고친 내용이 바로 보인다
  await step('같은 영상 저장', async ({ page, release, show, close, shown, beta, editAlpha }) => {
    await editAlpha(); await release();
    assert.ok(await page.locator(`${ui.body} h3`, { hasText: 'Alpha 고친 소제목' }).first().isVisible());
    await close();
  });
  await step('읽음', async ({ page, release, show, close, shown, beta, editAlpha }) => {
    await show(1); await page.locator(ui.read).click(); await close(); await show(2); await release();
    assert.deepEqual(await shown(), beta);
    assert.equal((await page.locator(ui.read).innerText()).trim(), '읽음 처리');
    assert.equal(await page.locator(ui.read).isDisabled(), false);
    assert.deepEqual(await page.evaluate(() => (typeof ALL !== 'undefined' ? ALL : _historyItems).map(i => i.is_read)), [true, false, false]);
    await close();
  });
  await step('증류', async ({ page, release, show, close, shown, beta, editAlpha }) => {
    await show(1); await page.locator(ui.distill).click(); await close(); await show(2); await release();
    assert.match(await page.locator(ui.distill).innerText(), /↪ 제외/);
    assert.equal(await page.evaluate(() => (typeof ALL !== 'undefined' ? ALL : _historyItems).find(i => i.item_id === 1).distill), true);
    await close();
  });
  // 이어 읽기 — 여러 번 다시 열어도 같은 자리
  await step('이어 읽기', async ({ page, release, show, close, shown, beta, editAlpha }) => {
    const top = () => page.evaluate(s => document.querySelector(s).scrollTop, ui.body);
    await show(2);
    await page.evaluate(s => { document.querySelector(s).scrollTop = 1500; }, ui.body);
    await page.waitForTimeout(600); await close(); await page.waitForTimeout(400);
    const tops = [];
    for (let i = 0; i < 4; i++) { await show(2); await page.waitForTimeout(600); tops.push(await top()); await close(); await page.waitForTimeout(400); }   // 바로 다시 열면 스크롤 이벤트가 생기지 않는다
    assert.ok(tops[0] > 1000 && Math.max(...tops) - Math.min(...tops) <= 1, String(tops));
  });
  // 캡처 번호는 달라질 때만 다시 쓴다
  if (ui.immersive) await step('캡처 번호', async ({ page, release, show, close, shown, beta, editAlpha }) => {
    await show(3); await page.waitForTimeout(300);
    const r = await page.evaluate(async () => {
      const badge = document.querySelector('.imm-count'), txt = _sumScroller(), seen = [];
      new MutationObserver(() => seen.push(badge.textContent)).observe(badge, { childList: true, characterData: true, subtree: true });
      for (let y = 0; y < 1500; y += 15) { txt.scrollTop = y; await new Promise(requestAnimationFrame); }
      await new Promise(r => setTimeout(r, 100));
      return { imm: _immersive, seen };
    });
    assert.ok(r.imm && r.seen.length > 1, JSON.stringify(r));
    assert.ok(r.seen.every((t, i) => !i || t !== r.seen[i - 1]), `같은 번호를 다시 씀: ${r.seen}`);
  });
}

(async () => {
  const browser = await chromium.launch({headless: true, ...(process.env.PW_CHANNEL ? {channel: process.env.PW_CHANNEL} : {})});
  const failed = [];
  try {
    await Promise.all([
      { path: '/', viewport: { width: 1200, height: 800 }, open: 'openSummaryModal', close: 'closeSummaryModal', box: '#sum-overlay', body: '#sum-panel-body',
        read: '#sum-read-btn', distill: '#sum-distill-ctrl', queue: 'openQueueModal', queueClose: 'closeQueueModal', queueBody: '#queue-modal-body', immersive: true },
      { path: '/m', viewport: { width: 375, height: 740 }, open: 'openSummary', close: 'closeModal', box: '#modal', body: '#modal-body',
        read: '#summary-read-btn', distill: '#distill-ctrl', queue: 'openQueueM', queueClose: 'closeModal', queueBody: '#modal-body' },
    ].map(ui => check(browser, ui, failed)));
  } finally { await browser.close(); }
  if (failed.length) throw new Error(failed.join('\n\n'));
  console.log('PASS: late section/read/distill responses, resume position, capture counter');
})().catch(e => { console.error(e); process.exitCode = 1; });
