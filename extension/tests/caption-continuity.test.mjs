import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import { after, test } from "node:test";
import { chromium } from "playwright";

let browser;
after(async () => { await browser?.close(); });

async function fixture(t) {
  browser ??= await chromium.launch({ headless: true, channel: "chromium" });
  const context = await browser.newContext({ viewport: { width: 1000, height: 600 }, reducedMotion: "reduce" });
  t.after(() => context.close());
  const page = await context.newPage();
  await page.route("https://captions.invalid/**", route => route.fulfill({
    contentType: "text/html", body: `<!doctype html><style>
      #player { position: relative; width: 960px; height: 540px; }
      #ytp-caption-window-container { position: absolute; bottom: 80px; width: 100%; font: 24px/37px Arial; }
    </style><div id="player" class="html5-video-player"><video></video>
      <div id="ytp-caption-window-container"></div></div>`
  }));
  await page.goto("https://captions.invalid/watch?v=LfxE2ETest1");
  await page.evaluate(() => {
    window.renderNative = texts => {
      const group = document.createElement("div"); group.className = "caption-window";
      for (const text of texts) {
        const row = document.createElement("div"); row.className = "caption-visual-line";
        const segment = document.createElement("span"); segment.className = "ytp-caption-segment"; segment.textContent = text;
        row.append(segment); group.append(row);
      }
      document.querySelector("#ytp-caption-window-container").replaceChildren(group);
      document.querySelector("video").dispatchEvent(new Event("timeupdate", { bubbles: true }));
    };
    window.releaseHintReply = null;
    window.holdHintReply = false;
    (window.chrome ??= {}).runtime = {
      id: "fixture-extension",
      sendMessage(message) {
        if (message.type === "local-preferences") return Promise.resolve({ ok: true, commonWordCutoff: 1500, hidden: [] });
        if (message.type !== "caption-hints") return Promise.resolve({ ok: true });
        const added = message.payload.currentSnapshot.captions.flatMap(group => group.segments).filter(segment => segment.append);
        const terms = [["silver", "银色"], ["lantern", "灯笼"], ["violet", "紫色"]];
        const hints = terms.flatMap(([word, chineseGloss], index) => {
          const segment = added.find(item => item.text.includes(word));
          if (!segment) return [];
          const startOffset = segment.text.indexOf(word);
          return [{ startKey: segment.key, endKey: segment.key, lexiconEntryId: String(index + 1), frequencyRank: null,
            startOffset, endOffset: startOffset + word.length, chineseGloss }];
        });
        const success = { ok: true, body: { processedKeys: added.map(segment => segment.key), lexiconVersion: 1, hints } };
        if (!window.holdHintReply) return Promise.resolve(success);
        return new Promise(resolve => {
          window.releaseHintReply = reason => {
            window.releaseHintReply = null;
            resolve(reason ? { ok: false, reason } : success);
          };
        });
      }
    };
  });
  await page.evaluate(await readFile(new URL("../dist/content.js", import.meta.url), "utf8"));
  const host = page.locator("#lexiflow-caption-overlay");
  const state = value => page.waitForFunction(value =>
    document.querySelector("#lexiflow-caption-overlay")?.dataset.lexiflowState === value, value, { timeout: 5000 });
  const cue = (...rows) => page.evaluate(rows => window.renderNative(rows), rows);
  return { page, host, state, cue };
}

test("normal lookup and recoverable failures do not add a service notice under English subtitles", async t => {
  const { page, host, state, cue } = await fixture(t);
  await page.evaluate(() => { window.holdHintReply = true; });
  const held = () => page.waitForFunction(() => !!window.releaseHintReply, undefined, { timeout: 5000 });
  const release = reason => page.evaluate(reason => window.releaseHintReply(reason), reason);
  const painting = () => host.evaluate(node => {
    const line = node.shadowRoot.querySelector(".line");
    return { english: line.lastElementChild.textContent.trim(), bottom: line.getBoundingClientRect().bottom,
      notice: node.shadowRoot.querySelector(".service-status")?.textContent ?? "" };
  });
  await cue("Plain words");
  await held();
  const first = await painting();
  await release();
  await state("no-pending");
  const normal = await painting();

  await cue("More plain words");
  await held();
  const retry = await painting();
  await release("runtime-initializing");
  await state("fallback");
  const initializing = await painting();

  await cue("More plain words today");
  await held();
  await release("backend_unavailable");
  await state("fallback");
  const unavailable = await painting();

  await cue("More plain words today still");
  await held();
  await release("backend_unavailable");
  await state("fallback");
  const stillUnavailable = await painting();

  await cue("More plain words today still apply");
  await held();
  await release();
  await state("no-pending");
  const recovered = await painting();

  for (const [frame, english] of [[first, "Plain words"], [normal, "Plain words"], [retry, "More plain words"],
    [initializing, "More plain words"], [unavailable, "More plain words today"],
    [stillUnavailable, "More plain words today still"], [recovered, "More plain words today still apply"]]) {
    assert.equal(frame.english, english);
    assert.equal(frame.bottom, first.bottom);
    assert.equal(frame.notice, "", english);
  }
});

test("an annotated merged row rolls up intact, leaving new text in the current row", async t => {
  const { page, host, state, cue } = await fixture(t);
  const rows = host.locator(".line > .caption-row:not([data-history])");
  const readRows = () => rows.evaluateAll(items => items.map(row => row.textContent.trim()));
  await cue("First line");
  await state("no-pending");
  await cue("silver", "lantern");
  await state("ready");
  assert.deepEqual(await readRows(), ["silver(银色) lantern(灯笼)"]);
  await page.emulateMedia({ reducedMotion: "no-preference" });
  const frames = await rows.first().evaluate(async row => {
    window.previousCaptionRow = row;
    window.holdHintReply = true;
    const top = row.getBoundingClientRect().top;
    window.renderNative(["silver", "lantern", "violet"]);
    const frames = [];
    for (let i = 0; i < 6; i++) {
      await new Promise(requestAnimationFrame);
      frames.push({ text: row.textContent.trim(),
        active: row.parentElement?.className === "line" });
    }
    return { top, frames };
  });
  assert.ok(frames.frames.every(frame => frame.active && frame.text === "silver(银色) lantern(灯笼)"));
  await page.waitForFunction(top => window.previousCaptionRow.getBoundingClientRect().top < top - 25, frames.top, { timeout: 5000 });
  await page.waitForFunction(() => !!window.releaseHintReply, undefined, { timeout: 5000 });
  const pending = await readRows();
  await page.evaluate(() => window.releaseHintReply());
  await state("ready");
  assert.deepEqual(pending, ["silver(银色) lantern(灯笼)", "violet"]);
  assert.deepEqual(await readRows(), ["silver(银色) lantern(灯笼)", "violet(紫色)"]);
  assert.equal(await rows.first().evaluate(row => row === window.previousCaptionRow), true);
  assert.match(await host.locator(".line").textContent(), /silver\(银色\) lantern\(灯笼\) violet\(紫色\)$/u);

  await cue("lantern", "violet");
  assert.deepEqual(await readRows(), ["silver(银色) lantern(灯笼)", "violet(紫色)"]);

  await page.evaluate(() => {
    document.querySelector("#player").style.width = "170px";
    window.dispatchEvent(new Event("resize"));
  });
  await page.waitForFunction(() => !document.querySelector("#lexiflow-caption-overlay").shadowRoot.querySelector(".line").textContent.includes("silver"),
    undefined, { timeout: 5000 });
  assert.deepEqual(await readRows(), ["lantern(灯笼)", "violet(紫色)"]);
  await page.evaluate(() => document.querySelector("video").dispatchEvent(new Event("seeking", { bubbles: true })));
  await state("idle");
  assert.deepEqual(await readRows(), []);
});
