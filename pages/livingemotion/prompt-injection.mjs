import { node, button } from "./dom.mjs";
import { t } from "./i18n.mjs?v=relationship-dialogue-20261210";

const invalidText = value => Array.from(value).some(c => c.length === 1 &&
  c.charCodeAt(0) >= 0xD800 && c.charCodeAt(0) <= 0xDFFF);

function renderCharacter(section, state, catalog, updateControls) {
  const value = key => Object.hasOwn(state.draft, key) ? state.draft[key] : state.data.config.values[key];
  const article = node("article", undefined, "prompt-entry");
  article.dataset.promptStem = "character";
  const label = node("label", "人物性格", "prompt-switch");
  const toggle = node("input"); toggle.type = "checkbox"; toggle.id = "config-character_prompt_enabled";
  toggle.dataset.editable = "true";
  label.htmlFor = toggle.id; label.append(toggle);
  const select = node("select"); select.id = "config-character_preset"; select.setAttribute("aria-label", "人物性格预置");
  select.dataset.editable = "true";
  for (const [key, item] of Object.entries(catalog.characters)) {
    const option = node("option", item.label); option.value = key; select.append(option);
  }
  const area = node("textarea"); area.id = "config-character-text"; area.rows = 8; area.spellcheck = false;
  area.dataset.editable = "true";
  area.setAttribute("aria-label", "人物性格文字");
  const count = node("p", undefined, "micro"); count.id = area.id + "-count"; area.setAttribute("aria-describedby", count.id);
  function edit(key, val) {
    if (val === state.data.config.values[key]) delete state.draft[key];
    else state.draft[key] = val;
  }
  function edits() { try { return JSON.parse(value("character_preset_texts") || "{}"); } catch { return {}; } }
  function selected() {
    return select.value === "custom" ? value("character_custom_text") || "" :
      edits()[select.value] ?? catalog.characters[select.value].text;
  }
  function paint() {
    const size = Array.from(area.value).length;
    const bad = size > catalog.character_max_chars || invalidText(area.value) || (toggle.checked && !area.value.trim());
    const message = "最多10000字，开启时不能为空，不能含无效字符";
    area.setCustomValidity(bad ? message : "");
    if (bad) state.invalidFields.set("character_text", {value: area.value, message});
    else state.invalidFields.delete("character_text");
    count.textContent = `${size} / ${catalog.character_max_chars} 字${bad ? " · " + message : ""}`;
    area.placeholder = select.value === "custom" ? "由你填写人物性格" : "";
    updateControls();
  }
  function load() { area.value = selected(); paint(); }
  toggle.checked = value("character_prompt_enabled") === true;
  select.value = value("character_preset") || "sarcastic";
  toggle.addEventListener("change", () => { edit("character_prompt_enabled", toggle.checked); paint(); });
  select.addEventListener("change", () => { edit("character_preset", select.value); load(); });
  area.addEventListener("input", () => {
    if (select.value === "custom") edit("character_custom_text", area.value);
    else edit("character_preset_texts", JSON.stringify({...edits(), [select.value]: area.value}));
    paint();
  });
  article._syncPrompt = () => {
    toggle.checked = value("character_prompt_enabled") === true;
    const next = value("character_preset") || "sarcastic";
    if (select.value !== next) { select.value = next; load(); }
    else if (area !== document.activeElement) load();
    else paint();
  };
  article.append(label, select, area, count, button("恢复当前预置", () => {
      if (select.value === "custom") edit("character_custom_text", "");
      else { const next = {...edits()}; delete next[select.value]; edit("character_preset_texts", JSON.stringify(next)); }
      load();
    }));
  section.append(article); load();
}

export function renderPromptInjection(section, state, updateControls) {
  const catalog = state.data.config.prompt_injection;
  if (!catalog) {
    section.append(node("p", "提示词读取失败，请检查插件版本。", "empty"));
    return;
  }

  const readonly = node("details", undefined, "prompt-zone");
  readonly.open = false;
  const readonlySummary = node("summary", undefined, "prompt-zone-summary");
  readonlySummary.append(node("span", "预制", "prompt-zone-title"),
    node("span", "内置只读，不能改", "prompt-zone-tag"));
  readonly.append(readonlySummary);

  const coreRow = node("div", undefined, "prompt-heading");
  const coreLabel = node("label", "通用说明（只读）", "prompt-title");
  const coreToggle = node("input"); coreToggle.type = "checkbox"; coreToggle.id = "config-prompt_core_enabled";
  coreToggle.dataset.editable = "true";
  coreLabel.htmlFor = coreToggle.id;
  coreRow.append(coreLabel, coreToggle);
  const currentCore = () => Object.hasOwn(state.draft, "prompt_core_enabled") ? state.draft.prompt_core_enabled : state.data.config.values.prompt_core_enabled;
  coreToggle.checked = currentCore() !== false;
  coreToggle.addEventListener("change", () => {
    if (coreToggle.checked === state.data.config.values.prompt_core_enabled) delete state.draft.prompt_core_enabled;
    else state.draft.prompt_core_enabled = coreToggle.checked;
    updateControls();
  });
  coreLabel.dataset.promptStem = "core";
  coreLabel._syncPrompt = () => { coreToggle.checked = currentCore() !== false; };
  const coreArticle = node("article", undefined, "prompt-entry");
  coreArticle.append(coreRow);
  readonly.append(coreArticle);

  for (const item of [...catalog.shared || [], ...catalog.core || []]) {
    const article = node("article", undefined, "prompt-entry");
    article.append(node("h4", item.title), node("p", item.scope, "micro"),
      node("pre", item.text, "prompt-readonly"));
    readonly.append(article);
  }

  const custom = node("details", undefined, "prompt-zone");
  custom.open = true;
  const customSummary = node("summary", undefined, "prompt-zone-summary");
  customSummary.append(node("span", "通配", "prompt-zone-title"),
    node("span", "可自己改，打开才生效", "prompt-zone-tag"));
  custom.append(customSummary);
  if (catalog.characters) renderCharacter(custom, state, catalog, updateControls);

  for (const item of catalog.ordinary || []) {
    const enabledKey = item.stem + "_enabled", textKey = item.stem + "_text";
    const article = node("article", undefined, "prompt-entry");
    const toggle = node("input"); toggle.type = "checkbox";
    toggle.id = "config-" + enabledKey; toggle.dataset.key = enabledKey; toggle.dataset.editable = "true";
    const heading = node("div", undefined, "prompt-heading");
    const title = node("label", item.title, "prompt-title");
    title.htmlFor = toggle.id;
    heading.append(title);
    // 说明只在标题右侧问号里出现：悬浮看 title，点开显示浮层，不占用正文。
    let help = null;
    if (item.help) {
      const helpId = `prompt-help-${item.stem}`;
      help = node("div", item.help, "prompt-help-popover");
      help.id = helpId; help.hidden = true;
      help.setAttribute("role", "tooltip");
      const wrap = node("span", undefined, "prompt-help-wrap");
      const helpButton = button("?", () => {
        const expanded = helpButton.getAttribute("aria-expanded") !== "true";
        helpButton.setAttribute("aria-expanded", String(expanded));
        help.hidden = !expanded;
      }, "help-button prompt-help-button");
      helpButton.setAttribute("aria-label", t("查看{0}的说明", [item.title]));
      helpButton.setAttribute("aria-controls", helpId);
      helpButton.setAttribute("aria-expanded", "false");
      helpButton.title = item.help;
      wrap.append(helpButton);
      heading.append(wrap);
    }
    heading.append(toggle);
    const area = node("textarea"); area.rows = 5; area.spellcheck = false;
    area.id = "config-" + textKey; area.dataset.key = textKey; area.dataset.editable = "true";
    area.setAttribute("aria-label", item.title + " · 提示词");
    const count = node("p", undefined, "micro"); count.id = area.id + "-count";
    area.setAttribute("aria-describedby", count.id);
    const value = key => Object.hasOwn(state.draft, key) ? state.draft[key] : state.data.config.values[key];
    toggle.checked = value(enabledKey) === true;
    area.value = value(textKey) ?? item.default;
    function paint() {
      const size = Array.from(area.value).length;
      const invalid = size > catalog.max_chars || (toggle.checked && !area.value.trim());
      area.setCustomValidity(invalid ? "文本最多2000字，开启时不能为空" : "");
      if (invalid) state.invalidFields.set(textKey, { value: area.value, message: "文本最多2000字，开启时不能为空" });
      else state.invalidFields.delete(textKey);
      count.textContent = `${size} / ${catalog.max_chars} 字 · ${area.value === item.default ? "预置" : "自定义"}${invalid ? " · 文本最多2000字，开启时不能为空" : ""}`;
      updateControls();
    }
    function edit(key, val) {
      if (JSON.stringify(val) === JSON.stringify(state.data.config.values[key])) delete state.draft[key];
      else state.draft[key] = val;
      paint();
    }
    toggle.addEventListener("change", () => edit(enabledKey, toggle.checked));
    area.addEventListener("input", () => edit(textKey, area.value));
    article.append(heading);
    if (help) article.append(help);
    article.append(area, count, button("恢复预置", () => { area.value = item.default; edit(textKey, area.value); }));
    article.dataset.promptStem = item.stem;
    article._syncPrompt = () => {
      if (!Object.hasOwn(state.draft, enabledKey)) toggle.checked = state.data.config.values[enabledKey] === true;
      if (!Object.hasOwn(state.draft, textKey) && area !== document.activeElement) area.value = state.data.config.values[textKey] ?? item.default;
      paint();
    };
    custom.append(article); paint();
  }
  section.append(readonly, custom);
}

export function syncPromptInjection(root) {
  root.querySelectorAll("[data-prompt-stem]").forEach(article => article._syncPrompt?.());
}
