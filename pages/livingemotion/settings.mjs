import { t, locale, controlled, resource } from "./i18n.mjs?v=relationship-dialogue-20261210";
import { object, list, text, fieldValue, stageNames, DEFAULT_STAGE_NAMES } from "./model.mjs?v=relationship-dialogue-20261210";
import { fieldHelp, localizedFieldLabel } from "./config-resources.mjs?v=ta-omissions-20261205-r1";
import { node, button } from "./dom.mjs?v=eff0d6f932b0";
import { renderPromptInjection, syncPromptInjection } from "./prompt-injection.mjs?v=relationship-dialogue-20261210";
const labels = resource({
  context_emotions_enabled: t("委屈、受伤与害羞"),
  context_emotions_dimension: t("对象情绪维度"),
  relationship_special_description: t("独特关系说明"),
  relationship_stage_names: t("关系阶段自定义名称"), enabled: t("启用 livingEmotion"), mode: t("工作模式"), persona_mode: t("人格解析方式"), persona_id: t("原生人格"),
  relationship_stage_descriptions: t("关系阶段描述"),
  state_mode: t("情绪共享方式（全局共享 / 拆分独立）"), shared_state: t("情绪共享方式（全局共享 / 拆分独立）"), persona_shared_state: t("情绪共享方式（全局共享 / 拆分独立）"),
  state_shared: t("情绪共享方式（全局共享 / 拆分独立）"), state_scope_mode: t("情绪共享方式（全局共享 / 拆分独立）"),
  provider_id: t("默认生成模型"), livingmemory_enabled: t("使用 LivingMemory"), allow_sleep: t("允许 TA 睡眠"),
  timezone: t("本地 IANA 时区"), night_timezone: t("本地 IANA 时区"), residence_city: t("TA 住所城市"),
  home_city: t("TA 住所城市"), model_provider_id: t("默认生成模型"), emotion_model_enabled: t("模型细化情绪"),
  emotion_provider_id: t("情绪模型"), emotion_model_provider_id: t("情绪模型"), model_daily_limit: t("每日模型预算"),
  model_concurrency: t("模型并发上限"), model_token_budget: t("每日 Token 预算"),
  autonomy_enabled: t("允许主动找人"), autonomy_provider_id: t("主动行为模型"), group_enabled: t("允许群聊主动行为"),
  night_enabled: t("允许 TA 睡眠"), sleep_enabled: t("允许 TA 睡眠"),
  nap_start: t("午休开始"), nap_end: t("午休结束"), night_nap_start: t("午休开始"), night_nap_end: t("午休结束"),
  sleep_start: t("夜间疲劳开始"), sleep_end: t("夜间疲劳结束"), deep_sleep_at: t("沉睡时间"),
  wake_at: t("基础起床时间"), wake_time: t("基础起床时间"), sleep_time: t("夜间疲劳开始"),
  wake_mode: t("聊天唤醒规则"), wake_reply_limit: t("唤醒回复轮数"), wake_window_minutes: t("唤醒窗口"),
  wake_delay_min_minutes: t("赖床最短时间"), wake_delay_max_minutes: t("赖床最长时间"),
  energy_reply_cost: t("每次回复消耗"), energy_fatigue_per_minute: t("疲劳每分钟消耗"),
  energy_recovery_per_minute: t("每分钟恢复"), energy_max: t("精力上限（固定）"),
  energy_comfort_percent: t("清醒精力线"),
  energy_daytime_recovery_enabled: t("白天自动恢复精力"),
  recovery_follow_wake_at: t("补觉按起床时间截止"), recovery_max_minutes: t("补觉最长时长"),
  promise_enabled: t("记住答应过的事"), promise_max_active: t("同时追踪的承诺条数"),
  promise_max_depth: t("单条承诺最多拆几层"), promise_advance_limit: t("每轮最多推进几条"),
  promise_tick_seconds: t("承诺推进间隔"),
  promise_retry_limit: t("失败后自动重试次数"), promise_wait_timeout_hours: t("失败后最长等待"),
  weather_factor_enabled: t("天气影响情绪"), weather_poll_seconds: t("天气抓取间隔"),
  weather_transition_seconds: t("天气过渡时长"), weather_weight_scale: t("天气影响强度"),
  weather_stale_seconds: t("天气过期时间"), weather_forecast_days: t("预报天数"),
  weather_forecast_refresh_seconds: t("预报刷新间隔"),
  weather_window_start_hour: t("抓取窗口开始"), weather_window_end_hour: t("抓取窗口结束"),
  weather_degrade_after_failures: t("连续失败降级阈值"),
  weather_recover_after_successes: t("恢复所需成功次数"),
  night_energy_reply_cost: t("每次回复消耗"), night_energy_fatigue_per_minute: t("疲劳每分钟消耗"),
  night_energy_recovery_per_minute: t("每分钟恢复"),
  closing_enabled: t("睡前晚安"), closing_random: t("道别语随机生成"), closing_provider_id: t("收尾模型"),
  catchup_enabled: t("醒后阅读未读"), catchup_reply_enabled: t("醒后历史补答"), catchup_provider_id: t("补课模型"),
  diary_enabled: t("自动私人日记"), diary_provider_id: t("日记模型"), dream_enabled: t("自动梦境"),
  dream_provider_id: t("梦境模型"), memory_mode: t("记忆后端"), use_livingmemory: t("使用 LivingMemory"),
  memory_read: t("允许记忆检索"), memory_export: t("允许记忆写入"), memory_write: t("允许记忆写入"),
  embedding_provider_id: t("原生向量模型"), memory_embedding_provider_id: t("原生向量模型"),
});
const optionLabels = resource({
  active: t("参与表达与行动"), observe_only: t("只观察，不主动发言"), disabled: t("停用"), follow: t("跟随原生会话"),
  explicit: t("指定原生人格"), none: t("未启用"), local_lite: t("本地轻量记录"), local_vector: t("本地向量记忆"),
  external: "LivingMemory", chat: t("私聊可叫醒"), never: t("聊天不可叫醒"), both: t("私聊或群聊原生 @"),
  global: t("同一人格共享"), shared: t("同一人格共享"), persona_shared: t("同一人格共享"), scene: t("按真实会话独立"),
  context: t("按真实会话独立"), per_scene: t("按真实会话独立"),
  conversation: t("会话维度 · 各群和私聊独立"), user: t("用户维度 · 同一 QQ 互通"),
});
const groups = resource({ quick: t("快速开始"), persona: t("人格与状态模式"), emotion: t("情绪"), relationships: t("关系"),
  behavior: t("主动行为"), promise: t("承诺代办"), night: t("长夜"), experience: t("日记与梦境"), memory: t("记忆"),
  coupling: t("功能耦合") });
const quickKeys = new Set(["enabled", "mode", "persona_id", "timezone", "night_timezone", "model_provider_id",
  "residence_city", "home_city", "memory_mode", "use_livingmemory", "night_enabled", "sleep_enabled"]);
const advancedPattern = /budget|limit|threshold|concurrency|timeout|cooldown|retention|ttl|maximum|max_records|read|export|write|lead|backoff/;
const legacyKeys = new Set(["night_enabled", "night_block_chat", "sleep_at", "memory_mode",
  "memory_export", "night_policy_version", "autonomy_scopes", "night_schedule_enabled"]);
function orderedFields(fields) {
  const result = [], used = new Set();
  function add(field) {
    if (used.has(field.key)) return;
    used.add(field.key); result.push(field);
    fields.filter(child => child.parent === field.key && child.key !== field.key).forEach(add);
  }
  fields.filter(field => !fields.some(parent => parent.key === field.parent)).forEach(add);
  fields.forEach(add);
  return result;
}
// 「开始/结束」时间与「最少/最多」范围都收成一个配置项、两个输入框。
// kind：arrow 同日时间用「→」；nextday 固定跨午夜用「至次日」；
// dynamic 按输入判断是否跨到次日；range 是分钟区间用「–」并在标签下写清最少/最多。
const rangeMerges = [
  { start: "dnd_start", end: "dnd_end", label: "免打扰时间", kind: "arrow" },
  { start: "active_start", end: "active_end", label: "主动时段", kind: "arrow" },
  { start: "nap_start", end: "nap_end", label: "午休时间", kind: "arrow" },
  { start: "fatigue_start", end: "fatigue_end", label: "夜间疲劳时段", kind: "nextday",
    note: "结束为次日时间，跨午夜持续消耗。" },
  { start: "weather_window_start_hour", end: "weather_window_end_hour", label: "天气抓取窗口", kind: "dynamic",
    note: "结束早于开始按次日计算；相同表示全天抓取。" },
  { start: "emotion_quiet_start_hour", end: "emotion_quiet_end_hour", label: "情绪静默时段", kind: "dynamic",
    note: "结束早于开始按次日计算；相同表示关闭静默。" },
  { start: "lie_in_min_minutes", end: "lie_in_max_minutes", label: "赖床时长范围", kind: "range",
    note: "最少 – 最多，最少不能大于最多。" },
  { start: "behavior_random_min_minutes", end: "behavior_random_max_minutes", label: "随机等待时间范围", kind: "range",
    note: "最短 – 最长，最短不能大于最长。" },
];
// 把一个分区里成对的两行并成一行：左侧一个标签（及必要的方向说明），右侧两个输入框。
// 原来两条说明不删除，收进「?」气泡并留一份给读屏软件。
function mergeTimeRangeFields(section, selected, helpUi) {
  const { dialog, pairBody, dialogTitle, dialogDescription, dialogExample } = helpUi;
  for (const pair of rangeMerges) {
    const startField = selected.find(item => item.key === pair.start);
    const endField = selected.find(item => item.key === pair.end);
    const start = section.querySelector(`#config-${pair.start}`)?.closest(".field");
    const end = section.querySelector(`#config-${pair.end}`)?.closest(".field");
    if (!startField || !endField || !start || !end || start === end ||
        start.parentElement !== end.parentElement) continue;
    const startControl = start.children[1], endControl = end.children[1];
    if (!startControl || !endControl) continue;
    const row = node("div", undefined, "field field-range");
    row.dataset.level = start.dataset.level;
    row.dataset.range = pair.start;
    row.dataset.kind = pair.kind;
    if (start.dataset.parent) row.dataset.parent = start.dataset.parent;
    const textColumn = node("div", undefined, "field-range-text");
    const title = node("div", undefined, "field-title");
    const label = node("label", t(pair.label)); label.htmlFor = `config-${pair.start}`;
    const helpButton = button("?", () => {
      dialogTitle.textContent = t(pair.label);
      dialogDescription.hidden = true;
      dialogExample.hidden = true;
      pairBody.hidden = false;
      pairBody.replaceChildren();
      for (const item of [startField, endField]) {
        pairBody.append(node("h3", localizedFieldLabel(item)),
          node("p", fieldHelp(item, "details")),
          node("p", fieldHelp(item, "example"), "config-example"));
      }
      dialog.showModal();
    }, "config-help");
    helpButton.dataset.configHelp = pair.start;
    helpButton.setAttribute("aria-label", t("{0}：详细说明和示例", [t(pair.label)]));
    title.append(label, helpButton);
    textColumn.append(title);
    if (pair.note) textColumn.append(node("p", t(pair.note), "range-note"));
    // 读屏仍能读到两条原始说明；视觉上不占行高。
    const screenReaderText = node("div", undefined, "sr-only");
    for (const block of [start.children[0], end.children[0]]) {
      const hint = block?.querySelector(".hint");
      if (hint) screenReaderText.append(hint);
    }
    textColumn.append(screenReaderText);
    const controls = node("div", undefined, "field-range-controls");
    const separator = node("span", pair.kind === "nextday" ? t("至次日") : pair.kind === "range" ? "–" : "→",
      "field-range-sep");
    if (pair.kind === "arrow" || pair.kind === "range") separator.setAttribute("aria-hidden", "true");
    // 合并后只剩一个可见标签，两个输入框各自用原来的字段名做无障碍名称。
    const inputs = [];
    for (const [control, item] of [[startControl, startField], [endControl, endField]]) {
      const input = control.querySelector("input");
      if (input) {
        input.setAttribute("aria-label", localizedFieldLabel(item));
        inputs.push(input);
      }
    }
    if (pair.kind === "dynamic" && inputs.length === 2) {
      const [startInput, endInput] = inputs;
      const refresh = () => {
        const a = Number.parseInt(startInput.value, 10), b = Number.parseInt(endInput.value, 10);
        if (!Number.isFinite(a) || !Number.isFinite(b)) return;
        separator.textContent = b < a ? t("至次日") : b === a ? t("至") : "→";
      };
      startInput.addEventListener("input", refresh);
      endInput.addEventListener("input", refresh);
      refresh();
    }
    controls.append(startControl, separator, endControl);
    row.append(textColumn, controls);
    start.replaceWith(row);
    end.remove();
  }
}
const STYLE_SUMMARY_MAX = 2000;
const PERSONA_DESCRIPTION_CLAMP_CHARS = 60;
// 长夜：五个面板一次渲染好，页签只切可见性。容器高度按最高面板锁死，
// 这样切换时下面的内容不会被推上推下；停留的页签记在本地，下次打开还在这页。
const NIGHT_TAB_STORAGE = "livingemotion.night-tab";
// 插件页在宿主里是独立沙箱，localStorage 可能不可用；退化成页面内存，
// 至少保证切走再回来、自动刷新重建设置页时还停在同一页签。
let nightTabMemory = "";
let nightResizeBound = false;
function rememberNightTab(id) {
  nightTabMemory = id;
  try { localStorage.setItem(NIGHT_TAB_STORAGE, id); } catch (_) { /* 沙箱页面没有存储权限 */ }
}
function recallNightTab() {
  try { return localStorage.getItem(NIGHT_TAB_STORAGE) || nightTabMemory; } catch (_) { return nightTabMemory; }
}
function lockNightPanelHeight(wrap) {
  const panels = [...wrap.querySelectorAll(".night-panel")];
  if (!panels.length) return;
  const restore = wrap.style.position;
  wrap.style.position = "relative";
  let tallest = 0;
  for (const panel of panels) {
    const hidden = panel.hidden;
    if (hidden) {
      // 隐藏面板拿出来量一次：绝对定位，不参与布局，量完还原。
      panel.hidden = false;
      panel.style.visibility = "hidden";
      panel.style.position = "absolute";
      panel.style.top = "0";
      panel.style.left = "0";
      panel.style.right = "0";
    }
    tallest = Math.max(tallest, panel.getBoundingClientRect().height);
    if (hidden) {
      panel.hidden = true;
      panel.style.visibility = "";
      panel.style.position = "";
      panel.style.top = "";
      panel.style.left = "";
      panel.style.right = "";
    }
  }
  wrap.style.minHeight = `${Math.ceil(tallest)}px`;
  wrap.style.position = restore;
}
function setupNightTabs(section, order, cards) {
  const grid = section.querySelector(".settings-subsection-grid");
  if (!grid) return;
  const items = order.map(entry => ({
    id: text(entry?.id, ""), label: text(entry?.label, text(entry?.id, "")),
  })).filter(item => item.id && cards.get(item.id)?.parentElement);
  if (items.length < 2) return;
  const tablist = node("div", undefined, "night-tabs");
  tablist.setAttribute("role", "tablist");
  tablist.setAttribute("aria-label", t("长夜设置分页"));
  const panels = node("div", undefined, "night-panels");
  const tabs = new Map();
  for (const item of items) {
    const card = cards.get(item.id);
    card.hidden = true;
    card.inert = true;
    card.classList.add("night-panel");
    card.id = `night-panel-${item.id}`;
    card.setAttribute("role", "tabpanel");
    card.setAttribute("aria-labelledby", `night-tab-${item.id}`);
    // 页签已经写了面板名，卡片里不再重复一个标题。
    card.querySelector("h3")?.remove();
    const tab = button(item.label, () => {});
    tab.type = "button";
    tab.className = "night-tab";
    tab.id = `night-tab-${item.id}`;
    tab.setAttribute("role", "tab");
    tab.setAttribute("aria-selected", "false");
    tab.setAttribute("aria-controls", card.id);
    tab.dataset.nightTab = item.id;
    tab.tabIndex = -1;
    tabs.set(item.id, tab);
    tablist.append(tab);
    panels.append(card);
  }
  grid.replaceWith(tablist, panels);
  const activate = (id, focus) => {
    for (const [key, tab] of tabs) {
      const on = key === id;
      tab.setAttribute("aria-selected", String(on));
      tab.classList.toggle("is-active", on);
      tab.tabIndex = on ? 0 : -1;
      const panel = cards.get(key);
      panel.hidden = !on;
      panel.inert = !on;
    }
    if (focus) tabs.get(id)?.focus();
    lockNightPanelHeight(panels);
    rememberNightTab(id);
  };
  tablist.addEventListener("click", event => {
    const hit = event.target?.closest?.("[data-night-tab]");
    if (hit) activate(hit.dataset.nightTab, false);
  });
  tablist.addEventListener("keydown", event => {
    const keys = ["ArrowLeft", "ArrowRight", "Home", "End"];
    if (!keys.includes(event.key)) return;
    const list = [...tabs.keys()];
    const current = list.indexOf(document.activeElement?.dataset?.nightTab || "");
    let next = current < 0 ? 0 : current;
    if (event.key === "ArrowRight") next = (next + 1) % list.length;
    if (event.key === "ArrowLeft") next = (next - 1 + list.length) % list.length;
    if (event.key === "Home") next = 0;
    if (event.key === "End") next = list.length - 1;
    event.preventDefault();
    activate(list[next], true);
  });
  let stored = "";
  try { stored = recallNightTab(); } catch (_) { stored = ""; }
  activate(tabs.has(stored) ? stored : items[0].id, false);
  if (!nightResizeBound) {
    nightResizeBound = true;
    window.addEventListener("resize", () => {
      document.querySelectorAll(".night-panels").forEach(lockNightPanelHeight);
    });
  }
  // 字体晚到时高度会变，再量一次，避免锁定值偏小。
  document.fonts?.ready?.then(() => lockNightPanelHeight(panels)).catch(() => {});
}
// 只读人格说明：默认折叠 3 行，超长可展开；内容在 AstrBot 人格管理中编辑。
function personaDescriptionBlock(select, loader) {
  const holder = node("div", undefined, "persona-description-preview");
  const body = node("p", undefined, "persona-description-text");
  const meta = node("p", undefined, "persona-description-meta");
  const toggle = button(t("展开全文"), () => {
    const expanded = holder.classList.toggle("is-expanded");
    toggle.textContent = expanded ? t("收起") : t("展开全文");
    body.scrollTop = 0;
  }, "persona-description-toggle");
  toggle.hidden = true;
  holder.append(body, meta, toggle);
  function reset() {
    holder.classList.remove("is-expanded");
    toggle.hidden = true;
    toggle.textContent = t("展开全文");
    body.classList.remove("is-empty");
  }
  function empty(message) {
    body.textContent = message;
    body.classList.add("is-empty");
  }
  async function render() {
    const personaId = text(select.value, "");
    reset();
    meta.textContent = t("只读 · 在 AstrBot 人格管理中编辑");
    if (!personaId) {
      empty(t("跟随当前会话人格，说明随会话不同；保存后可在「人格」页查看。"));
      return;
    }
    empty(t("正在读取人格说明…"));
    try {
      const description = text(await loader(personaId), "");
      if (text(select.value, "") !== personaId) return;
      if (!description) {
        empty(t("该人格未填写说明。"));
        meta.textContent = t("0 字 · 在 AstrBot 人格管理中编辑，本页只读");
        return;
      }
      body.textContent = description;
      body.classList.remove("is-empty");
      meta.textContent = t("共 {0} 字 · 在 AstrBot 人格管理中编辑，本页只读", [String(description.length)]);
      toggle.hidden = description.length <= PERSONA_DESCRIPTION_CLAMP_CHARS;
    } catch (_) {
      if (text(select.value, "") !== personaId) return;
      empty(t("人格说明读取失败；不影响其他设置。"));
    }
  }
  select.addEventListener("change", render);
  void render();
  return holder;
}
// LivingEmotion 自己的风格摘要：不改宿主人格；留空即恢复「原生人格前缀」。
// 在途或已生成未保存的草稿：设置页重建（切页签、手动刷新）后接回同一个请求。
let styleDraftTask = null;
// 草稿失败只按错误码给提示，输入框内容保持不动。
function styleDraftFailure(error) {
  return {
    generation_in_progress: t("上一份草稿还在生成，请等它结束。"),
    validation_error: t("该人格没有可用的设定，无法生成。"),
    unavailable: t("模型不可用或生成失败，没有生成草稿。"),
    // 模型调用成功结束却没有正文（例如输出额度被用完）：和超时、模型不可用分开提示。
    empty_response: t("模型没有返回正文，没有生成草稿。可以换个模型再试。"),
    timeout: t("等待模型超时，没有生成草稿，可以重试。"),
  }[error?.code] || t("自动填写失败；请稍后重试。");
}
function styleSummaryBlock(select, styleApi, sessionPersona = "") {
  // 下拉框为空表示「跟随当前会话人格」，这与后端实际使用的人格一致，仍可读写摘要。
  const currentPersona = () => text(select.value, "") || sessionPersona;
  const holder = node("div", undefined, "style-summary-editor");
  const area = node("textarea", undefined, "style-summary-text");
  area.rows = 5;
  area.maxLength = STYLE_SUMMARY_MAX;
  area.spellcheck = false;
  area.placeholder = t("这里写 LivingEmotion 使用的人格风格；留空则使用原生人格前缀。");
  const meta = node("p", undefined, "style-summary-meta");
  const save = button(t("保存摘要"), () => submit());
  const reset = button(t("恢复默认"), () => submit(""));
  const draft = button(t("用主模型自动填写"), () => generate());
  const actions = node("div", undefined, "style-summary-actions");
  actions.append(draft, save, reset);
  holder.append(node("p", t("LivingEmotion 风格摘要"), "style-summary-title"),
    node("p", t("仅本插件使用，不改原生人格；留空恢复默认（原生人格前缀）。"), "hint"),
    area, meta, actions,
    node("p", t("「用主模型自动填写」会调用一次主模型，可能产生模型费用；生成的是草稿，点「保存摘要」后才生效。"), "hint"));
  area.disabled = save.disabled = draft.disabled = reset.disabled = true;
  // 未改动、或改空之后不允许保存：textarea 里显示的可能是「原生人格前缀」的
  // 回退内容，一旦点保存就会把这段回退文本固化成自定义摘要（线上踩过一次）。
  area.dataset.dirty = "false";
  let loading = null;
  function canSave() {
    return !area.disabled && area.dataset.dirty === "true" && area.value.trim().length > 0;
  }
  function setMeta(extra = "") {
    meta.textContent = t("{0} / {1} 字", [String(area.value.length), String(STYLE_SUMMARY_MAX)]) + " · " +
      (area.dataset.custom === "true" ? t("自定义摘要生效中") : t("未自定义，使用原生人格前缀")) + extra;
    save.disabled = !canSave();
  }
  // 回到可编辑：恢复默认只在有自定义摘要时可点，保存只在有改动且非空时可点。
  function idle() {
    area.disabled = draft.disabled = false;
    reset.disabled = area.dataset.custom !== "true";
    save.disabled = !canSave();
  }
  async function load() {
    const personaId = currentPersona();
    area.value = ""; area.dataset.custom = "false"; area.disabled = true;
    area.dataset.dirty = "false";
    save.disabled = reset.disabled = draft.disabled = true;
    // 换了人格就丢弃旧人格的草稿，结果不填进新人格的输入框。
    if (styleDraftTask && styleDraftTask.personaId !== personaId) styleDraftTask = null;
    if (!personaId) {
      meta.textContent = t("先选择人格，再编辑风格摘要。");
      return;
    }
    meta.textContent = t("正在读取风格摘要…");
    try {
      loading = styleApi.load(personaId);
      const data = await loading;
      if (currentPersona() !== personaId) return;
      area.value = text(data.text, "");
      area.dataset.custom = String(data.custom === true);
      area.dataset.dirty = "false";
      area.disabled = false;
      draft.disabled = false;
      reset.disabled = data.custom !== true;
      setMeta();
      // 接回在途或未保存的草稿：设置页重建不打断生成。
      if (styleDraftTask) await follow(styleDraftTask);
    } catch (_) {
      meta.textContent = t("风格摘要读取失败；不影响其他设置。");
    }
  }
  async function submit(forced) {
    const personaId = currentPersona();
    if (!personaId) return;
    const value = forced === undefined ? area.value : forced;
    // forced 为 undefined 才是「保存摘要」按钮：未改动或内容为空都不提交。
    if (forced === undefined && !canSave()) return;
    area.disabled = save.disabled = draft.disabled = reset.disabled = true;
    meta.textContent = t("正在保存…");
    try {
      const data = await styleApi.save(personaId, value);
      area.value = text(data.text, "");
      area.dataset.custom = String(data.custom === true);
      // 草稿已保存或被「恢复默认」覆盖，不再接回。
      styleDraftTask = null;
      setMeta(" · " + t("已保存"));
    } catch (_) {
      meta.textContent = t("风格摘要保存失败；请稍后重试。");
    } finally {
      area.dataset.dirty = "false";
      idle();
    }
  }
  async function follow(task) {
    const personaId = task.personaId;
    if (currentPersona() !== personaId) return;
    area.disabled = save.disabled = draft.disabled = reset.disabled = true;
    draft.textContent = t("用主模型自动填写");
    delete draft.dataset.confirm;
    meta.textContent = t("正在用主模型生成…");
    const outcome = await task.promise;
    // 读取摘要的响应可能比模型晚到：等它落定再填，避免草稿被读回的旧摘要覆盖。
    if (loading) await loading.catch(() => {});
    if (currentPersona() !== personaId) return;
    if (outcome.error) {
      styleDraftTask = null;
      idle();
      setMeta(" · " + styleDraftFailure(outcome.error));
      return;
    }
    // 只填进输入框当草稿：必须再点「保存摘要」才写入。
    area.value = text(outcome.data.text, "").slice(0, STYLE_SUMMARY_MAX);
    area.dataset.dirty = "true";
    idle();
    setMeta(" · " + t("已生成草稿，未保存"));
  }
  async function generate() {
    const personaId = currentPersona();
    if (!personaId || draft.disabled) return;
    // 有未保存的修改先确认：再点一次才覆盖，不用原生 confirm()。
    if (area.dataset.dirty === "true" && draft.dataset.confirm !== "true") {
      draft.dataset.confirm = "true";
      draft.textContent = t("覆盖未保存的修改？再点一次");
      return;
    }
    const task = { personaId };
    // 失败也走 resolve：接回同一个请求时不必再处理一次拒绝。
    task.promise = Promise.resolve().then(() => styleApi.draft(personaId))
      .then(data => ({ data }), error => ({ error }));
    styleDraftTask = task;
    await follow(task);
  }
  area.addEventListener("input", () => {
    area.dataset.dirty = "true";
    // 重新编辑后，之前的覆盖确认作废。
    if (draft.dataset.confirm) { delete draft.dataset.confirm; draft.textContent = t("用主模型自动填写"); }
    setMeta();
  });
  select.addEventListener("change", load);
  void load();
  return holder;
}
function setExpandedGroup(root, state, group, toggle = true) {
  // 先在 root 里找；settings 节点被宿主搬过位置时，退回到整篇文档再找一次。
  const pick = scope => [...scope.querySelectorAll("[data-task-group]")];
  const target = pick(root).find(section => section.dataset.taskGroup === group) ||
    pick(document).find(section => section.dataset.taskGroup === group);
  if (!target) {
    // 找不到分区说明渲染没走完；留一条线索，不再静默返回让人以为是点了没用。
    console.warn("[livingemotion] 找不到设置分组：", group,
      "已有分组：", pick(document).map(section => section.dataset.taskGroup));
    return;
  }
  state.expandedSettingsGroup = state.expandedSettingsGroup === group && toggle ? "" : group;
  const all = pick(document).filter(section => section.dataset.taskGroup);
  for (const section of all) {
    const expanded = section.dataset.taskGroup === state.expandedSettingsGroup;
    section.hidden = !expanded;
    section.inert = !expanded;
    section.setAttribute("aria-hidden", String(!expanded));
    section.classList.remove("settings-group-opening");
    const jump = [...root.querySelectorAll("[data-settings-jump]")]
      .find(button => button.dataset.settingsJump === section.dataset.taskGroup);
    jump?.setAttribute("aria-expanded", String(expanded));
    if (!expanded && section.contains(document.activeElement)) jump?.focus({ preventScroll: true });
  }
  if (state.expandedSettingsGroup) {
    target.hidden = false;
    target.inert = false;
    target.classList.remove("settings-group-opening");
    if (!matchMedia("(prefers-reduced-motion: reduce)").matches) {
      void target.offsetWidth;
      target.classList.add("settings-group-opening");
    }
  }
}
export function jumpToSettingsGroup(root, group, state) {
  if (state) setExpandedGroup(root, state, group, false);
}
function groupOf(field) {
  if (quickKeys.has(field.key)) return "quick";
  if (/persona|state_(?:shared|mode|scope)|shared_state/.test(field.key)) return "persona";
  if (/night|sleep|wake|nap|energy|closing|catchup/.test(field.key)) return "night";
  if (/memory|embedding|livingmemory/.test(field.key)) return "memory";
  if (/diary|dream|residence|home_city/.test(field.key)) return "experience";
  if (/relation|affinity/.test(field.key)) return "relationships";
  if (/autonomy|behavior|group/.test(field.key)) return "behavior";
  if (/^promise_/.test(field.key)) return "promise";
  return Object.hasOwn(groups, field.section) ? field.section : "emotion";
}
export function settingsGroups(fields, config) {
  const metadata = list(config.groups);
  if (!metadata.length) return Object.entries(groups).map(([id, label]) => ({
    id, label, fields: fields.filter(field => groupOf(field) === id),
  }));
  const used = new Set();
  const result = metadata.map(group => {
    const selected = list(group.field_keys).flatMap(key => {
      const field = fields.find(item => item.key === key);
      if (!field || used.has(key)) return [];
      used.add(key); return [field];
    });
    return { id: group.id, label: controlled(group.label), fields: selected };
  });
  const remaining = fields.filter(field => !used.has(field.key)).filter(field => {
    const target = result.find(group => group.id === field.section);
    if (!target) return true;
    target.fields.push(field); return false;
  });
  if (remaining.length) result.push({ id: "additional", label: t("其他高级设置"), fields: remaining });
  return result;
}
export function schedulePreview(values) {
  const minutes = value => typeof value === "string" && /^(?:[01]\d|2[0-3]):[0-5]\d$/.test(value) ?
    Number(value.slice(0, 2)) * 60 + Number(value.slice(3)) : null;
  const start = minutes(values.fatigue_start), deep = minutes(values.deep_sleep_at), wake = minutes(values.wake_at);
  if ([start, deep, wake].includes(null)) return t("作息时间未完整配置，不能计算预览。");
  const deepAt = deep < start ? deep + 1440 : deep;
  const wakeAt = wake <= start ? wake + 1440 : wake;
  if (deepAt >= wakeAt) return t("沉睡时间应位于夜间开始与基础起床之间，请核对跨午夜顺序。");
  const clock = value => `${value >= 1440 ? t("次日 ") : t("当日 ")}${String(Math.floor(value / 60) % 24).padStart(2, "0")}:${String(Math.floor(value) % 60).padStart(2, "0")}${value % 1 ? ":30" : ""}`;
  return t("本地 {0}：疲劳开始 {1} → 固定沉睡 {2} → 基础起床 {3}。实际起床加本周期赖床；清醒、恍惚和困按精力判断。", [text(values.timezone, t("时区未配置")), clock(start), clock(deepAt), clock(wakeAt)]);
}
// 「功能耦合」分组的状态表：谁在场、谁已启用。承诺代办不再单独列行，
// 它的行为完全由「是否与 LivingHello 耦合」决定。
// 数据来自后端 coupling DTO，纯展示，不在这里写任何行为。
function renderCouplingStatus(section, state) {
  const data = object(state.data && state.data.coupling);
  const items = list(data.items);
  const box = node("div", undefined, "coupling-status");
  box.append(node("p", t("这里显示真实的接入状态。与 LivingHello 已耦合时，承诺到点不会单独发消息，而是在下一轮回复里一并交付。"), "hint"));
  for (const item of items) {
    const row = node("div", undefined, "coupling-row");
    row.append(node("span", text(item.name, item.kind), "coupling-name"));
    const label = !item.connected ? t("未检测到")
      : item.effective ? t("已连接 · 已启用")
        : item.enabled ? t("已连接 · 未就绪") : t("已连接 · 未启用");
    row.append(node("span", label, "coupling-state"));
    if (item.reason) row.append(node("span", text(item.reason), "hint"));
    box.append(row);
  }
  section.append(box);
}

// 「已切到用户维度、历史未合并」的补合并入口；只在检测到待合并记录时显示。
function emotionMigrationNotice(migrationApi) {
  if (!migrationApi) return null;
  const box = node("div", undefined, "emotion-migration");
  const textLine = node("p", "", "hint");
  const action = button(t("立即合并历史情绪"), () => migrationApi.run(box), "primary");
  action.disabled = true;
  box.hidden = true;
  box.append(textLine, action);
  void Promise.resolve().then(() => migrationApi.preview()).then(preview => {
    if (!preview || preview.dimension !== "user" || !(preview.records > 0)) return;
    textLine.textContent = t("检测到 {0} 条历史会话情绪记录尚未合并，涉及 {1} 个账号。", [
      String(preview.records), String(preview.accounts)]);
    action.disabled = false;
    box.hidden = false;
  }).catch(() => { /* 读取失败不阻塞设置页；保存时仍会再次校验。 */ });
  return box;
}

export function renderSettings(root, state, options, updateControls, descriptionLoader, styleApi,
  migrationApi) {
  // 配置里 persona_id 为空表示跟随宿主当前会话人格，风格摘要仍需按该人格读写。
  const sessionPersona = text(state.data?.persona?.id ?? state.data?.selection?.persona_id, "");
  root.replaceChildren(); root.hidden = state.section !== "settings";
  if (root.hidden) return;
  if (!state.data.config.fields.some(field => field.key === "relationship_stage_names" || /^relationship_stage_\d+_name$/.test(field.key))) root.append(node("p", t("关系阶段命名尚未由宿主开放；默认名称仍按分数显示。"), "hint"));
  const fields = [...state.data.config.fields, ...list(state.data.config.readonly).filter(field =>
    field && !state.data.config.fields.some(item => item.key === field.key))].filter(field => !legacyKeys.has(field.key));
  const taskGroups = settingsGroups(fields, state.data.config).filter(group => group.fields.length || group.id === "night");
  const jumps = node("div", undefined, "settings-jumps"); jumps.setAttribute("role", "group");
  jumps.setAttribute("aria-label", t("展开模块配置"));
  if (state.expandedSettingsGroup == null ||
    (state.expandedSettingsGroup !== "" && !taskGroups.some(group => group.id === state.expandedSettingsGroup))) {
    state.expandedSettingsGroup = taskGroups.some(group => group.id === "quick_start") ? "quick_start" : taskGroups[0]?.id || "";
  }
  for (const group of taskGroups) {
    // 只建按钮，不在这里逐个挂监听：统一由 jumps 上的事件委托处理。
    // 这样即便按钮被重新渲染替换、或某个分组渲染中途出错，点击依然有效。
    const jump = node("button", group.label);
    jump.type = "button";
    jump.dataset.settingsJump = group.id;
    jump.setAttribute("aria-controls", `settings-group-${group.id}`);
    jump.setAttribute("aria-expanded", String(state.expandedSettingsGroup === group.id));
    jumps.append(jump);
  }
  // 事件委托：一次绑定，长期有效。用 closest 支持点到按钮内的文字节点。
  jumps.addEventListener("click", event => {
    const hit = event.target?.closest?.("[data-settings-jump]");
    if (!hit) return;
    event.preventDefault();
    setExpandedGroup(root, state, hit.dataset.settingsJump);
  });
  // 先攒着：等所有分区都建好再一起挂上去。这样某个分组建失败时，
  // 不会出现「按钮在那儿、却找不到对应分区」的死按钮。
  const builtSections = [];
  const dialog = node("dialog", undefined, "config-help-dialog");
  dialog.id = "config-help-dialog";
  dialog.setAttribute("aria-labelledby", "config-help-title");
  dialog.setAttribute("aria-describedby", "config-help-description");
  const dialogTitle = node("h2"); dialogTitle.id = "config-help-title";
  const dialogDescription = node("p"); dialogDescription.id = "config-help-description";
  const dialogExample = node("p", undefined, "config-example");
  // 成对字段共用一条说明：两条原始说明放在这里，替换单字段的说明区。
  const pairBody = node("div", undefined, "config-help-pairs");
  pairBody.hidden = true;
  const close = button(t("知道了"), () => dialog.close());
  dialog.append(node("p", t("配置说明"), "eyebrow"), dialogTitle, dialogDescription, pairBody,
    node("h3", t("填写与使用示例")), dialogExample, close);
  root.append(dialog);
  const previewText = node("p", schedulePreview({ ...state.data.config.values, ...state.draft }), "hint");
  previewText.id = "schedule-preview";
  if (!fields.length) root.append(node("p", t("宿主未提供可编辑字段，请检查原生配置能力。"), "empty"));
  for (const { id: group, label: title, fields: selected } of taskGroups) {
    if (!selected.length && group !== "night") continue;
    // 一个分组渲染失败（缺字段、宿主数据异常）不能连累其余分组：
    // 否则后面的分区节点建不出来，二级按钮点下去就找不到目标。
    try {
    const section = node("section", undefined, "settings-group"); section.dataset.taskGroup = group;
    section.id = `settings-group-${group}`;
    section.hidden = state.expandedSettingsGroup !== group;
    section.inert = section.hidden;
    section.setAttribute("aria-hidden", String(section.hidden));
    const heading = node("h2", title); heading.tabIndex = -1; section.append(heading);
    if (group === "prompt_injection") {
      renderPromptInjection(section, state, updateControls);
      builtSections.push(section);
      continue;
    }
    if (group === "coupling") renderCouplingStatus(section, state);
    // 「长夜」原来 27 个字段平铺，作息/唤醒/精力/补课/晚安混在一起看不清边界。
    // 后端给了每个字段的 subsection，这里按它拆成小卡片；其它分组保持原样。
    const subsectionOrder = list(object(state.data.config.subsections)[group]);
    const subsectionBodies = new Map();
    const subsectionCards = new Map();
    if (subsectionOrder.length) {
      const grid = node("div", undefined, "settings-subsection-grid");
      for (const entry of subsectionOrder) {
        const id = text(entry?.id, "");
        if (!id) continue;
        const card = node("section", undefined, "settings-subsection");
        card.dataset.subsection = id;
        card.setAttribute("aria-label", controlled(text(entry.label, id)));
        card.append(node("h3", text(entry.label, id), "settings-subhead"));
        const body = node("div", undefined, "settings-subsection-body");
        card.append(body);
        grid.append(card);
        subsectionBodies.set(id, body);
        subsectionCards.set(id, card);
      }
      section.append(grid);
    }
    const common = node("div"), advanced = node("details"); advanced.className = "advanced-settings";
    // 有二级分组时，普通字段进各自小卡片；没有分组的字段仍落在 common 里。
    if (subsectionBodies.size) common.hidden = true;
    advanced.append(node("summary", t("高级设置 · 预算、阈值与边界")));
    const advancedBody = node("div", undefined, "details-content"); advanced.append(advancedBody);
    for (const original of orderedFields(selected)) {
      const field = { ...original };
      if (/provider_id$/.test(field.key) || field.key === "persona_id") {
        const source = /embedding/.test(field.key) ? options.embedding_providers : options.chat_providers;
        // 原生字段随 state 刷新，优先于首屏缓存，避免模型名称退回旧标签。
        const choices = field.key === "persona_id" ? options.personas :
          field.type === "enum" && Array.isArray(field.options)
            ? field.options.filter(item => item?.value !== "") : source;
        if (Array.isArray(choices)) {
          field.type = "enum";
          // 留空项按字段区分：默认生成模型留空＝用宿主当前会话的聊天模型；其余模型字段留空＝沿用默认生成模型。
          field.options = [{ value: "", label: field.key === "persona_id" ? t("跟随当前会话人格") : /embedding/.test(field.key) ? t("待配置") : /^(model_)?provider_id$/.test(field.key) ? t("astrbot主聊天模型") : t("沿用默认生成模型") },
            ...choices.map(item => ({ value: item.value ?? item.id, label: item.name ?? item.label ?? item.id }))];
        } else if (Array.isArray(field.options)) field.type = "enum";
      }
      const value = Object.hasOwn(state.draft, field.key) ? state.draft[field.key] :
        Object.hasOwn(state.data.config.values, field.key) ? state.data.config.values[field.key] : field.value;
      const wrapper = node("div", undefined, "field");
      wrapper.dataset.level = String(Math.min(2, Math.max(0, Number(field.level) || 0)));
      if (field.parent) wrapper.dataset.parent = field.parent;
      const description = node("div"), id = `config-${field.key}`;
      const stageMatch = field.key.match(/^relationship_stage_(\d+)_name$/);
      const rawLabel = stageMatch ? `${Number(stageMatch[1]) === 10 ? "100" : `${Number(stageMatch[1]) * 10}–${Number(stageMatch[1]) * 10 + 9}`} · ${t("关系阶段自定义名称")}` : localizedFieldLabel(field);
      const label = node("label", labels[field.key] || rawLabel); label.htmlFor = id;
      const help = node("p", fieldHelp(field), "hint"); help.id = `${id}-help`;
      const labelRow = node("div", undefined, "field-title");
      const helpButton = button("?", () => {
        dialogTitle.textContent = label.textContent;
        dialogDescription.hidden = false;
        dialogExample.hidden = false;
        pairBody.hidden = true;
        dialogDescription.textContent = fieldHelp(field, "details");
        dialogExample.textContent = locale() !== "zh-CN" ? fieldHelp(field, "example") : text(field.example, t("当前值为“{0}”。按此项类型填写并保存，实际效果受相关模块开关影响。", [text(value)]));
        dialog.showModal();
      }, "config-help");
      helpButton.dataset.configHelp = field.key;
      helpButton.setAttribute("aria-label", t("{0}：详细说明和示例", [label.textContent]));
      labelRow.append(label, helpButton);
      description.append(labelRow, help);
      // 单位不再单独占一行：视觉上做成输入框后缀，读屏仍能读到“单位：X”。
      let unitId = "";
      if (field.unit) {
        unitId = `${id}-unit`;
        const unitText = node("span", t("单位：{0}", [controlled(text(field.unit))]), "sr-only");
        unitText.id = unitId;
        description.append(unitText);
      }
      let input;
      if (field.type === "enum") {
        input = node("select");
        for (const choice of list(field.options)) {
          if (!choice || !["string", "number", "boolean"].includes(typeof choice.value)) continue;
          const option = node("option", field.key === "memory_mode" && choice.value === "none" ? t("本地向量（待配置）") :
            optionLabels[choice.value] || text(choice.label, choice.value));
          option.value = String(choice.value); input.append(option);
        }
        if (!list(field.options).some(choice => choice?.value === value)) {
          const unknown = node("option", t("当前值：{0}", [text(value)])); unknown.value = ""; unknown.disabled = true; input.prepend(unknown);
          input.value = "";
        } else input.value = String(value);
      } else if (field.key === "dream_theme_pool") {
        input = node("textarea"); input.rows = 4; input.maxLength = 2000;
        try { input.value = JSON.parse(value).join("\n"); } catch (_) { input.value = text(value, ""); }
      } else {
        input = node("input");
        input.type = field.type === "boolean" ? "checkbox" : ["number", "integer", "float"].includes(field.type) ? "number" : "text";
        if (field.type === "boolean") input.checked = value === true;
        else input.value = text(value, "");
        input.maxLength = 2000;
        if (input.type === "number") {
          if (Number.isFinite(field.min)) input.min = String(field.min);
          if (Number.isFinite(field.max)) input.max = String(field.max);
          input.step = field.type === "integer" ? "1" : String(field.step || .1);
        }
      }
      if (field.key === "relationship_special_description") {
        const textarea = node("textarea"); textarea.rows = 4; textarea.maxLength = 1000;
        textarea.value = text(value, ""); input = textarea;
      }
      if (["relationship_stage_names", "relationship_stage_descriptions"].includes(field.key)) input.hidden = true;
      input.id = id; input.dataset.key = field.key;
      if (field.readonly) input.readOnly = true;
      input.setAttribute("aria-describedby", unitId ? `${help.id} ${unitId}` : help.id);
      // 布尔项右侧做成开关，行内说明收进「?」，让每条开关只占一行字高。
      if (field.type === "boolean") {
        input.setAttribute("role", "switch");
        wrapper.classList.add("field-switch");
        help.classList.add("sr-only");
      }
      if (field.key === "embedding_provider_id") {
        const reason = node("p", t("LivingMemory 已启用：向量模型由 LivingMemory 管理，本地原生向量模型暂不可编辑。当前值会保留，关闭 LivingMemory 后可继续使用。"), "hint");
        reason.id = `${id}-disabled-reason`;
        reason.dataset.livingmemoryReason = "";
        reason.hidden = true;
        reason.setAttribute("aria-live", "polite");
        description.append(reason);
        input.setAttribute("aria-describedby", `${help.id} ${reason.id}`);
      }
      input.dataset.editable = String(!field.readonly && !/energy_(max|cap)$/.test(field.key) &&
        state.data.capabilities.includes("config.write") && Object.hasOwn(state.data.config.values, field.key));
      if (state.invalidFields.has(field.key)) {
        const invalid = state.invalidFields.get(field.key);
        input.value = invalid.value; input.setCustomValidity(invalid.message); input.setAttribute("aria-invalid", "true");
      }
      input.addEventListener("input", () => {
        input.setCustomValidity(""); input.removeAttribute("aria-invalid");
        try {
          const next = fieldValue(field, input); state.invalidFields.delete(field.key);
          if (field.key === "relationship_stage_names") stageNames(next);
          if (["autonomy_qq_ids", "autonomy_qq_group_ids"].includes(field.key)) {
            const entries = input.value.split(/[\s,，;；、]+/).filter(Boolean);
            if (input.value.length > 2000 || new Set(entries).size > 100 ||
              entries.some(entry => !/^[1-9][0-9]{4,19}$/.test(entry))) {
              throw new Error(t("请输入5至20位QQ/群号，多个用逗号或空格分隔，最多100个。"));
            }
          }
          if (!Object.keys(state.draft).length) {
            state.baseRevision = state.data.config.revision; state.baseValues = { ...state.data.config.values };
          }
          if (next === state.data.config.values[field.key] || field.key === "relationship_stage_names" && stageNames(next).every(name => name === "") && !state.data.config.values[field.key]) delete state.draft[field.key];
          else state.draft[field.key] = next;
          state.configConflicts = state.configConflicts.filter(item => Object.hasOwn(state.draft, item.key))
            .map(item => ({ ...item, draft: state.draft[item.key] }));
          state.conflict = state.configConflicts.length > 0;
          previewText.textContent = schedulePreview({ ...state.data.config.values, ...state.draft });
          updateControls();
        } catch (error) {
          state.invalidFields.set(field.key, { value: input.value, message: error.message });
          input.setCustomValidity(error.message); input.setAttribute("aria-invalid", "true"); input.reportValidity(); updateControls();
        }
      });
      let control = input;
      if (field.key === "livingmemory_enabled") {
        // 勾选「使用 LivingMemory」后，右侧立即出现「手动同步当前人格记忆」。
        // 同步只读对方数据库，写入本地只读镜像；未勾选时按钮不可用。
        const sync = button(t("手动同步当前人格记忆"), () => {
          if (sync.disabled) return;
          root.dispatchEvent(new CustomEvent("livingemotion:memory-sync", { bubbles: true }));
        });
        sync.id = "memory-sync";
        sync.dataset.operation = "memory-sync";
        const enabledValue = Object.hasOwn(state.draft, "livingmemory_enabled")
          ? state.draft.livingmemory_enabled === true
          : state.data.config.values.livingmemory_enabled === true;
        sync.disabled = !enabledValue || !state.data.capabilities.includes("memory.sync");
        sync.dataset.needsLivingMemory = "true";
        sync.title = enabledValue ? t("读取当前人格在 LivingMemory 的全部记忆")
          : t("请先勾选并使用 LivingMemory，保存后可手动同步");
        const row = node("div", undefined, "inline-control");
        row.append(input, sync);
        control = row;
        const note = node("p", t("勾选后保存，即可在右侧手动把当前人格的全量记忆读进本插件；未勾选时按钮不可用。"), "hint");
        description.append(note);
        input.addEventListener("change", () => {
          sync.disabled = input.checked !== true || !state.data.capabilities.includes("memory.sync");
        });
      }
      if (["autonomy_qq_ids", "autonomy_qq_group_ids"].includes(field.key)) {
        const isGroup = field.key === "autonomy_qq_group_ids";
        input.placeholder = isGroup ? t("留空=所有已知QQ群；多个群号用逗号分隔") : t("输入QQ号码，多个用逗号分隔");
        const suggestions = node("select"); suggestions.id = `${id}-suggestions`;
        suggestions.dataset.editable = input.dataset.editable;
        suggestions.setAttribute("aria-label", isGroup ? t("从已知QQ群追加群号") : t("从已知QQ私聊追加号码"));
        const placeholder = node("option", isGroup ? t("下拉追加已知群号…") : t("下拉追加已知QQ…"));
        placeholder.value = ""; suggestions.append(placeholder);
        const sources = new Map(list(state.scopes?.contexts).filter(c =>
          c.platform === "qq" && c.view_scope === (isGroup ? "group" : "private") &&
          /^[1-9][0-9]{4,19}$/.test(isGroup ? c.scene_id : c.account_id)
        ).map(c => [isGroup ? c.scene_id : c.account_id, c]));
        for (const [number, scope] of sources) {
          const option = node("option", `${isGroup ? t("QQ群") : text(scope.nickname, "QQ")} · ${number}`);
          option.value = number; suggestions.append(option);
        }
        suggestions.addEventListener("change", () => {
          if (!suggestions.value) return;
          const numbers = new Set(input.value.split(/[\s,，;；、]+/).filter(Boolean));
          numbers.add(suggestions.value); input.value = [...numbers].join(", ");
          suggestions.value = ""; input.dispatchEvent(new Event("input", { bubbles: true }));
        });
        control = node("div", undefined, "number-list-control"); control.append(input, suggestions);
      }
      // 数值项的单位做进输入框右侧，替代原来单独一行的「单位：X」。
      if (field.unit && control === input) {
        const shell = node("div", undefined, "control-with-unit");
        const suffix = node("span", controlled(text(field.unit)), "unit-suffix");
        suffix.setAttribute("aria-hidden", "true");
        shell.append(input, suffix);
        control = shell;
      }
      wrapper.append(description, control);
      if (field.key === "context_emotions_dimension" &&
          state.data.config.values.context_emotions_dimension === "user") {
        const notice = emotionMigrationNotice(migrationApi);
        if (notice) wrapper.append(notice);
      }
      // 已经有二级分组的字段（长夜的五张卡），一律留在自己的卡片里：
      // 关键词（limit/read/lead 之类）只用来给「没有分组」的字段兜底，
      // 否则「唤醒回复轮数」会因为有 limit 被扔进高级设置，卡片里就少一项。
      const isAdvanced = !field.subsection &&
        (field.advanced || advancedPattern.test(field.key));
      // 先看二级分组：长夜里的字段进各自小卡片；其余回落到原来的 common / advanced。
      const bucket = !isAdvanced && field.subsection ? subsectionBodies.get(field.subsection) : null;
      // 记录这个字段最终落在哪个容器：人格说明、风格摘要要挂在同一处。
      let mounted;
      if (bucket) mounted = bucket;
      else if (isAdvanced) mounted = advancedBody;
      else mounted = common;
      if (group === "emotion" && field.key === "context_emotions_enabled") mounted.prepend(wrapper);
      else mounted.append(wrapper);
      if (!bucket && !isAdvanced) common.hidden = false;
      // 人格说明只读展示：内容来自宿主 personas.system_prompt，本页不写入。
      if (field.key === "persona_id") {
        if (typeof descriptionLoader === "function") {
          mounted.append(personaDescriptionBlock(input, descriptionLoader));
        }
        if (styleApi && typeof styleApi.load === "function" && typeof styleApi.save === "function") {
          mounted.append(styleSummaryBlock(input, styleApi, sessionPersona));
        }
      }
    }
    section.append(common);
    if (group === "emotion") {
      // 静默时段是两个数字，直接给一行人类能读的摘要，省得自己推算跨午夜。
      // 此处 section 尚未挂到 root，必须在 section 内查找输入框。
      const startInput = section.querySelector("#config-emotion_quiet_start_hour");
      const endInput = section.querySelector("#config-emotion_quiet_end_hour");
      if (startInput && endInput) {
        const summary = node("p", undefined, "hint");
        summary.id = "quiet-hours-preview";
        summary.dataset.quietHours = "";
        const hour = raw => {
          const value = Number.parseInt(raw, 10);
          return Number.isInteger(value) && value >= 0 && value <= 23 ? value : null;
        };
        const clock = value => `${String(value).padStart(2, "0")}:00`;
        const render = () => {
          const start = hour(startInput.value), end = hour(endInput.value);
          if (start == null || end == null) summary.textContent = t("静默时段请填写 0–23 的整数小时。");
          else if (start === end) summary.textContent = t("静默时段已关闭：全天都可能调用模型分析情绪。");
          else summary.textContent = t("静默时段（本地时区）：每天 {0} 不调用模型；本地情绪规则仍生效。", [
            start < end ? `${clock(start)}–${clock(end)}` : `${clock(start)}–${t("次日 ")}${clock(end)}`]);
        };
        render();
        for (const input of [startInput, endInput]) input.addEventListener("input", render);
        section.append(summary);
      }
    }
    if (group === "persona") {
      // 这两个选项经常被误解，写清楚「拆分 / 全局」到底影响什么。
      section.append(node("h3", t("拆分与全局的区别"), "settings-subhead"),
        node("p", t("拆分（取消勾选）：每个私聊账号、每个群各自记录并维护自己的情绪，情绪参与回复时互不影响。"), "hint"),
        node("p", t("全局（勾选）：私聊和群聊共享同一份人格情绪，任何会话的互动都会更新这同一份状态。"), "hint"),
        node("p", t("「工作模式」只决定要不要参与表达和行动；它不改情绪是否共享。"), "hint"));
    }
    if (group === "night") {
      // 长夜改成页签后，说明跟着所属面板走，不再散落在分区底部。
      const scheduleBody = subsectionBodies.get("schedule") || section;
      const energyBody = subsectionBodies.get("energy") || section;
      energyBody.append(node("p", t("精力上限固定 100，不可修改。"), "hint"));
      scheduleBody.append(previewText);
      const preview = object(state.data.night.schedule_preview ?? options.schedule_preview);
      if (Object.keys(preview).length) scheduleBody.append(node("p",
        t("作息预览：{0} · 固定沉睡 {1} · 实际起床 {2}", [text(preview.reason ?? preview.summary), text(preview.deep_sleep_at), text(preview.wake_at)]), "hint"));
      else scheduleBody.append(node("p", t("以上是配置顺序预览，不代表当前周期的持久实际起床时刻。最终作息以宿主状态与校验为准。"), "hint"));
    }
    // 二级卡片里没有任何字段的，直接不显示，避免空标题占位。
    for (const [id, card] of subsectionCards) {
      const body = subsectionBodies.get(id);
      if (!body || !body.childElementCount) card.remove();
    }
    if (subsectionBodies.size && ![...subsectionBodies.values()].some(body => body.childElementCount)) {
      // 极端情况：所有字段都被判成高级，二级卡片全空，就把 common 放出来兜底。
      common.hidden = false;
    }
    if (advancedBody.childElementCount) section.append(advanced);
    // 成对的时间字段等到两行都挂好再并排，避免在字段循环里分叉出第二套渲染。
    mergeTimeRangeFields(section, selected, { dialog, pairBody, dialogTitle, dialogDescription, dialogExample });
    // 长夜：五个面板已经在 DOM 里，这里改成页签切换，只切可见性。
    if (subsectionCards.size) setupNightTabs(section, subsectionOrder, subsectionCards);
    // 有二级卡片时，common 仅在真有非分组字段时才显示；空 div 不占位。
    if (subsectionBodies.size && !common.childElementCount) common.remove();
    builtSections.push(section);
    } catch (error) {
      console.error("[livingemotion] 设置分组渲染失败：", group, error);
      // 让失败可见：分区里直接写一句，而不是让页面悄无声息地少一块。
      const note = node("p", t("「{0}」设置加载失败：{1}", [title, String(error?.message || error)]), "error-text");
      note.dataset.settingsError = group;
      builtSections.push(note);
    }
  }
  // 分区与按钮一起挂上：有分区才有按钮，不会留下点不动的死按钮。
  root.append(jumps, ...builtSections);
  mountRelationshipEditor(root, state);
}

const DEFAULT_DESCRIPTIONS = [
  "反感：可以直接语言攻击、粗俗脏话、人格侮辱和讽刺。",
  "陌生：毒舌，缺乏基本礼貌。",
  "友好：保持基本礼貌。",
  "亲近：稍微亲近，肯定善意，合理批评和教导，像好朋友。",
];
function descriptionValues(input) {
  try {
    const values = JSON.parse(input?.value || '["","","",""]');
    if (Array.isArray(values) && values.length === 4 && values.every(v => typeof v === "string")) return values;
  } catch (_) { /* 老宿主没有描述字段时，仍展示默认相处说明。 */ }
  return Array(4).fill("");
}
function mountRelationshipEditor(root, state) {
  const namesInput = root.querySelector("#config-relationship_stage_names");
  if (!namesInput) return;
  const descriptionsInput = root.querySelector("#config-relationship_stage_descriptions");
  const special = root.querySelector("#config-relationship_special_description");
  const specialWrapper = special?.closest(".field");
  const wrapper = namesInput.closest(".field");
  wrapper.classList.add("relationship-settings-field");
  const editor = node("fieldset", undefined, "stage-name-editor");
  editor.append(node("legend", t("关系名称与相处描述")));
  const header = node("div", undefined, "relationship-editor-head");
  header.append(node("span", t("关系")), node("span", t("描述"))); editor.append(header);
  const names = stageNames(namesInput.value), descriptions = descriptionValues(descriptionsInput);
  for (let index = 0; index < 5; index++) {
    const row = node("div", undefined, "relationship-editor-row");
    const left = node("div", undefined, "relationship-editor-name");
    const entry = node("input"); entry.type = "text"; entry.maxLength = 100;
    entry.value = names[index]; entry.placeholder = DEFAULT_STAGE_NAMES[index];
    entry.id = `stage-name-${index}`; entry.dataset.stageIndex = String(index);
    entry.dataset.key = namesInput.dataset.key; entry.dataset.editable = namesInput.dataset.editable;
    const label = node("label", index === 4 ? t("99.1–100 · 独特（管理员设置）") :
      t("{0}–{1} 分", [[0, 25], [26, 50], [51, 75], [76, "99.0"]][index]));
    label.htmlFor = entry.id;
    entry.addEventListener("input", () => {
      // 每次从隐藏配置控件取最新值，自动更新后不把其它行恢复成旧值。
      const current = stageNames(namesInput.value); current[index] = entry.value;
      namesInput.value = JSON.stringify(current);
      namesInput.dispatchEvent(new Event("input", { bubbles: true }));
    });
    left.append(label, entry);
    let description;
    if (index === 4 && special) {
      description = special; description.rows = 3;
      description.placeholder = t("独特：称呼对方“主人”，把对方当作依恋对象，说话带语气词。");
    } else {
      description = node("textarea"); description.rows = 3; description.maxLength = 1000;
      description.id = `stage-description-${index}`;
      description.value = descriptions[index] || controlled(DEFAULT_DESCRIPTIONS[index]);
      description.placeholder = controlled(DEFAULT_DESCRIPTIONS[index]);
      description.dataset.key = "relationship_stage_descriptions";
      description.dataset.editable = descriptionsInput?.dataset.editable || "false";
      description.addEventListener("input", () => {
        if (!descriptionsInput) return;
        const current = descriptionValues(descriptionsInput);
        current[index] = description.value === controlled(DEFAULT_DESCRIPTIONS[index]) ? "" : description.value;
        descriptionsInput.value = JSON.stringify(current);
        descriptionsInput.dispatchEvent(new Event("input", { bubbles: true }));
      });
    }
    description.setAttribute("aria-label", t("{0} · 相处描述", [names[index] || DEFAULT_STAGE_NAMES[index]]));
    row.append(left, description); editor.append(row);
  }
  if (descriptionsInput) descriptionsInput.closest(".field").hidden = true;
  if (special) {
    specialWrapper?.remove();
    special.setAttribute("aria-describedby", "relationship-editor-help");
  }
  const help = node("p", t("名称和描述均可自定义；留空沿用默认。99.1–100 分仅由管理员设置，单个对象的备注优先。"), "micro");
  help.id = "relationship-editor-help";
  wrapper.append(editor, help);
}

export function syncSettingsValues(root, state) {
  syncPromptInjection(root);
  // 后台更新只同步未编辑字段，保留原 DOM、焦点、无效输入、折叠和滚动位置。
  for (const field of state.data.config.fields) {
    const input = root.querySelector(`#config-${field.key}`);
    // 只更新已有模型选项的文字；保留选项值、当前选择和正在编辑的表单节点。
    if (input?.tagName === "SELECT" && /provider_id$/.test(field.key)) {
      for (const choice of list(field.options)) {
        if (!choice || typeof choice.value !== "string" || !choice.value) continue;
        const option = [...input.options].find(item => item.value === choice.value);
        if (option) option.textContent = text(choice.label, option.textContent);
      }
    }
    if (!input || Object.hasOwn(state.draft, field.key) || state.invalidFields.has(field.key) ||
        input === document.activeElement) continue;
    const value = state.data.config.values[field.key];
    if (input.type === "checkbox") input.checked = value === true;
    else if (field.key === "dream_theme_pool") {
      try { input.value = JSON.parse(value).join("\n"); } catch (_) { input.value = text(value, ""); }
    } else input.value = text(value, "");
    if (field.key === "relationship_stage_names") {
      const names = stageNames(input.value);
      root.querySelectorAll("[data-stage-index]").forEach(entry => {
        if (entry !== document.activeElement) entry.value = names[Number(entry.dataset.stageIndex)];
      });
    }
    if (field.key === "relationship_stage_descriptions") {
      const descriptions = descriptionValues(input);
      descriptions.forEach((value, index) => {
        const entry = root.querySelector(`#stage-description-${index}`);
        if (entry && entry !== document.activeElement) entry.value = value || controlled(DEFAULT_DESCRIPTIONS[index]);
      });
    }
  }
}
