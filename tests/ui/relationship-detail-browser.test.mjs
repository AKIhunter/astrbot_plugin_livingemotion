/* Synthetic UI only; validates the user-facing relationship detail fields. */
import assert from "node:assert/strict";
import { createRequire } from "node:module";
import { mkdir, writeFile } from "node:fs/promises";
import { startServer } from "./server.mjs";
const { chromium } = createRequire(import.meta.url)(process.env.PW_MODULE || "playwright");
const { server, url } = await startServer();
const browser = await chromium.launch({ headless: true,
  ...(process.env.CHROME_PATH ? { executablePath: process.env.CHROME_PATH } : {}),
  args: ["--disable-background-networking", "--disable-sync", "--no-first-run",
    "--proxy-server=http://127.0.0.1:9", "--proxy-bypass-list=127.0.0.1;localhost"] });
const report = { layer: "isolated_browser", checks: [], errors: [], screenshots: [] };
const check = (name, condition) => { assert.ok(condition, name); report.checks.push(name); };
const shotDir = new URL("../../.screenshots/relationship-detail-20261130/", import.meta.url);
await mkdir(shotDir, { recursive: true });
try {
  for (const width of [1440, 390]) {
    const page = await browser.newPage({ viewport: { width, height: 1000 }, reducedMotion: "reduce" });
    page.on("pageerror", error => report.errors.push(error.message));
    await page.route("**/*", route => new URL(route.request().url()).origin === new URL(url).origin
      ? route.continue() : route.abort());
    await page.clock.install();
    await page.goto(`${url}?scenario=ta-relationships`);
    await page.locator("#content[aria-busy=false]").waitFor();
    await page.locator('[data-section="relationships"]').click();
    await page.locator(".relationship-table tbody tr").first().waitFor();
    const tableHead = await page.locator(".relationship-table thead").innerText();
    check(`${width}_table_header_renamed`, tableHead.includes("关系阶段") && !tableHead.includes("亲近阶段"));

    await page.locator(".relationship-table tbody button").first().click();
    const fields = await page.locator(".graph-detail dt").allTextContents();
    check(`${width}_renamed_stage`, fields.includes("关系阶段") && !fields.includes("亲近阶段"));
    check(`${width}_renamed_familiarity`, fields.includes("熟悉度（累计互动）") && !fields.includes("熟悉"));
    check(`${width}_renamed_note`, fields.includes("关系备注"));
    check(`${width}_hidden_internal_fields`, !fields.includes("来源完整性") && !fields.includes("版本"));
    const detail = await page.locator(".graph-detail").innerText();
    check(`${width}_profile_content`, detail.includes("合成爱好") && detail.includes("合成标签") && detail.includes("合成画像备注"));
    check(`${width}_no_empty_profile_text`, !detail.includes("还没有画像记录"));
    const familiarityLabelHeight = await page.locator(".graph-detail dt", { hasText: "熟悉度（累计互动）" })
      .evaluate(element => element.getBoundingClientRect().height);
    check(`${width}_familiarity_label_single_line`, familiarityLabelHeight < 22);
    report.screenshots.push(`${shotDir.pathname}detail-${width}.png`);
    await page.screenshot({ path: `${shotDir.pathname}detail-${width}.png`, fullPage: true });
    const sourceDetails = page.locator(".graph-detail details").first();
    await sourceDetails.evaluate(element => { element.open = true; });
    const sourceText = await sourceDetails.innerText();
    check(`${width}_source_group_number`, sourceText.includes("qq · 群 900001") && sourceText.includes("qq · 私聊 900002"));
    check(`${width}_source_hash_hidden`, !/[0-9a-f]{64}/.test(sourceText));
    report.screenshots.push(`${shotDir.pathname}sources-${width}.png`);
    await sourceDetails.screenshot({ path: `${shotDir.pathname}sources-${width}.png` });

    await page.locator(".relationship-table tbody button").nth(1).click();
    const emptyFields = await page.locator(".graph-detail dt").allTextContents();
    const emptyDetail = await page.locator(".graph-detail").innerText();
    check(`${width}_null_familiarity`, emptyFields.includes("熟悉度（累计互动）") &&
      emptyDetail.includes("暂无计分互动"));
    check(`${width}_empty_note_hidden`, !emptyFields.includes("关系备注"));
    check(`${width}_empty_profile_hidden`, await page.locator(".graph-detail .profile-block").count() === 0 &&
      !emptyDetail.includes("还没有画像记录"));
    await page.screenshot({ path: `${shotDir.pathname}detail-empty-${width}.png`, fullPage: true });

    await page.locator(".graph-center-group").dispatchEvent("click");
    const selfDetail = await page.locator(".graph-detail").innerText();
    check(`${width}_self_view`, selfDetail.includes("TA 自己") && selfDetail.includes("人格说明"));
    check(`${width}_empty_self_profile_hidden`, await page.locator(".graph-detail .profile-block").count() === 0 &&
      !selfDetail.includes("还没有自画像记录"));
    await page.screenshot({ path: `${shotDir.pathname}self-empty-${width}.png`, fullPage: true });

    const selfEdit = page.getByRole("button", { name: "编辑自画像", exact: true });
    check(`${width}_self_profile_edit_entry`, await selfEdit.count() === 1);
    await selfEdit.click();
    await page.locator("#self-profile-interests").fill("自画像爱好");
    await page.locator("#self-profile-tags").fill("自画像标签");
    await page.locator("#self-profile-note").fill("自画像备注");
    await page.getByRole("button", { name: "保存自画像", exact: true }).click();
    await page.waitForFunction(() => document.querySelector(".graph-detail")?.innerText.includes("自画像爱好"));
    const selfText = await page.locator(".graph-detail").innerText();
    check(`${width}_self_profile_visible`, selfText.includes("自画像爱好") &&
      selfText.includes("自画像标签") && selfText.includes("自画像备注"));
    const selfSave = await page.evaluate(() => window.__fixture.calls.filter(c => c.path === "console/self-profile").at(-1));
    check(`${width}_self_profile_saved`, selfSave?.payload?.persona_id === "fixture-persona" &&
      JSON.stringify(selfSave.payload.interests) === JSON.stringify(["自画像爱好"]));
    // 现有控制台在 390px 下本身就有 700px 的固定宽度基线，这里不新增溢出。
    check(`${width}_no_new_horizontal_overflow`, await page.evaluate(width =>
      document.documentElement.scrollWidth <= (width === 390 ? 700 : width) + 1, width));
    await page.close();
  }
  assert.deepEqual(report.errors, []);
} finally {
  if (process.env.REPORT_PATH) await writeFile(process.env.REPORT_PATH, JSON.stringify(report, null, 2));
  await browser.close(); await new Promise(resolve => server.close(resolve));
}
console.log(JSON.stringify(report));
