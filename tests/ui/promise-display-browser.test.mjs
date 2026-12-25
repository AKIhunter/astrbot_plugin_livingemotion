/* Synthetic bridge only; checks countdown, sent time and bucket rendering. */
import assert from "node:assert/strict";
import { createRequire } from "node:module";
import { mkdir, writeFile } from "node:fs/promises";
import os from "node:os";
import path from "node:path";
import { startServer } from "./server.mjs";
const { chromium } = createRequire(import.meta.url)(process.env.PLAYWRIGHT_MODULE || "playwright");
const evidenceDir = process.env.UI_EVIDENCE_DIR || path.join(os.tmpdir(), "le-promise-display-ui");
await mkdir(evidenceDir, { recursive: true });
const { server, url } = await startServer();
const browser = await chromium.launch({ headless: true, executablePath: process.env.CHROME_EXECUTABLE });
const report = { success: false, cases: [], errors: [] };
const baseNow = 1795000000;
const timezone = "Asia/Shanghai";
const expected = value => new Intl.DateTimeFormat("zh-CN", {
  year: "numeric", month: "2-digit", day: "2-digit", hour: "2-digit",
  minute: "2-digit", second: "2-digit", hour12: false, timeZone: timezone,
}).format(new Date(value * 1000));
try {
  for (const width of [1280, 390]) {
    const page = await browser.newPage({ viewport: { width, height: 1000 }, reducedMotion: "reduce" });
    page.on("pageerror", error => report.errors.push(error.message));
    await page.clock.install({ time: new Date(baseNow * 1000) });
    await page.goto(`${url}?scenario=native-dto`);
    await page.locator("#content[aria-busy=false]").waitFor();
    const initialWidth = await page.evaluate(() => document.documentElement.scrollWidth);
    await page.evaluate(base => {
      const bridge = window.AstrBotPluginView, get = bridge.apiGet;
      const target = window.__fixture.state.action_target.context_id;
      window.__promiseDisplay = { reads: 0 };
      const items = [
        { promise_id: "soon", status: "scheduled", description: "提醒给花浇水",
          bucket_label: "5 分钟后", created_at: base - 100, due_at: base + 125,
          original_due_at: base + 125, target_id: "10001", target_label: "QQ号", can_cancel: true },
        { promise_id: "held", status: "waiting", description: "等待核对结果",
          reason: "result_unknown", bucket_label: "等待核对", created_at: base - 200,
          due_at: base - 50, original_due_at: base - 20, eta_seconds: null, sent_at: null,
          target_id: "10001", target_label: "QQ号", can_cancel: true },
        { promise_id: "done", status: "sent", description: "已经发出的约定",
          bucket_label: "马上", created_at: base - 300, due_at: base - 100,
          original_due_at: base - 100, sent_at: base - 90, eta_seconds: 0,
          target_id: "10001", target_label: "QQ号" },
        { promise_id: "unknown-time", status: "scheduled", description: "时间缺失的约定",
          bucket_label: "稍后", created_at: "bad-value", due_at: null, original_due_at: null,
          eta_seconds: null, target_id: "10001", target_label: "QQ号" },
        { promise_id: "retrying", status: "scheduled", description: "被拒后自动重排的图片",
          reason: "content_rejected", bucket_label: "自动重试", created_at: base - 150,
          due_at: base + 60, original_due_at: base + 60, eta_seconds: 60,
          retry_count: 1, prompt_retry_count: 2, retry_limit: 5,
          target_id: "10001", target_label: "QQ号", can_cancel: true },
        { promise_id: "exhausted", status: "waiting", description: "重试用尽的图片",
          reason: "retry_exhausted", bucket_label: "等待调整", created_at: base - 140,
          due_at: base - 10, original_due_at: base + 10, eta_seconds: null, sent_at: null,
          retry_count: 5, prompt_retry_count: 0, retry_limit: 5,
          waiting_deadline: base + 3600, target_id: "10001", target_label: "QQ号", can_cancel: true },
      ];
      const payload = () => ({
        enabled: true, total: items.length,
        items: items.map(item => ({
          ...structuredClone(item),
          eta_seconds: item.status === "scheduled" && Number.isFinite(item.due_at)
            ? Math.max(0, item.due_at - Math.floor(Date.now() / 1000))
            : item.eta_seconds ?? null,
        })),
      });
      bridge.apiGet = async (path, params) => {
        const result = await get(path, params);
        if (path === "console/records" && params.kind === "behavior") {
          window.__promiseDisplay.reads++;
          return { api_version: 1, items: [], total: 0, page: 1, page_size: 10, promises: payload() };
        }
        if (path === "console/state") {
          const value = result.data || result;
          value.behavior.promises = payload();
        }
        return result;
      };
      bridge.apiPost = async (...args) => { throw Error(`Unexpected write ${args[0]}`); };
    }, baseNow);
    await page.locator("[data-section=behavior]").click();
    const cards = page.locator(".promise-card");
    await cards.first().waitFor();
    assert.equal(await cards.count(), 6);
    const soon = page.locator('[data-promise-id="soon"]');
    assert.equal(await soon.locator(".promise-bucket").textContent(), "档位 5 分钟后");
    assert.equal(await soon.locator(".promise-created").textContent(), `创建 ${expected(baseNow - 100)}`);
    assert.equal(await soon.locator(".promise-at").textContent(), expected(baseNow + 125));
    assert.equal(await soon.locator(".promise-eta").textContent(), "还剩 2 分 5 秒");
    // 渲染锚点带有毫秒偏移，跨过 1 秒边界后才会显示下一档。
    await page.clock.runFor(2000);
    assert.equal(await soon.locator(".promise-eta").textContent(), "还剩 2 分 4 秒");
    await page.clock.runFor(125000);
    assert.equal(await soon.locator(".promise-eta").textContent(), "即将发送");
    const held = page.locator('[data-promise-id="held"]');
    assert.equal(await held.locator(".promise-bucket").textContent(), "档位 等待核对");
    assert.equal(await held.locator(".promise-eta-unknown").textContent(), "时间未知");
    assert.equal(await held.locator(".error-text").count(), 0);
    const retrying = page.locator('.promise-card[data-promise-id="retrying"]');
    assert((await retrying.innerText()).includes("自动重排中"));
    assert.equal(await retrying.locator(".promise-bucket").textContent(), "档位 自动重试");
    assert((await retrying.locator(".promise-reason").innerText()).includes("正在后台自动重新生成提示词重试"));
    assert((await retrying.innerText()).includes("自动重排 1 / 5 次 · 本轮改词 2 次"));
    const exhausted = page.locator('.promise-card[data-promise-id="exhausted"]');
    assert((await exhausted.innerText()).includes("等待调整需求"));
    assert.equal(await exhausted.locator(".promise-bucket").textContent(), "档位 等待调整");
    assert((await exhausted.locator(".promise-reason").innerText()).includes("自动重试已经全部失败"));
    assert(!(await exhausted.innerText()).includes("retry_exhausted"));
    const done = page.locator('[data-promise-id="done"]');
    assert.equal(await done.locator(".promise-sent").textContent(), `已发送 ${expected(baseNow - 90)}`);
    assert.equal(await done.locator(".promise-eta").count(), 0);
    const missing = page.locator('[data-promise-id="unknown-time"]');
    assert.equal(await missing.locator(".promise-created").textContent(), "创建 时间未知");
    assert.equal(await missing.locator(".promise-at").textContent(), "时间未知");
    assert.equal(await missing.locator(".error-text").count(), 0);
    assert.equal(await page.locator("#behavior-promises").getByText(
      "实际发出受 15 秒一次 tick 与模型生成影响，不保证秒级准时。", { exact: true }).count(), 1);
    // 页面仍按既有自动刷新读取；承诺区没有新增手动刷新入口。
    const reads = await page.evaluate(() => window.__promiseDisplay.reads);
    await page.clock.runFor(5001);
    await page.waitForFunction(count => window.__promiseDisplay.reads > count, reads);
    assert.equal(await page.locator("#behavior-promises").getByRole("button", { name: /刷新/ }).count(), 0);
    assert.equal(await page.getByRole("button", { name: "刷新", exact: true }).count(), 1);
    const finalWidth = await page.evaluate(() => document.documentElement.scrollWidth);
    assert.ok(finalWidth <= initialWidth + 1);
    report.cases.push({ width, countdown: true, sent_time: true, bucket: true,
      unknown_time: true, auto_refresh: true, finalWidth });
    await page.close();
  }
  assert.deepEqual(report.errors, []);
  report.success = true;
} catch (error) { report.failure = error.stack; process.exitCode = 1; }
finally {
  await writeFile(path.join(evidenceDir, "promise-display.json"), JSON.stringify(report, null, 2));
  console.log(JSON.stringify(report)); await browser.close(); await new Promise(resolve => server.close(resolve));
}
