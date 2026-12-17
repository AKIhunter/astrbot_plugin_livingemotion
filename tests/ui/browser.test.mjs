import assert from "node:assert/strict";
import { createRequire } from "node:module";
import { mkdir, readFile, writeFile } from "node:fs/promises";
import { createHash } from "node:crypto";
import { fileURLToPath, pathToFileURL } from "node:url";
import os from "node:os";
import { startServer } from "./server.mjs";
import { ATTACK, nativeDTO, nativeDTOEvidence } from "./fixtures.mjs";

const require = createRequire(import.meta.url);
const { chromium } = require(process.env.PLAYWRIGHT_MODULE || "playwright");
const { server, url } = await startServer();
const evidence = process.env.UI_EVIDENCE_DIR ? pathToFileURL(process.env.UI_EVIDENCE_DIR.replace(/\/?$/, "/")) :
  new URL("./evidence/", import.meta.url);
await mkdir(evidence, { recursive: true });
const browser = await chromium.launch({
  headless: true,
  ...(process.env.CHROME_PATH ? { executablePath: process.env.CHROME_PATH } : {}),
});
const report = {
  environment: { os: `${os.platform()} ${os.release()}`, arch: os.arch(), node: process.version, browser: browser.version() },
  scope: "纯合成 fixture；无生产调用；不证明宿主鉴权与后端业务接线",
  cases: [], layouts: [], contrast: [], performance: [], motion: [], pageErrors: [], externalRequests: [], screenshots: [],
};
report.source_sha256 = {};
report.dto_export = nativeDTOEvidence;
report.fixture_sha256 = {};
for (const name of ["fixtures.mjs", "fixture-bridge.mjs", "native-dto.mjs", "export-native-dto.py",
  "model.test.mjs", "browser.test.mjs", "server.mjs", "build.mjs", "package.json", "package-lock.json"]) {
  const source = await readFile(new URL(name, import.meta.url));
  report.fixture_sha256[name] = createHash("sha256").update(source).digest("hex");
}
for (const name of ["index.html", "theme.js", "style.css", "app.mjs", "api.mjs", "model.mjs",
  "settings.mjs", "dom.mjs", "experience.mjs", "charts/radar.mjs", "charts/emotion-spectrum.mjs",
  "charts/emotion-spectrum.css", "charts/energy.mjs", "charts/relationships.mjs",
  "charts/force3d.mjs", "vendor/d3-force.mjs"]) {
  const source = await readFile(new URL(`../../pages/livingemotion/${name}`, import.meta.url));
  report.source_sha256[name] = createHash("sha256").update(source).digest("hex");
}
const navigation = ["overview", "persona", "relationships", "behavior", "night", "experience", "memory", "settings"];
// docs/ta-emotion-spectrum.md: the PC console keeps a 700px minimum canvas.
const minimumConsoleWidth = 700;
async function open(scenario = "normal", options = {}, init) {
  const context = await browser.newContext({ viewport: { width: 1280, height: 900 }, colorScheme: "light", reducedMotion: "reduce", ...options });
  if (init) await context.addInitScript(init);
  const page = await context.newPage();
  page.setDefaultTimeout(6000);
  page.on("pageerror", error => report.pageErrors.push({ scenario, message: error.message }));
  page.on("dialog", dialog => dialog.type() === "beforeunload" ? dialog.accept() : dialog.dismiss());
  await page.route("**/*", route => {
    const origins = [new URL(url).origin, ...(process.env.UI_PREVIEW_URL ? [new URL(process.env.UI_PREVIEW_URL).origin] : [])];
    if (origins.includes(new URL(route.request().url()).origin)) return route.continue();
    report.externalRequests.push(route.request().url()); return route.abort();
  });
  await page.goto(`${url}?scenario=${scenario}`);
  await page.locator("#content[aria-busy=false]").waitFor();
  return { context, page };
}
async function section(page, name) {
  await page.locator(`[data-section="${name}"]`).click();
  if (name === "behavior") await page.locator("#behavior-outcome[aria-busy=false]").waitFor();
  if (name === "experience") await page.locator("#record-body[aria-busy=false]").waitFor();
  if (name === "relationships") await page.locator("#relationship-body[aria-busy=false]").waitFor();
  if (name === "night") await page.locator("#energy-body[aria-busy=false]").waitFor();
}
async function revealField(page, key) {
  const field = page.locator(`#config-${key}`);
  if (await field.isVisible()) return field;
  const group = await field.evaluate(el => el.closest("[data-task-group]").dataset.taskGroup);
  if (!await page.locator(`[data-task-group="${group}"]`).isVisible()) {
    await page.locator(`[data-settings-jump="${group}"]`).click();
  }
  // 长夜的字段在自己的页签面板里：先切到对应页签，再检查是否还需要展开高级设置。
  const nightTab = await field.evaluate(el => el.closest(".night-panel")?.id?.replace(/^night-panel-/, "") || "");
  if (nightTab && !await field.isVisible()) {
    await page.locator(`#night-tab-${nightTab}`).click();
  }
  if (!await field.isVisible()) await field.locator("xpath=ancestor::details[1]/summary").click();
  return field;
}
async function caseRun(name, task) {
  try { await task(); report.cases.push({ name, passed: true }); console.log(`通过：${name}`); }
  catch (error) { report.cases.push({ name, passed: false, error: error.message }); console.error(`失败：${name}：${error.stack}`); }
}
async function shot(page, name, fullPage = !name.includes("settings")) {
  await page.screenshot({ path: fileURLToPath(new URL(name, evidence)), fullPage });
  report.screenshots.push(name);
}
async function measure(page, theme, component) {
  const measured = await page.evaluate(inspectContrast);
  report.contrast.push({ width: await page.evaluate(() => innerWidth), theme, component, ...measured });
  assert.ok(measured.textMin >= 4.5, `${theme}/${component} 正文对比度 ${measured.textMin}`);
  assert.ok(measured.controlMin >= 3, `${theme}/${component} 控件对比度 ${measured.controlMin}`);
  assert.ok(measured.focusMin >= 3);
}
function inspectContrast() {
  const rgb = string => {
    const nums = string.match(/[\d.]+/g)?.map(Number) || [0, 0, 0];
    return nums.length < 4 || nums[3] > 0 ? nums.slice(0, 3) : null;
  };
  const luminance = color => color.map(channel => channel / 255).map(channel => channel <= .04045 ? channel / 12.92 : ((channel + .055) / 1.055) ** 2.4)
    .reduce((sum, channel, i) => sum + channel * [.2126, .7152, .0722][i], 0);
  const ratio = (a, b) => {
    const [high, low] = [luminance(a), luminance(b)].sort((x, y) => y - x);
    return (high + .05) / (low + .05);
  };
  const background = element => {
    while (element) {
      const color = rgb(getComputedStyle(element).backgroundColor);
      if (color) return color;
      element = element.parentElement;
    }
    return [255, 255, 255];
  };
  const visible = element => element.checkVisibility({ checkVisibilityCSS: true }) && element.getBoundingClientRect().width > 0;
  const texts = [], borders = [];
  for (const element of document.querySelectorAll("body *")) {
    if (!(element instanceof HTMLElement) || !visible(element)) continue;
    const style = getComputedStyle(element);
    const hasText = [...element.childNodes].some(child => child.nodeType === Node.TEXT_NODE && child.textContent.trim());
    if (hasText || element.matches("input,select,textarea")) {
      const color = rgb(style.color);
      if (color) texts.push({ ratio: ratio(color, background(element)), tag: element.tagName, class: element.className });
    }
    if (element.matches("button,input,select,textarea")) {
      for (const side of ["Top", "Bottom", "Left", "Right"]) {
        const color = rgb(style[`border${side}Color`]);
        if (parseFloat(style[`border${side}Width`]) && color && style[`border${side}Style`] !== "none") {
          borders.push({ ratio: ratio(color, background(element.parentElement)), tag: element.tagName });
        }
      }
    }
  }
  // Semantic focus/graph tokens are checked against every surface they touch.
  const css = getComputedStyle(document.documentElement);
  const hex = name => {
    const value = css.getPropertyValue(name).trim();
    return value.startsWith("#") ? [1, 3, 5].map(index => parseInt(value.slice(index, index + 2), 16)) : null;
  };
  const tokens = {};
  for (const name of ["--bg", "--surface", "--subtle", "--accent-bg", "--focus", "--accent"]) tokens[name] = hex(name);
  const focus = ["--bg", "--surface", "--subtle", "--accent-bg"].map(name => ratio(tokens["--focus"], tokens[name]));
  return {
    textMin: Math.min(...texts.map(item => item.ratio)), controlMin: Math.min(...borders.map(item => item.ratio)),
    focusMin: Math.min(...focus), textCount: texts.length, controlEdges: borders.length,
    failures: texts.filter(item => item.ratio < 4.5).slice(0, 5),
    borderFailures: borders.filter(item => item.ratio < 3).slice(0, 5),
  };
}

try {
  await caseRun("双主题 × 390/1280 × 八区布局、正文与控件对比度", async () => {
    for (const width of [1280, 390]) {
      const { context, page } = await open("normal", { viewport: { width, height: width === 390 ? 844 : 900 } });
      for (const theme of ["light", "dark"]) {
        await page.locator(`[data-theme-choice="${theme}"]`).click();
        for (const name of navigation) {
          await section(page, name);
          const metrics = await page.evaluate(() => ({
            width: innerWidth, scrollWidth: document.documentElement.scrollWidth,
            navigationCount: document.querySelectorAll("[data-section]").length,
            unnamed: [...document.querySelectorAll("button")].filter(button => button.checkVisibility() && !button.textContent.trim() && !button.getAttribute("aria-label")).length,
            small: [...document.querySelectorAll("button,input,select,summary")].filter(element => element.checkVisibility() &&
              element.getAttribute("type") !== "checkbox" &&
              element.getBoundingClientRect().height < (element.matches(".help-button") ? 18 : 24) - 1).length,
          }));
          report.layouts.push({ width, theme, section: name, ...metrics });
          assert.ok(metrics.scrollWidth <= Math.max(width, minimumConsoleWidth),
            `${width}/${theme}/${name} 页面超出桌面画布`);
          assert.equal(metrics.unnamed, 0); assert.equal(metrics.small, 0); assert.equal(metrics.navigationCount, navigation.length);
          const contrast = await page.evaluate(inspectContrast);
          report.contrast.push({ width, theme, section: name, ...contrast });
          assert.ok(contrast.textMin >= 4.5, `${theme}/${name} 正文对比度 ${contrast.textMin} ${JSON.stringify(contrast.failures)}`);
          assert.ok(contrast.controlMin >= 3, `${theme}/${name} 控件对比度 ${contrast.controlMin}`);
          assert.ok(contrast.focusMin >= 3, `${theme}/${name} 焦点对比度 ${contrast.focusMin}`);
          if (name === "overview") await shot(page, `${width}-${theme}-overview.png`);
          if (["relationships", "night", "memory", "experience", "persona", "settings"].includes(name)) {
            // 页面有 700px 最小画布；窄屏设置页用整页截图，避免只截到左侧。
            await shot(page, `${width}-${theme}-${name}.png`, name !== "settings" || width === 390);
          }
        }
      }
      await context.close();
    }
  });
  await caseRun("首帧系统偏好、手动持久化、存储失败仍切换与减少动效", async () => {
    for (const colorScheme of ["dark", "light"]) {
      const { context, page } = await open("normal", { colorScheme }, () => {
        document.addEventListener("DOMContentLoaded", () => { window.__themeAtReady = document.documentElement.dataset.leTheme; }, { once: true });
      });
      assert.equal(await page.locator("html").getAttribute("data-le-theme"), colorScheme);
      assert.equal(await page.evaluate(() => window.__themeAtReady), colorScheme);
      const opposite = colorScheme === "dark" ? "light" : "dark";
      await page.locator(`[data-theme-choice="${opposite}"]`).click();
      await page.reload(); await page.locator("#content[aria-busy=false]").waitFor();
      assert.equal(await page.locator("html").getAttribute("data-le-theme"), opposite);
      assert.equal(await page.evaluate(() => matchMedia("(prefers-reduced-motion: reduce)").matches), true);
      await context.close();
    }
    const { context, page } = await open("normal", { colorScheme: "dark" }, () => {
      Object.defineProperty(window, "localStorage", { get() { throw new DOMException("blocked", "SecurityError"); } });
      Object.defineProperty(window, "sessionStorage", { get() { throw new DOMException("blocked", "SecurityError"); } });
    });
    await page.locator('[data-theme-choice="light"]').click();
    assert.equal(await page.locator("html").getAttribute("data-le-theme"), "light");
    assert.equal(await page.locator("#theme-status").textContent(), "仅本次页面有效");
    await section(page, "memory");
    assert.equal(await page.locator("html").getAttribute("data-le-theme"), "light");
    await context.close();
  });
  await caseRun("每页10条、分页与刷新保留、主题不改业务或触发请求", async () => {
    const { context, page } = await open();
    await section(page, "experience");
    assert.equal(await page.locator("#record-body > article").count(), 10);
    await page.locator("#record-body").getByRole("button", { name: "下一页" }).click();
    await page.locator('[data-record-id="fixture-diary-11"]').waitFor();
    assert.equal(await page.evaluate(() => document.activeElement.textContent), "下一页");
    const count = await page.locator("#record-body > article").count();
    assert.equal(count, 10);
    const before = await page.evaluate(() => ({ calls: window.__fixture.calls.length, config: window.__fixture.state.config }));
    await page.locator('[data-theme-choice="dark"]').click();
    const after = await page.evaluate(() => ({ calls: window.__fixture.calls.length, config: window.__fixture.state.config }));
    assert.deepEqual(after, before);
    await page.reload(); await page.locator("#record-body[aria-busy=false]").waitFor();
    assert.equal(await page.locator('[data-record-id="fixture-diary-11"]').count(), 1);
    assert.equal(await page.locator("#record-body > article").count(), count);
    assert.equal(await page.locator("#record-body details[open]").count(), 0);
    await context.close();
  });
  await caseRun("原生配置草稿、409冲突复核、保存仅发patch与版本", async () => {
    const { context, page } = await open("save-race");
    await section(page, "settings");
    await page.locator("#config-home_city").fill("深圳");
    await page.locator('[data-theme-choice="dark"]').click();
    assert.equal(await page.locator("#config-home_city").inputValue(), "深圳");
    await page.locator("#refresh").click(); await page.locator("#content[aria-busy=false]").waitFor();
    assert.equal(await page.locator("#config-home_city").inputValue(), "深圳");
    await page.locator("#save").click();
    await page.locator("#rebase").waitFor();
    assert.equal(await page.locator("#save").isDisabled(), true);
    await page.locator("#rebase").click(); await page.locator("#content[aria-busy=false]").waitFor();
    await page.locator("#save").click();
    await page.getByText("已保存到原生配置。", { exact: true }).waitFor();
    const writes = await page.evaluate(() => window.__fixture.calls.filter(call => call.path === "console/config"));
    assert.equal(writes.length, 2);
    assert.equal(writes[0].payload.expected_revision, nativeDTO.config.revision);
    assert.equal(writes[1].payload.expected_revision, "race-2");
    assert.deepEqual(writes[1].payload.patch, { home_city: "深圳" });
    assert.equal(writes[1].payload.reason, "控制台保存配置");
    assert.equal(await page.locator("#editor").isVisible(), false);
    await context.close();
  });
  await caseRun("键盘导航、模拟零发送、单次操作与unknown不重试", async () => {
    const { context, page } = await open("action-unknown");
    await page.locator(".skip-link").focus();
    assert.equal(await page.evaluate(() => document.activeElement.className), "skip-link");
    await page.keyboard.press("Enter");
    assert.equal(await page.evaluate(() => document.activeElement.id), "main");
    await page.locator('[data-section="overview"]').focus();
    await page.keyboard.press("ArrowRight"); await page.keyboard.press("Enter");
    assert.equal(await page.locator("#section-title").textContent(), "人格");
    await section(page, "behavior");
    await page.locator('[data-operation="behavior.simulate"]').focus(); await page.keyboard.press("Enter");
    await page.locator("#simulation-emotion").selectOption("joy");
    await page.locator("#behavior-simulation-dialog").getByRole("button", { name: "生成", exact: true }).click();
    await page.locator("#behavior-simulation-dialog").waitFor({ state: "hidden" });
    const previewCalls = await page.evaluate(() => window.__fixture.calls.filter(call => call.method === "POST"));
    assert.deepEqual(previewCalls.map(call => call.path), ["console/behavior-simulate"]);
    assert.equal(previewCalls[0].payload.emotion, "joy");
    assert.equal(await page.locator('[data-operation="behavior.send"]').isDisabled(), true);
    await section(page, "night");
    await page.getByText("手动作息", { exact: true }).click();
    await page.locator('[data-operation="night.sleep"]').click();
    await page.getByText(/操作结果：结果不明/).waitFor();
    await page.locator("#refresh").click(); await page.locator("#content[aria-busy=false]").waitFor();
    assert.equal(await page.locator('[data-operation="night.sleep"]').isDisabled(), true);
    const sends = await page.evaluate(() => window.__fixture.calls.filter(call => call.path === "console/action"));
    assert.equal(sends.length, 1); assert.equal(sends[0].payload.confirmed, true);
    await context.close();
  });
  await caseRun("日记与梦境私人正文、展开状态刷新保留与零写入", async () => {
    const { context, page } = await open();
    await section(page, "experience");
    const first = page.locator("#record-body > article").first();
    await first.locator("summary").click();
    assert.ok((await first.locator(".paper-body").textContent()).length > 10);
    await page.locator("#refresh").click();
    await page.locator("#record-body[aria-busy=false]").waitFor();
    assert.equal(await first.locator("details").first().getAttribute("open"), "");
    assert.equal(await first.locator("[data-pin-entry], button").count(), 0);
    await page.getByRole("tab", { name: "梦境", exact: true }).click();
    await page.locator("#record-body[aria-busy=false]").waitFor();
    assert.equal(await page.locator("#record-body > article").count(), 10);
    assert.equal(await page.evaluate(() => window.__fixture.calls.filter(call => call.method === "POST").length), 0);
    await context.close();
  });
  await caseRun("恶意文本仅作为文字、私人正文不展示素材与置顶控件", async () => {
    const { context, page } = await open("malicious");
    assert.equal(await page.locator(".ta-emotion-word").textContent(), ATTACK);
    await section(page, "experience");
    const first = page.locator("#record-body > article").first();
    await first.locator("summary").click();
    assert.equal(await first.locator(".paper-body").textContent(), ATTACK);
    assert.equal(await first.locator("[data-pin-entry], button").count(), 0);
    assert.doesNotMatch(await first.textContent(), /素材来源与角色|fixture-human-1/);
    assert.equal(await page.locator("img").count(), 0);
    assert.equal(await page.evaluate(() => window.__injected === true), false);
    await page.getByRole("tab", { name: "梦境", exact: true }).click();
    await page.locator("#record-body[aria-busy=false]").waitFor();
    assert.match(await page.locator("#content").textContent(), /梦境始终是想象/);
    await context.close();
  });
  await caseRun("缺失/非法数值、空记录、接口失败、缺bridge均不伪造状态", async () => {
    for (const scenario of ["missing-state", "invalid-numbers", "empty", "records-error", "bad-pagination", "missing-bridge", "no-context", "malformed-optional"]) {
      const { context, page } = await open(scenario);
      if (scenario === "missing-state") {
        assert.equal(await page.locator(".ta-emotion-word").textContent(), "未采集");
        assert.doesNotMatch(await page.locator("[data-emotion-spectrum]").textContent(), /只有对方观察/);
      } else if (scenario === "invalid-numbers") {
        assert.equal(await page.locator("[data-emotion-spectrum] [data-value]").count(), 18);
        assert.deepEqual(await page.locator("[data-emotion-spectrum] [data-value]").evaluateAll(
          items => [...new Set(items.map(item => item.dataset.value))]), ["uncollected"]);
      } else if (scenario === "missing-bridge") {
        assert.match(await page.locator("#notice").textContent(), /missing_bridge/);
        assert.equal(await page.locator("[data-emotion-spectrum]").count(), 0);
      } else if (scenario === "no-context") {
        await page.locator('[data-section="experience"]').click();
        await page.locator("#record-body[aria-busy=false]").waitFor();
        assert.match(await page.locator("#record-body").textContent(), /没有已授权范围/);
      } else if (scenario === "malformed-optional") {
        await section(page, "settings");
        assert.equal(await page.locator("#config-mode").inputValue(), "observe_only");
      } else {
        await section(page, "experience");
        assert.equal(await page.locator("#record-body > article").count(), 0);
        assert.match(await page.locator("#record-body").textContent(), scenario === "empty" ? /暂无记录/ : /读取失败/);
      }
      await context.close();
    }
  });
  await caseRun("401/403及读取中认证失效清空私人视图与草稿", async () => {
    for (const scenario of ["unauthorized", "forbidden", "records-denied", "message-only-auth", "untyped-auth"]) {
      const { context, page } = await open(scenario);
      if (scenario === "records-denied") await page.locator('[data-section="behavior"]').click();
      await page.getByText("私人内容已清空。请在 AstrBot 宿主重新登录并确认管理权限。", { exact: true }).waitFor();
      assert.equal(await page.locator("[data-emotion-spectrum]").count(), 0);
      assert.equal(await page.locator("#context, #view-scope").count(), 0);
      assert.equal(await page.locator("#records > *").count(), 0);
      assert.equal(await page.locator("#settings > *").count(), 0);
      assert.equal(await page.locator("#editor").isVisible(), false);
      await context.close();
    }
  });
  await caseRun("未配置生成能力禁用；生产页面不载入fixture", async () => {
    const { context, page } = await open("no-capabilities");
    await section(page, "experience");
    assert.equal(await page.locator('[data-operation="diary.generate"]').isDisabled(), true);
    assert.equal(await page.locator('[data-operation="dream.generate"]').isDisabled(), true);
    await page.goto(url.replace("/tests/ui/fixture.html", "/pages/livingemotion/index.html"));
    await page.locator("#content[aria-busy=false]").waitFor();
    assert.match(await page.locator("#notice").textContent(), /missing_bridge/);
    assert.equal(await page.evaluate(() => typeof window.__fixture), "undefined");
    await context.close();
  });
  await caseRun("展开表单、私人正文、作息、空态与错误态双主题对比度", async () => {
    for (const theme of ["light", "dark"]) {
      const { context, page } = await open("normal", { colorScheme: theme, viewport: { width: 390, height: 844 } });
      await section(page, "settings");
      await page.locator("#config-mode").selectOption("active");
      await measure(page, theme, "expanded-form-and-editor");
      await page.locator("#discard").click();
      await section(page, "experience");
      const first = page.locator("#record-body > article").first();
      await first.locator("summary").click();
      await measure(page, theme, "private-body");
      await shot(page, `390-${theme}-private-reading.png`);
      await section(page, "night");
      await page.getByText("手动作息", { exact: true }).click();
      await page.locator('[data-operation="night.sleep"]').click();
      await page.getByText(/操作结果：已完成/).waitFor();
      await measure(page, theme, "night-result");
      await page.goto(`${url}?scenario=loading`);
      await page.locator("#content[aria-busy=true]").waitFor();
      await measure(page, theme, "loading");
      await page.locator("#content[aria-busy=false]").waitFor();
      await context.close();
      for (const scenario of ["empty", "records-error", "unauthorized", "refresh-error"]) {
        const fixture = await open(scenario, { colorScheme: theme, viewport: { width: 390, height: 844 } });
        if (scenario === "refresh-error") {
          await fixture.page.locator("#refresh").click();
          await fixture.page.locator("#connection").filter({ hasText: "旧快照 · 写操作已停用" }).waitFor({ state: "attached" });
          assert.match(await fixture.page.locator("#notice").textContent(), /合成刷新失败/);
          assert.equal(await fixture.page.locator("[data-emotion-spectrum]").count(), 1);
        } else if (scenario !== "unauthorized") await section(fixture.page, "experience");
        await measure(fixture.page, theme, scenario);
        await fixture.context.close();
      }
    }
  });
  await caseRun("跨页签同步主题、跟随系统变化、无效草稿跨分区仍阻止保存", async () => {
    const { context, page } = await open();
    await page.emulateMedia({ colorScheme: "dark" });
    await page.locator('html[data-le-theme="dark"]').waitFor();
    const second = await context.newPage();
    await second.goto(url); await second.locator("#content[aria-busy=false]").waitFor();
    await page.locator('[data-theme-choice="light"]').click();
    await second.locator('html[data-le-theme="light"]').waitFor();
    await section(page, "settings");
    await revealField(page, "model_daily_limit");
    await page.locator("#config-model_daily_limit").fill("1.5");
    assert.equal(await page.locator("#save").isDisabled(), true);
    await section(page, "memory");
    assert.equal(await page.locator("#save").isDisabled(), true);
    await section(page, "settings"); await revealField(page, "model_daily_limit");
    assert.equal(await page.locator("#config-model_daily_limit").inputValue(), "1.5");
    await page.locator("#config-model_daily_limit").fill("50");
    assert.equal(await page.locator("#save").isDisabled(), false);
    await page.locator("#discard").click();
    await context.close();
  });
  await caseRun("宿主通用主题属性不能覆盖页面偏好", async () => {
    const { context, page } = await open("host-theme", { colorScheme: "light" });
    assert.equal(await page.locator("html").getAttribute("data-theme"), "dark");
    assert.equal(await page.locator("html").getAttribute("data-le-theme"), "light");
    assert.equal(await page.evaluate(() => getComputedStyle(document.body).backgroundColor), "rgb(244, 240, 231)");
    await page.locator('[data-theme-choice="dark"]').click();
    await page.reload(); await page.locator("#content[aria-busy=false]").waitFor();
    assert.equal(await page.locator("html").getAttribute("data-le-theme"), "dark");
    await context.close();
  });
  await caseRun("真实Console样例、原生字段单位、float步进与一次保存刷新", async () => {
    const { context, page } = await open("native-dto");
    await section(page, "settings");
    // 关系阶段编辑器对同一个原生数组提供多个输入；按键覆盖核对，不能按控件个数计数。
    const keys = await page.locator("#settings [data-key]").evaluateAll(fields => [...new Set(fields.map(field => field.dataset.key))]
      .filter(key => !/^(tone|relationship|night)_prompt_/.test(key)).sort());
    const genericFields = [...nativeDTO.config.fields, ...nativeDTO.config.readonly]
      .filter(field => field.section !== "prompt_injection" && field.key !== "night_schedule_enabled");
    assert.deepEqual(keys, genericFields.map(field => field.key).sort());
    assert.equal(await page.locator("#config-night_schedule_enabled").count(), 0);
    await page.locator('[data-settings-jump="prompt_injection"]').click();
    assert.equal(await page.locator("#config-character_prompt_enabled").count(), 1);
    assert.equal(await page.locator("#config-character_preset").count(), 1);
    assert.equal(await page.locator("#config-character-text").count(), 1);
    assert.equal(await page.locator("#config-prompt_core_enabled").count(), 1);
    // 提示词页只有两个折叠区：预制默认收起，通配默认展开。
    assert.deepEqual(await page.locator("#settings .prompt-zone-title").allTextContents(), ["预制", "通配"]);
    assert.deepEqual(await page.locator("#settings .prompt-zone-tag").allTextContents(), ["内置只读，不能改", "可自己改，打开才生效"]);
    assert.deepEqual(await page.locator("#settings .prompt-zone").evaluateAll(zones => zones.map(zone => zone.open)), [false, true]);
    assert.equal(await page.locator("#settings .prompt-zone .prompt-readonly").count(), 7);
    assert.equal(await page.locator("#config-energy_reply_cost").getAttribute("type"), "number");
    assert.equal(await page.locator("#config-energy_reply_cost").getAttribute("step"), "0.1");
    assert.equal(await page.locator("#config-energy_max").isDisabled(), true);
    assert.equal(await page.locator("#config-energy_max").inputValue(), "100");
    assert.match(await page.locator("#schedule-preview").textContent(), /固定沉睡 次日 02:30/);
    await revealField(page, "energy_reply_cost");
    await page.locator("#config-energy_reply_cost").fill("4.15");
    assert.equal(await page.locator("#save").isDisabled(), true);
    await page.locator("#config-energy_reply_cost").fill("4.1");
    await revealField(page, "provider_id");
    await page.locator("#config-provider_id").selectOption("multi_api_router:group_1");
    await page.locator("#save").click();
    await page.getByText("已保存到原生配置。", { exact: true }).waitFor();
    await page.reload(); await page.locator("#content[aria-busy=false]").waitFor();
    await revealField(page, "energy_reply_cost");
    assert.equal(await page.locator("#config-energy_reply_cost").inputValue(), "4.1");
    await revealField(page, "provider_id");
    assert.equal(await page.locator("#config-provider_id").inputValue(), "multi_api_router:group_1");
    const names = await page.locator("#settings label").allTextContents();
    assert.ok(names.every(name => /[\u4e00-\u9fff]/.test(name)), "全部设置标签应为中文");
    await context.close();
  });
  await caseRun("主动行为号码输入、下拉追加、节奏模型与保存回显", async () => {
    const { context, page } = await open();
    await section(page, "behavior");
    assert.equal(await page.locator(".behavior-log-table tbody tr").count(), 10);
    assert.equal(await page.locator("#behavior-log-query").isVisible(), true);
    await section(page, "settings");
    assert.equal(await page.locator("[data-autonomy-scope]").count(), 0);
    await revealField(page, "autonomy_qq_ids");
    await page.locator("#config-autonomy_qq_ids").fill("20002");
    await page.locator("#config-autonomy_qq_ids-suggestions").selectOption("10001");
    assert.equal(await page.locator("#config-autonomy_qq_ids").inputValue(), "20002, 10001");
    await page.locator("#config-autonomy_qq_group_ids").fill("30003，40004");
    await revealField(page, "behavior_style");
    await page.locator("#config-behavior_style").selectOption("gentle");
    await page.locator("#config-behavior_random_min_minutes").fill("120");
    await page.locator("#config-behavior_random_max_minutes").fill("300");
    await revealField(page, "behavior_provider_id");
    await page.locator("#config-behavior_provider_id").selectOption("multi_api_router:api_upstream_20");
    await page.locator("#save").click();
    await page.getByText("已保存到原生配置。", { exact: true }).waitFor();
    const calls = await page.evaluate(() => window.__fixture.calls.filter(call => call.method === "POST"));
    assert.equal(calls.filter(call => call.path === "console/config").length, 1);
    assert.equal(calls.filter(call => call.path === "console/action").length, 0);
    await page.reload(); await page.locator("#content[aria-busy=false]").waitFor();
    await revealField(page, "autonomy_qq_ids");
    assert.equal(await page.locator("#config-autonomy_qq_ids").inputValue(), "20002, 10001");
    assert.equal(await page.locator("#config-autonomy_qq_group_ids").inputValue(), "30003，40004");
    await revealField(page, "behavior_style");
    assert.equal(await page.locator("#config-behavior_style").inputValue(), "gentle");
    await revealField(page, "behavior_provider_id");
    assert.equal(await page.locator("#config-behavior_provider_id").inputValue(), "multi_api_router:api_upstream_20");
    await context.close();
  });
  await caseRun("配置简述、问号示例、ESC焦点、缩进和模块切换保留草稿", async () => {
    const { context, page } = await open("native-dto");
    await section(page, "settings"); await revealField(page, "nap_start");
    assert.equal(await page.locator("#config-records").isVisible(), false);
    assert.equal(await page.locator('[data-settings-jump="night"]').getAttribute("aria-expanded"), "true");
    const helpKeys = await page.locator("#settings [data-config-help]").evaluateAll(fields => fields.map(field => field.dataset.configHelp));
    assert.equal(new Set(helpKeys).size, helpKeys.length);
    assert.ok(helpKeys.every(key => [...nativeDTO.config.fields, ...nativeDTO.config.readonly].some(field => field.key === key)));
    assert.equal(await page.locator("#config-night_block_chat,#config-sleep_at,#config-memory_mode,#config-autonomy_scopes").count(), 0);
    assert.equal(await page.locator("#config-nap_start").evaluate(el => el.closest(".field").dataset.level), "2");
    const help = page.locator('[data-config-help="autonomy_qq_ids"]');
    await revealField(page, "autonomy_qq_ids");
    await help.click();
    assert.equal(await page.locator("#config-help-dialog").isVisible(), true);
    assert.match(await page.locator("#config-help-dialog").textContent(), /12345678/);
    await page.keyboard.press("Escape");
    assert.equal(await page.locator("#config-help-dialog").isVisible(), false);
    assert.equal(await help.evaluate(node => node === document.activeElement), true);
    await page.locator("#config-autonomy_qq_ids").fill("bad");
    assert.equal(await page.locator("#save").isDisabled(), true);
    await page.locator("#config-autonomy_qq_ids").fill("12345678");
    await section(page, "overview");
    await section(page, "settings"); await revealField(page, "autonomy_qq_ids");
    assert.equal(await page.locator("#config-autonomy_qq_ids").inputValue(), "12345678");
    await page.locator('[data-settings-jump="memory"]').click();
    assert.equal(await page.locator('[data-settings-jump="memory"]').getAttribute("aria-expanded"), "true");
    await context.close();
  });
  await caseRun("全局人格视图、共享开关单次保存与普通分区不出现配置", async () => {
    const { context, page } = await open();
    assert.equal(await page.locator("#view-scope, #context, #change-reason").count(), 0);
    await section(page, "settings");
    await revealField(page, "persona_shared_state");
    await page.locator("#config-persona_shared_state").check();
    await revealField(page, "energy_reply_cost");
    await page.locator("#config-energy_reply_cost").fill("4.1");
    await page.locator("#save").click();
    await page.getByText("已保存到原生配置。", { exact: true }).waitFor();
    const writes = await page.evaluate(() => window.__fixture.calls.filter(call => call.path === "console/config"));
    assert.equal(writes.length, 1);
    assert.deepEqual(writes[0].payload.patch, { persona_shared_state: true, energy_reply_cost: 4.1 });
    assert.equal(writes[0].payload.context_id, "");
    await page.locator("#refresh").click(); await page.locator("#content[aria-busy=false]").waitFor();
    assert.equal(await page.locator("#config-energy_reply_cost").inputValue(), "4.1");
    assert.equal(await page.locator("#config-persona_shared_state").isChecked(), true);
    await section(page, "overview");
    assert.equal(await page.locator("[data-emotion-spectrum]").count(), 1);
    assert.equal(await page.locator("#settings").isVisible(), false);
    await section(page, "persona");
    await page.locator("#persona-picker").selectOption("fixture-persona-b");
    await page.getByRole("button", { name: "查看", exact: true }).click(); await page.locator("#content[aria-busy=false]").waitFor();
    const last = await page.evaluate(() => window.__fixture.calls.filter(call => call.path === "console/state").at(-1));
    assert.equal(last.payload.persona_id, "fixture-persona-b"); assert.equal(last.payload.view_scope, "global");
    assert.equal(last.payload.context_id, undefined);
    await context.close();
  });
  await caseRun("审计UI收敛：运行状态摘要、记忆配置/能力拆分、单一设置入口与人格查看语义", async () => {
    for (const width of [1280, 390]) {
      const { context, page } = await open("normal", { viewport: { width, height: width === 390 ? 844 : 900 } });
      await section(page, "night");
      assert.equal(await page.locator('[data-operation="enable-sleep"]').count(), 0);
      const runtimePanel = page.locator('[data-night-panel="runtime"]');
      assert.equal(await runtimePanel.getAttribute("open"), "");
      const runtimeText = await runtimePanel.textContent();
      assert.match(runtimeText, /周期开始|尚无进行中的睡眠周期/);
      assert.doesNotMatch(runtimeText, /夜间疲劳开始|午休|赖床范围|聊天唤醒|时区/);
      const catchUpPanel = page.locator('[data-night-panel="catch-up"]');
      await catchUpPanel.locator("summary").click();
      assert.doesNotMatch(await catchUpPanel.textContent(), /功能开关|补答开关/);
      await section(page, "memory");
      assert.equal(await page.locator('[data-operation="memory-sync"]').count(), 0);
      const memoryText = await page.locator("#content").textContent();
      assert.match(memoryText, /运行能力/);
      assert.match(memoryText, /检索可用/);
      assert.match(memoryText, /写入可用/);
      assert.match(memoryText, /当前会话人格/);
      assert.match(memoryText, /设置入口/);
      await section(page, "experience");
      assert.deepEqual(await page.getByRole("tab").allTextContents(), ["日记", "梦境"]);
      assert.equal(await page.locator("#settings").isVisible(), false);
      await section(page, "persona");
      assert.match(await page.locator("#content").textContent(), /仅影响本页/);
      assert.equal(await page.getByRole("button", { name: "查看", exact: true }).count(), 1);
      await section(page, "settings");
      const pageText = await page.locator("#content").textContent() + await page.locator("#settings").textContent();
      assert.match(pageText, /原生配置在底部/);
      assert.doesNotMatch(pageText, /所有更改统一保存|一份原生配置，一次保存/);
      await context.close();
    }
  });
  await caseRun("情绪谱缺失投影不补造、TA不读日记与日梦二级键盘", async () => {
    const { context, page } = await open("missing-baseline");
    assert.equal(await page.locator(".ta-emotion-word").textContent(), "平静而关切");
    assert.deepEqual(await page.locator("[data-emotion-spectrum] [data-value]").evaluateAll(
      items => [...new Set(items.map(item => item.dataset.value))]), ["uncollected"]);
    assert.equal(await page.locator('[data-section="emotion"]').count(), 0);
    const recordCalls = await page.evaluate(() => window.__fixture.calls.filter(call => call.path === "console/records"));
    assert.equal(recordCalls.length, 0);
    await section(page, "experience");
    await page.getByRole("tab", { name: "日记", exact: true }).focus();
    await page.keyboard.press("ArrowRight");
    await page.locator("#record-body[aria-busy=false]").waitFor();
    assert.equal(await page.getByRole("tab", { name: "梦境", exact: true }).getAttribute("aria-selected"), "true");
    assert.equal(await page.evaluate(() => document.activeElement.id), "experience-tab-dream");
    await page.keyboard.press("Home");
    assert.equal(await page.getByRole("tab", { name: "日记", exact: true }).getAttribute("aria-selected"), "true");
    assert.equal(await page.getByRole("tab", { name: "设置", exact: true }).count(), 0);
    await context.close();
  });
  await caseRun("关系200裁剪、平台同号、键盘选择、拖动缩放暂停与搜索表10", async () => {
    const { context, page } = await open();
    await section(page, "relationships");
    assert.equal(await page.locator(".graph-person").count(), 200);
    assert.equal(await page.locator("[data-relationship-id]").count(), 10);
    assert.match(await page.locator("#relationship-body").textContent(), /图中 200 人 · 列表匹配 217 人/);
    const ids = await page.locator(".graph-person").evaluateAll(items => items.slice(0, 2).map(item => item.dataset.nodeId));
    assert.notEqual(ids[0], ids[1]);
    const first = page.locator(".graph-person").first();
    await first.focus(); await page.keyboard.press("Enter");
    assert.equal(await page.locator(".graph-detail").isVisible(), true);
    assert.equal(await page.locator(".graph-detail input,.graph-detail textarea,.graph-detail form").count(), 0);
    await page.getByRole("button", { name: "暂停布局", exact: true }).click();
    assert.equal(await page.locator(".relationship-graph").getAttribute("data-layout"), "stopped");
    const initial = await first.locator("..").getAttribute("transform");
    const box = await first.boundingBox();
    await page.mouse.move(box.x + box.width / 2, box.y + box.height / 2);
    await page.mouse.down(); await page.mouse.move(box.x + box.width / 2 + 40, box.y + box.height / 2 + 20, { steps: 5 }); await page.mouse.up();
    assert.notEqual(await first.locator("..").getAttribute("transform"), initial);
    await page.getByRole("button", { name: "放大", exact: true }).click();
    assert.match(await page.locator(".relationship-graph > g").getAttribute("transform"), /scale\(1.2\)/);
    await page.getByRole("button", { name: "复位视图", exact: true }).click();
    await page.locator("#relationship-query").fill("10109");
    await page.getByRole("button", { name: "查找关系", exact: true }).click();
    await page.locator("#relationship-body[aria-busy=false]").waitFor();
    assert.equal(await page.locator(".graph-person").count(), 1);
    await page.locator("[data-relationship-id]").getByRole("button", { name: "查看", exact: true }).click();
    assert.equal(await page.evaluate(() => document.activeElement.tagName), "H2");
    assert.match(await page.locator(".graph-detail").textContent(), /10109/);
    await context.close();
  });
  await caseRun("关系三轴分散、双主题手机与旋转边界", async () => {
    for (const width of [390, 1280]) for (const theme of ["light", "dark"]) {
      const { context, page } = await open("normal", { viewport: { width, height: 900 } });
      await page.locator(`[data-theme-choice="${theme}"]`).click();
      await section(page, "relationships");
      const measure = () => page.locator(".relationship-graph").evaluate(svg => {
        const points = [...svg.querySelectorAll(".graph-person")].map(circle => {
          const [, x, y] = circle.parentElement.getAttribute("transform").match(/translate\(([^ ]+) ([^)]+)\)/);
          const group = circle.parentElement;
          return { x: Number(x), y: Number(y), r: Number(circle.getAttribute("r")),
            mx: Number(group.dataset.modelX), my: Number(group.dataset.modelY), z: Number(group.dataset.modelZ) };
        });
        return {
          gap: Math.min(...points.map(p => Math.hypot(p.mx - 360, p.my - 210, p.z))),
          spacing: Math.min(...points.flatMap((p, i) => points.slice(i + 1).map(q => Math.hypot(p.mx - q.mx, p.my - q.my, p.z - q.z)))),
          depth: Math.max(...points.map(p => p.z)) - Math.min(...points.map(p => p.z)),
          width: Math.max(...points.map(p => p.x)) - Math.min(...points.map(p => p.x)),
          height: Math.max(...points.map(p => p.y)) - Math.min(...points.map(p => p.y)),
          radius: Math.max(...points.map(p => p.r)),
          center: ["cx", "cy"].map(k => Number(svg.querySelector(".graph-center").getAttribute(k))),
        };
      });
      const geometry = await measure();
      assert.deepEqual(geometry.center, [360, 210]);
      assert.ok(geometry.gap >= 67.9 && geometry.spacing >= 19.5, JSON.stringify(geometry));
      assert.ok(geometry.width > 200 && geometry.height > 200 && geometry.depth > 150 && geometry.radius < 6.1, JSON.stringify(geometry));
      assert.equal(await page.locator(".graph-peer-edge").count(), 12);
      report.performance.push({ width, theme, relationship_geometry: geometry });
      if (width === 1280 && theme === "light") {
        const first = page.locator(".graph-person").first();
        const box = await first.boundingBox(), center = await page.locator(".graph-center").boundingBox();
        await page.mouse.move(box.x + box.width / 2, box.y + box.height / 2);
        await page.mouse.down(); await page.mouse.move(center.x + center.width / 2, center.y + center.height / 2, { steps: 5 }); await page.mouse.up();
        assert.equal(await page.locator(".graph-detail").isVisible(), false, "拖动不打开详情");
        const dragged = await measure();
        assert.ok(dragged.gap >= 67.9 && dragged.spacing >= 19.5, JSON.stringify(dragged));
      }
      await context.close();
    }
  });
  await caseRun("ID图含一跳邻居而表只含目标；翻页保留相机和节点", async () => {
    const { context, page } = await open("relation-scope");
    await section(page, "relationships");
    await page.getByRole("button", { name: "暂停布局", exact: true }).click();
    await page.getByRole("button", { name: "拖拽旋转", exact: true }).click();
    const point = page.locator('.graph-person[data-node-id="fixture-persona/qq/10001"]').locator("..");
    const position = await point.getAttribute("transform");
    await page.locator("#relationship-body .pager").getByRole("button", { name: "下一页", exact: true }).click();
    await page.locator("#relationship-body[aria-busy=false]").waitFor();
    assert.equal(await point.getAttribute("transform"), position);
    await page.locator("#relationship-platform").selectOption("qq");
    await page.locator("#relationship-query").fill("10001");
    await page.getByRole("button", { name: "查找关系", exact: true }).click();
    await page.locator("#relationship-body[aria-busy=false]").waitFor();
    assert.equal(await page.locator(".graph-person").count(), 2);
    assert.equal(await page.locator("[data-relationship-id]").count(), 1);
    assert.equal(await page.locator(".graph-peer-edge").count(), 1);
    assert.equal(await page.locator(".graph-focus").count(), 1);
    await page.locator('.graph-person[data-node-id="fixture-persona/qq/10002"]').focus(); await page.keyboard.press("Enter");
    // relation-scope 打开了画像编辑，详情里允许画像输入；这里只核对好感基础信息没有混进只读详情。
    assert.equal(await page.locator(".graph-detail #relationship-affinity,.graph-detail #relationship-note").count(), 0);
    assert.match(await page.locator(".graph-detail").textContent(), /10001/);
    await page.locator("[data-relationship-id]").getByRole("button", { name: "编辑", exact: true }).click();
    await page.locator("#relationship-note").fill("仅合成备注");
    await page.getByRole("button", { name: "保存基础信息" }).click();
    await page.locator("#relationship-body[aria-busy=false]").waitFor();
    await page.locator('.graph-person[data-node-id="fixture-persona/qq/10001"]').focus(); await page.keyboard.press("Enter");
    assert.match(await page.locator(".graph-detail").textContent(), /仅合成备注/);
    await context.close();
  });
  await caseRun("发送日志只显示历史情绪、目标和正文，缺失快照不补当前情绪", async () => {
    const { context, page } = await open("model-diagnostics");
    await section(page, "behavior");
    const first = page.locator(".behavior-log-table tbody tr").first();
    assert.equal(await first.locator("td").count(), 7);
    assert.equal(await first.locator("td").nth(2).textContent(), "主动行为");
    assert.equal(await first.locator("td").nth(3).textContent(), "开心、兴奋");
    assert.equal(await first.locator("td").nth(4).textContent(), "QQ号 10001");
    assert.equal(await first.locator("td").nth(5).locator("p.body").textContent(), "合成历史发送");
    assert.equal(await first.locator("td").nth(6).textContent(), "true");
    assert.equal(await page.locator(".behavior-log-table tbody tr").nth(1).locator("td").nth(3).textContent(), "未记录");
    assert.equal(await page.evaluate(() => window.__fixture.calls.filter(c => c.method === "POST").length), 0);
    await context.close();
  });
  await caseRun("人物线索与可展开依据、旧响应兼容", async () => {
    const { context, page } = await open();
    await section(page, "relationships");
    await page.locator('.graph-person[data-node-id="fixture-persona/qq/10001"]').focus(); await page.keyboard.press("Enter");
    const evidence = page.locator(".peer-relations details").first();
    assert.match(await evidence.textContent(), /朋友（推测）/);
    await evidence.locator("summary").click();
    assert.equal(await evidence.locator("blockquote").isVisible(), true);
    assert.match(await evidence.textContent(), /本人陈述.*聊天记录/s);
    assert.ok(await page.locator(".selected-edge").count() >= 2);
    await context.close();
    const legacy = await open("legacy-relationships");
    await section(legacy.page, "relationships");
    assert.equal(await legacy.page.locator(".graph-person").count(), 200);
    assert.equal(await legacy.page.locator(".graph-peer-edge").count(), 0);
    await legacy.context.close();
  });
  await caseRun("关系0.1好感、按分数固定、409草稿复核、同号另一平台不修改", async () => {
    const { context, page } = await open("relationship-conflict");
    await section(page, "relationships");
    await page.locator("[data-relationship-id]").first().getByRole("button", { name: "编辑", exact: true }).click();
    await page.locator("#relationship-affinity").fill("61.1");
    assert.equal(await page.locator("#relationship-frozen").count(), 0);
    await page.locator("#relationship-note").fill("合成备注");
    await page.getByRole("button", { name: "保存基础信息" }).click();
    await page.getByText(/关系版本已变化/).waitFor();
    assert.equal(await page.locator("#relationship-affinity").inputValue(), "61.1");
    assert.equal(await page.getByRole("button", { name: "保存基础信息" }).isDisabled(), true);
    await page.getByRole("button", { name: "读取最新关系并复核" }).click();
    await page.locator("#relationship-body[aria-busy=false]").waitFor();
    assert.equal(await page.locator("#relationship-affinity").inputValue(), "61.1");
    assert.equal(await page.locator("#relationship-note").inputValue(), "合成备注");
    await page.getByRole("button", { name: "保存基础信息" }).click();
    await page.locator("#relationship-body[aria-busy=false]").waitFor();
    await page.waitForFunction(() => document.querySelector('[data-relationship-id="fixture-persona/qq/10001"]')?.textContent.includes("61.1"));
    assert.match(await page.locator('[data-relationship-id="fixture-persona/bilibili/10001"]').textContent(), /43.0/);
    const writes = await page.evaluate(() => window.__fixture.calls.filter(call => call.path === "console/relationship"));
    assert.equal(writes.length, 2); assert.equal(writes[0].payload.expected_version, 0); assert.equal(writes[1].payload.expected_version, 1);
    assert.equal(writes[1].payload.score, 61.1); assert.equal(writes[1].payload.frozen, undefined);
    assert.equal(writes[1].payload.platform, "qq"); assert.equal(writes[1].payload.view_scope, undefined);
    const qq = page.locator('[data-relationship-id="fixture-persona/qq/10001"]');
    await qq.getByRole("button", { name: "查看", exact: true }).click();
    await page.getByText("随互动变化", { exact: true }).waitFor();
    await qq.getByRole("button", { name: "编辑", exact: true }).click();
    await page.locator("#relationship-affinity").fill("99.1");
    await page.getByRole("button", { name: "保存基础信息" }).click();
    await page.getByText("特殊关系，分数固定", { exact: true }).waitFor();
    await context.close();
  });
  await caseRun("关系未知写入跨分区不自动重试；精力五档24h筛选与分页", async () => {
    const { context, page } = await open("relationship-unknown");
    await section(page, "relationships");
    await page.locator("[data-relationship-id]").first().getByRole("button", { name: "编辑", exact: true }).click();
    await page.locator("#relationship-note").fill("合成unknown");
    await page.getByRole("button", { name: "保存基础信息" }).click();
    await page.getByText(/已禁止重复提交/).waitFor();
    await section(page, "overview"); await section(page, "relationships");
    await page.locator("[data-relationship-id]").first().getByRole("button", { name: "编辑", exact: true }).click();
    assert.equal(await page.getByRole("button", { name: "保存基础信息" }).isDisabled(), true);
    await section(page, "night");
    assert.equal(await page.locator("#content > .sub-tabs .status").count(), 5);
    assert.equal(await page.locator("[data-energy-id]").count(), 10);
    assert.equal(await page.locator(".energy-line").count(), 1);
    await page.locator("#energy-body").getByRole("button", { name: "下一页" }).click();
    await page.locator('[data-energy-id="energy-11"]').waitFor();
    await page.locator("#energy-kind").selectOption("recovery");
    await page.getByRole("button", { name: "筛选日志" }).click(); await page.locator("#energy-body[aria-busy=false]").waitFor();
    assert.equal(await page.locator("[data-energy-id]").count(), 3);
    const energyCall = await page.evaluate(() => window.__fixture.calls.filter(call => call.path === "console/energy").at(-1));
    assert.equal(energyCall.payload.event_type, "recovery"); assert.equal(energyCall.payload.page, 1);
    await context.close();
  });
  await caseRun("关系与精力空态/读取错误可恢复且不伪造", async () => {
    for (const scenario of ["empty", "relationships-error", "energy-error"]) {
      const { context, page } = await open(scenario);
      await section(page, "relationships");
      if (scenario === "empty") assert.equal(await page.locator(".graph-person").count(), 0);
      if (scenario === "relationships-error") assert.equal(await page.getByRole("button", { name: "重试读取关系" }).isVisible(), true);
      await section(page, "night");
      if (scenario === "empty") {
        assert.equal(await page.locator(".energy-line").count(), 0);
        assert.match(await page.locator("#energy-body").textContent(), /未采集/);
      }
      if (scenario === "energy-error") assert.equal(await page.getByRole("button", { name: "重试读取日志" }).isVisible(), true);
      await context.close();
    }
  });
  await caseRun("多owner精力分线、极值保留、表和轴使用同一IANA时区", async () => {
    const { context, page } = await open("energy-series", { timezoneId: "UTC" });
    await section(page, "night");
    assert.equal(await page.locator(".energy-line").count(), 2);
    assert.equal(await page.locator(".energy-range").count(), 23);
    assert.match(await page.locator(".energy-figure figcaption").textContent(), /分别连线/);
    const first = page.locator('[data-energy-id="energy-1"]');
    assert.match(await first.locator("td").first().textContent(), /18:00/);
    assert.match(await page.locator(".energy-chart").textContent(), /18:00/);
    await context.close();
  });
  await caseRun("本地预览入口、八区与三轴模块真实加载", async () => {
    const preview = process.env.UI_PREVIEW_URL || url;
    const { context, page } = await open();
    await page.goto(preview); await page.locator("#content[aria-busy=false]").waitFor();
    assert.equal(await page.locator("[data-section]").count(), navigation.length);
    await section(page, "relationships");
    assert.equal(await page.locator(".graph-person").count(), 200);
    const entries = await page.evaluate(() => performance.getEntriesByType("resource").map(item => item.name));
    assert.ok(entries.some(name => new URL(name).pathname.endsWith("/charts/relationships.mjs")));
    assert.ok(entries.some(name => new URL(name).pathname.endsWith("/charts/force3d.mjs")));
    await context.close();
  });
  await caseRun("200节点1秒内交互、最多2秒布局、隐藏停止与按需模块", async () => {
    const { context, page } = await open("normal", { reducedMotion: "no-preference" });
    const initial = await page.evaluate(() => performance.getEntriesByType("resource").some(item => item.name.includes("vendor/d3-force")));
    assert.equal(initial, false);
    const started = Date.now(); await section(page, "relationships");
    const elapsed = Date.now() - started;
    report.performance.push({ nodes: 200, interactive_ms: elapsed });
    assert.ok(elapsed < 1000, `关系交互 ${elapsed}ms`);
    await page.locator('.relationship-graph[data-layout="stopped"]').waitFor({ timeout: 2600 });
    await page.getByRole("button", { name: "暂停布局", exact: true }).click();
    await page.getByRole("button", { name: "继续布局", exact: true }).click();
    await page.evaluate(() => {
      Object.defineProperty(document, "hidden", { configurable: true, value: true });
      document.dispatchEvent(new Event("visibilitychange"));
    });
    assert.equal(await page.locator(".relationship-graph").getAttribute("data-layout"), "stopped");
    await section(page, "overview");
    assert.equal(await page.locator(".relationship-graph").count(), 0);
    await context.close();
  });
  await caseRun("点击圆扩散480ms、ViewTransition与fallback、快速合并与reduced", async () => {
    for (const fallback of [false, true]) {
      const { context, page } = await open("normal", { reducedMotion: "no-preference" }, () => {
        window.__motion = [];
        const original = Element.prototype.animate;
        Element.prototype.animate = function(frames, options) {
          window.__motion.push({ frames, duration: options.duration, pseudo: options.pseudoElement });
          return original.call(this, frames, options);
        };
      });
      if (fallback) await page.evaluate(() => { document.startViewTransition = undefined; });
      const buttonBox = await page.locator('[data-theme-choice="dark"]').boundingBox();
      await page.locator('[data-theme-choice="dark"]').click();
      await page.locator('html:not([data-le-transition])').waitFor();
      assert.equal(await page.locator("html").getAttribute("data-le-theme"), "dark");
      const motion = await page.evaluate(() => window.__motion);
      assert.equal(motion[0].duration, 480);
      assert.match(motion[0].frames.clipPath[0], /circle\(0px at /);
      const center = motion[0].frames.clipPath[0].match(/at ([\d.]+)px ([\d.]+)px/);
      assert.ok(Math.abs(Number(center[1]) - buttonBox.x - buttonBox.width / 2) < 2);
      report.motion.push({ fallback, ...motion[0] });
      await page.locator('[data-theme-choice="light"]').click();
      await page.locator('[data-theme-choice="dark"]').click();
      await page.locator('[data-theme-choice="light"]').click();
      await page.locator('html:not([data-le-transition])').waitFor();
      assert.equal(await page.locator("html").getAttribute("data-le-theme"), "light");
      assert.equal(await page.locator(".theme-cover").count(), 0);
      await page.emulateMedia({ reducedMotion: "reduce" });
      const count = await page.evaluate(() => window.__motion.length);
      await page.locator('[data-theme-choice="dark"]').click();
      assert.equal(await page.evaluate(() => window.__motion.length), count);
      assert.equal(await page.locator("html").getAttribute("data-le-theme"), "dark");
      await context.close();
    }
    const { context, page } = await open("normal", { reducedMotion: "no-preference" }, () => {
      const start = document.startViewTransition.bind(document);
      document.startViewTransition = callback => {
        const native = start(callback);
        const held = new Promise(resolve => { window.__releaseTeardown = resolve; });
        const finished = native.finished.then(() => { window.__nativeFinished = true; return held; });
        return { ready: native.ready, finished, skipTransition: () => native.skipTransition() };
      };
    });
    await page.locator('[data-theme-choice="dark"]').click();
    await page.waitForFunction(() => window.__nativeFinished === true);
    assert.equal(await page.locator("html").getAttribute("data-le-transition"), "running");
    await page.evaluate(() => window.__releaseTeardown());
    await page.locator('html:not([data-le-transition])').waitFor();
    await page.locator('[data-section="persona"]').click();
    assert.equal(await page.locator("#section-title").textContent(), "人格");
    await context.close();
  });
} finally {
  report.completed_at = new Date().toISOString();
  report.preview_url = process.env.UI_PREVIEW_URL || null;
  report.source_sha256_after = {};
  for (const name of Object.keys(report.source_sha256)) {
    const source = await readFile(new URL(`../../pages/livingemotion/${name}`, import.meta.url));
    report.source_sha256_after[name] = createHash("sha256").update(source).digest("hex");
  }
  report.ui_source_stable = Object.keys(report.source_sha256).every(name =>
    report.source_sha256[name] === report.source_sha256_after[name]);
  report.dto_sources_after = {};
  for (const name of Object.keys(nativeDTOEvidence.sources_sha256)) {
    const source = await readFile(new URL(`../../${name}`, import.meta.url));
    report.dto_sources_after[name] = createHash("sha256").update(source).digest("hex");
  }
  report.dto_source_stable = Object.keys(nativeDTOEvidence.sources_sha256).every(name =>
    report.dto_sources_after[name] === nativeDTOEvidence.sources_sha256[name]);
  report.passed = report.cases.every(item => item.passed) && !report.pageErrors.length &&
    !report.externalRequests.length && report.ui_source_stable && report.dto_source_stable;
  await writeFile(new URL("browser-results.json", evidence), `${JSON.stringify(report, null, 2)}\n`);
  await browser.close();
  await new Promise(resolve => server.close(resolve));
  console.log(`合成浏览器检查：${report.cases.filter(item => item.passed).length}/${report.cases.length}；异常 ${report.pageErrors.length}；外联 ${report.externalRequests.length}`);
  if (!report.passed) process.exitCode = 1;
}
