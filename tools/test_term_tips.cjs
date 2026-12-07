// NODE_PATH=<node_modules with playwright> node tools/test_term_tips.cjs
// 요약 팝업 용어 툴팁(termNotesToTips) — 화면은 툴팁, 블로그 발행·HTML 파일은 기존 각주 묶음 유지.
// 격리된 브라우저 픽스처: 운영 API·사용자 데이터에 쓰지 않는다(/terms/excluded는 가로챈다).
const { chromium } = require('playwright');
const path = require('path');
const assert = require('node:assert/strict');
const base = path.resolve(__dirname, '..');
(async () => {
  const browser = await chromium.launch({headless: true, ...(process.env.PW_CHANNEL ? {channel: process.env.PW_CHANNEL} : {})});
  try {
    const page = await browser.newPage({viewport: {width: 1100, height: 800}});
    const calls = [];
    await page.route('http://reader.test/**', async route => {
      const req = route.request();
      if (req.url().endsWith('/terms/excluded')) {
        calls.push([req.method(), req.postDataJSON()]);
        return route.fulfill({json: {ok: true, terms: [], senses: {}, shared: [], keep: []}});
      }
      return route.fulfill({contentType: 'text/html', body: '<html><head></head><body><main class="sum-md" id="reader"></main></body></html>'});
    });
    await page.goto('http://reader.test/');
    await page.addScriptTag({path: path.join(base, 'static/vendor/marked.min.js')});
    await page.addScriptTag({path: path.join(base, 'static/js/common.js')});
    const shown = await page.evaluate(() => {
      window.sample = '# 테스트\n\n## 3. 핵심 내용\n\n### 전력 [00:01]\n\nERCOT\\*가 경보를 냈고 **비추력(specific impulse)**\\* 이야기도 나왔다.\n\n'
        + '<div class="term-notes"><p class="term-note">* <strong>ERCOT (Electric Reliability Council of Texas)</strong> — 텍사스 전력망 운영 기관</p>'
        + '<p class="term-note">* <strong>specific impulse</strong> — 로켓 엔진 연비 지표</p></div>\n\n### 다음 [01:00]\n\n낯선말\\* 하나.\n\n'
        + '<div class="term-notes"><p class="term-note">* <strong>엉뚱한 제목</strong> — 순서로 짝짓는 각주</p></div>';
      const root = document.querySelector('#reader');
      root.innerHTML = YS.renderMarkdown(sample);
      YS.stripSummaryPopupChrome(root);
      YS.setupStickySummarySections(root);
      YS.termNotesToTips(root);
      return {tips: [...root.querySelectorAll('.term-tip')].map(t => [t.textContent, t.dataset.name, t.dataset.full || '', t.dataset.sense]),
        notes: root.querySelectorAll('.term-notes, p.term-note').length, marks: root.querySelectorAll('sup.term-mark').length,
        text: root.querySelector('p').textContent};
    });
    assert.deepEqual(shown.tips, [
      ['ERCOT', 'ERCOT', 'Electric Reliability Council of Texas', '텍사스 전력망 운영 기관'],
      ['specific impulse', 'specific impulse', '', '로켓 엔진 연비 지표'],
      ['낯선말', '엉뚱한 제목', '', '순서로 짝짓는 각주'],
    ]);
    assert.equal(shown.notes, 0);       // 각주 행·묶음은 화면에서 걷힌다
    assert.equal(shown.marks, 0);       // 별표도 걷힌다
    assert.equal(shown.text, 'ERCOT가 경보를 냈고 비추력(specific impulse) 이야기도 나왔다.');
    await page.locator('.term-tip').first().click();
    const pop = page.locator('#ys-term-tip.show');
    await pop.waitFor();
    assert.equal(await pop.locator('.tt-name').textContent(), 'ERCOT Electric Reliability Council of Texas');
    assert.equal(await pop.locator('.tt-def').textContent(), '텍사스 전력망 운영 기관');
    await page.screenshot({path: '/tmp/yt-term-tip.png'});
    await pop.getByRole('button', {name: '✕ 각주 제외'}).click();
    await pop.locator('.tt-done').waitFor();
    assert.deepEqual(calls[0], ['POST', {term: 'ERCOT', sense: '텍사스 전력망 운영 기관'}]);
    assert.equal(await page.locator('#reader .term-tip').count(), 2);
    await pop.getByRole('button', {name: '되돌리기'}).click();
    await page.locator('#ys-term-tip.show').waitFor({state: 'detached'}).catch(() => {});
    await page.waitForFunction(() => document.querySelectorAll('#reader .term-tip').length === 3);
    assert.equal(calls[1][0], 'DELETE');
    assert.equal(await page.locator('#reader .term-tip').count(), 3);
    assert.equal(await page.locator('#reader .term-tip').first().textContent(), 'ERCOT');
    // 내보내기는 기존 각주 묶음 그대로
    const out = await page.evaluate(async () => {
      const box = document.createElement('div'); box.innerHTML = YS.mdToBloggerHtml(sample).html;
      const file = await YS.buildSummaryHtmlFile({md: sample});
      const f = document.createElement('div'); f.innerHTML = file.html;
      return {blogNotes: box.querySelectorAll('p.term-note').length, blogTips: box.querySelectorAll('.term-tip').length,
        blogMarks: box.querySelectorAll('sup.term-mark').length,
        fileNotes: f.querySelectorAll('p.term-note').length, fileTips: f.querySelectorAll('.term-tip').length};
    });
    assert.deepEqual(out, {blogNotes: 3, blogTips: 0, blogMarks: 3, fileNotes: 3, fileTips: 0});
    await page.setViewportSize({width: 390, height: 844});
    await page.locator('.term-tip').nth(1).click();
    const box = await page.locator('#ys-term-tip.show').boundingBox();
    assert.ok(box.x >= 0 && box.x + box.width <= 390, JSON.stringify(box));
    console.log('PASS: tips replace notes on screen, popup, exclude/undo, blog/file keep notes, mobile fit');
  } finally { await browser.close(); }
})().catch(e => {console.error(e); process.exitCode = 1;});
