/* 对象情绪维度切换：不可逆确认、取消不保存、补合并入口。合成数据，无真实写入。 */
import assert from "node:assert/strict";
import { createRequire } from "node:module";
import { writeFile } from "node:fs/promises";
import { startServer } from "./server.mjs";
const { chromium } = createRequire(import.meta.url)("playwright");
const { server, url } = await startServer();
const browser = await chromium.launch({ headless: true });
const report = { cases: [], errors: [] };
async function open(scenario) {
  const page = await browser.newPage({ viewport: { width: 1280, height: 800 } });
  page.on("pageerror", error => report.errors.push(error.message));
  await page.goto(`${url}?scenario=${scenario}`);
  await page.locator("#content[aria-busy=false]").waitFor();
  await page.locator('[data-section="settings"]').click();
  return page;
}
const calls = (page, path) => page.evaluate(target =>
  window.__fixture.calls.filter(call => call.path === target), path);
try {
  let page = await open("emotion-migration");
  const select = page.locator("#config-context_emotions_dimension");
  await select.waitFor();
  await select.selectOption("user");
  await page.locator("#save").click();
  let dialog = page.locator(".emotion-migration-dialog");
  await dialog.waitFor();
  let text = await dialog.textContent();
  assert.match(text, /3 条会话情绪记录/);
  assert.match(text, /2 个账号/);
  assert.match(text, /不可逆，已合并的历史分布无法恢复/);
  await dialog.getByRole("button", { name: "取消" }).click();
  assert.equal((await calls(page, "console/config")).length, 0);
  assert.equal(await select.inputValue(), "conversation");
  await select.selectOption("user");
  await page.locator("#save").click();
  dialog = page.locator(".emotion-migration-dialog");
  await dialog.getByRole("button", { name: "确认切换并保存" }).click();
  await page.locator("#editor").waitFor({ state: "hidden" });
  const saved = (await calls(page, "console/config"))[0];
  assert.equal(saved.payload.patch.context_emotions_dimension, "user");
  assert.match(await page.locator("#notice").textContent(), /已合并 3 条会话情绪记录，涉及 2 个账号/);
  report.cases.push({ switch: "confirm counts; cancel keeps config; save only after confirmation" });
  await page.close();

  page = await open("emotion-migration-user");
  const notice = page.locator(".emotion-migration");
  await notice.waitFor({ state: "visible" });
  assert.match(await notice.textContent(), /检测到 3 条历史会话情绪记录尚未合并，涉及 2 个账号/);
  await notice.getByRole("button", { name: "立即合并历史情绪" }).click();
  dialog = page.locator(".emotion-migration-dialog");
  await dialog.waitFor();
  assert.match(await dialog.textContent(), /不可逆/);
  await dialog.getByRole("button", { name: "立即合并", exact: true }).click();
  await page.locator("#notice").getByText(/已合并 3 条记录，涉及 2 个账号/).waitFor();
  const migrated = (await calls(page, "console/emotion-dimension-migrate"))[0];
  assert.equal(migrated.payload.confirmed, true);
  assert.equal(await notice.isVisible(), false);
  report.cases.push({ retroactive: "notice shown; confirm dialog; merge response applied" });
  await page.close();

  page = await open("emotion-migration-user");
  const splitSelect = page.locator("#config-context_emotions_dimension");
  await splitSelect.waitFor();
  await splitSelect.selectOption("conversation");
  await page.locator("#save").click();
  dialog = page.locator(".emotion-migration-dialog");
  await dialog.waitFor();
  text = await dialog.textContent();
  assert.match(text, /将清空 3 条会话情绪记录，涉及 2 个账号/);
  assert.match(text, /其余会话从零开始/);
  assert.match(text, /不可逆/);
  await dialog.getByRole("button", { name: "确认切换并保存" }).click();
  await page.locator("#editor").waitFor({ state: "hidden" });
  assert.equal((await calls(page, "console/config"))[0].payload.patch.context_emotions_dimension,
    "conversation");
  report.cases.push({ split: "warns clearing and zeroed conversations" });
  await page.close();

  page = await open("emotion-migration-error");
  await page.locator("#config-context_emotions_dimension").selectOption("user");
  await page.locator("#save").click();
  await page.getByText(/迁移影响读取失败，未保存/).waitFor();
  assert.equal((await calls(page, "console/config")).length, 0);
  assert.equal(await page.locator(".emotion-migration-dialog").count(), 0);
  report.cases.push({ preview_error: "no save without counts" });
  await page.close();

  assert.deepEqual(report.errors, []);
  report.success = true;
} catch (error) {
  report.success = false; report.failure = error.stack; process.exitCode = 1;
} finally {
  await browser.close(); server.close();
  await writeFile("/tmp/livingemotion-emotion-migration-report.json", JSON.stringify(report, null, 2));
  console.log(JSON.stringify(report.cases));
}
