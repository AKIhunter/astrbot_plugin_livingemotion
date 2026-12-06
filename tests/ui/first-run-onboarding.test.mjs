/* First-run guide: multi-page TOC, model cards, save-only completion. */
import assert from "node:assert/strict";
import { createRequire } from "node:module";
import { mkdir } from "node:fs/promises";
import { fileURLToPath } from "node:url";
import { startServer } from "./server.mjs";

const { chromium } = createRequire(import.meta.url)("playwright");
const out = process.env.FIRST_RUN_EVIDENCE_DIR ||
  fileURLToPath(new URL("../../.screenshots/first-run-20261205/", import.meta.url));
await mkdir(out, { recursive: true });
const { server, url } = await startServer();
const browser = await chromium.launch({
  headless: true,
  ...(process.env.CHROME_PATH ? { executablePath: process.env.CHROME_PATH } : {}),
});
const report = { checks: [], errors: [], screenshots: [] };
const check = (name, condition) => { assert.ok(condition, name); report.checks.push(name); };
const guideOpen = page => page.locator(".first-run-guide").evaluate(dialog => Boolean(dialog?.open));
const stepTitle = page => page.locator("#first-run-title").textContent();
const stepCount = page => page.locator("#first-run-count").textContent();
const tocCurrent = page => page.locator('[data-first-run-step][aria-current="step"] .first-run-toc-label').textContent();
const stateReads = page => page.evaluate(() => window.__fixture.calls.filter(call => call.path === "console/state").length);

async function open(scenario, width) {
  const page = await browser.newPage({ viewport: { width, height: 1000 }, reducedMotion: "reduce" });
  page.setDefaultTimeout(8000);
  page.on("pageerror", error => report.errors.push(error.message));
  page.on("console", message => { if (message.type() === "error") report.errors.push(message.text()); });
  await page.goto(`${url}?scenario=${scenario}`);
  await page.locator("#content[aria-busy=false]").waitFor();
  await page.waitForTimeout(150);
  return page;
}
async function revealField(page, key) {
  const field = page.locator(`#config-${key}`);
  if (await field.isVisible()) return field;
  const group = await field.evaluate(el => el.closest("[data-task-group]").dataset.taskGroup);
  if (!await page.locator(`[data-task-group="${group}"]`).isVisible()) {
    await page.locator(`[data-settings-jump="${group}"]`).click();
  }
  if (!await field.isVisible()) await field.locator("xpath=ancestor::details[1]/summary").click();
  return field;
}

try {
  for (const width of [1440, 700, 390]) {
    const page = await open("first-run", width);
    check(`${width} first install shows guide`, await guideOpen(page));
    check(`${width} step 1 title`, (await stepTitle(page)) === "这个插件做什么");
    check(`${width} step 1 count`, (await stepCount(page)) === "1 / 4");
    check(`${width} TOC step 1`, (await tocCurrent(page)) === "插件做什么");
    const shot = `${out}/first-run-${width}.png`;
    await page.screenshot({ path: shot });
    report.screenshots.push(shot);

    // 多页切换：下一步 / 上一步。
    const next = page.locator(".first-run-next");
    await next.click();
    check(`${width} next to step 2`, (await stepTitle(page)) === "关键设置在哪");
    check(`${width} step 2 count`, (await stepCount(page)) === "2 / 4");
    await page.locator(".first-run-prev").click();
    check(`${width} back to step 1`, (await stepTitle(page)) === "这个插件做什么");

    // 目录跳转：保存页 -> 最后一页模型配置。
    await page.locator('[data-first-run-step="2"]').click();
    check(`${width} TOC save page`, (await stepTitle(page)) === "保存一次就不再提示");
    await page.locator('[data-first-run-step="3"]').click();
    check(`${width} TOC model page`, (await stepTitle(page)) === "模型配置");
    check(`${width} step 4 count`, (await stepCount(page)) === "4 / 4");
    check(`${width} TOC model active`, (await tocCurrent(page)) === "模型配置");

    const cards = page.locator("#first-run-models [data-model-key]");
    check(`${width} nine model cards`, await cards.count() === 9);
    check(`${width} all cards start unconfigured`, await cards.evaluateAll(nodes =>
      nodes.every(card => card.dataset.configured === "false")));
    const modelShot = `${out}/first-run-${width}-models.png`;
    await page.screenshot({ path: modelShot });
    report.screenshots.push(modelShot);
    if (width === 390) {
      await page.locator(".first-run-guide").evaluate(dialog => { dialog.scrollTop = dialog.scrollHeight; });
      const bottomShot = `${out}/first-run-390-models-bottom.png`;
      await page.screenshot({ path: bottomShot });
      report.screenshots.push(bottomShot);
      await page.locator(".first-run-guide").evaluate(dialog => { dialog.scrollTop = 0; });
    }

    const layout = await page.locator("#first-run-models").evaluate(container => {
      const styles = getComputedStyle(container);
      const columns = styles.gridTemplateColumns.split(" ").filter(Boolean).length;
      const width = container.getBoundingClientRect().width;
      const card = container.querySelector(".first-run-model")?.getBoundingClientRect();
      return { columns, width, cardWidth: card?.width, scrollWidth: container.scrollWidth };
    });
    check(`${width} model grid columns`, layout.columns >= (width === 390 ? 1 : 2));
    check(`${width} model cards fit`, layout.cardWidth >= 150 && layout.scrollWidth <= layout.width + 1);

    // 点模型卡片：跳到设置、聚焦并高亮。
    await page.locator('[data-model-key="provider_id"]').click();
    await page.locator("#config-provider_id").waitFor({ state: "visible" });
    check(`${width} model card closes guide`, !(await guideOpen(page)));
    check(`${width} model card focuses field`, await page.evaluate(() =>
      document.activeElement?.id === "config-provider_id"));
    check(`${width} model card highlights field`, await page.locator("#config-provider_id").evaluate(el =>
      el.closest(".field")?.classList.contains("onboarding-highlight") === true));
    if (width === 1440) {
      const jumpShot = `${out}/first-run-1440-jump.png`;
      await page.screenshot({ path: jumpShot });
      report.screenshots.push(jumpShot);
    }

    // 只跳转不算完成：重载后仍弹。
    await page.reload();
    await page.locator("#content[aria-busy=false]").waitFor();
    await page.waitForTimeout(150);
    check(`${width} jump without save shows again`, await guideOpen(page));
    await page.close();
  }

  const oldUser = await open("normal", 1440);
  check("existing user sees no guide", !(await guideOpen(oldUser)));
  await oldUser.close();

  // 已配置模型卡片显示“已配置”。
  const configured = await open("first-run", 1440);
  const before = await stateReads(configured);
  await configured.evaluate(() => {
    window.__fixture.changeConfig({ provider_id: "fixture-chat" }, "model-configured-1");
    document.getElementById("refresh").click();
  });
  await configured.waitForFunction(count => window.__fixture.calls.filter(call => call.path === "console/state").length > count, before);
  await configured.locator("#content[aria-busy=false]").waitFor();
  await configured.locator('[data-first-run-step="3"]').click();
  const configuredCard = configured.locator('[data-model-key="provider_id"]');
  check("configured model badge", await configuredCard.getAttribute("data-configured") === "true");
  check("configured model text", (await configuredCard.locator(".first-run-model-state").textContent()).startsWith("已配置"));
  await configured.close();

  const saved = await open("first-run", 1440);
  await saved.locator(".first-run-close").click();
  await saved.locator('[data-section="settings"]').click();
  const provider = await revealField(saved, "provider_id");
  await provider.selectOption("fixture-chat");
  await saved.locator("#save").click();
  await saved.getByText("已保存到原生配置。", { exact: true }).waitFor();
  await saved.reload();
  await saved.locator("#content[aria-busy=false]").waitFor();
  await saved.waitForTimeout(150);
  check("save completes guide", !(await guideOpen(saved)));

  // 引导不能破坏提示词页：预制默认收起、通配默认展开。
  await saved.locator('[data-section="settings"]').click();
  await saved.locator('[data-settings-jump="prompt_injection"]').click();
  const zones = await saved.locator("#settings .prompt-zone").evaluateAll(nodes =>
    nodes.map(zone => ({ title: zone.querySelector(".prompt-zone-title").textContent, open: zone.open })));
  check("prompt zones intact", JSON.stringify(zones) === JSON.stringify([
    { title: "预制", open: false }, { title: "通配", open: true },
  ]));
  await saved.close();
  check("no page errors", report.errors.length === 0);
  report.success = true;
} catch (error) {
  report.success = false;
  report.failure = error.stack;
  process.exitCode = 1;
} finally {
  console.log(JSON.stringify(report));
  await browser.close();
  await new Promise(resolve => server.close(resolve));
}
