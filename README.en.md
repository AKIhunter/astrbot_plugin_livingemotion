<div align="center">

# livingEmotion

![livingEmotion wordmark and state lines](.github/img/Banner.png)

[![AstrBot](https://img.shields.io/badge/AstrBot-4.29.1–4.31.x-3a8060)](https://docs.astrbot.app/)
[![Version](https://img.shields.io/badge/version-0.14.38-3a8060)](CHANGELOG.md)

[简体中文](README.md) · **English**

</div>

Give AstrBot personas persistent mood, relationships and daily routines, with expression that follows their current state and delayed promises that execute when due. Local mood rules need no model calls. The console refreshes automatically while preserving drafts; proactive chat, journals, dreams and memory can be enabled independently. State is software-computed character state.

Developer: [AKIhunter](https://github.com/AKIhunter). Feedback QQ group: 991350637.

## 🎯 What It Does

| What you want | What the plugin does |
| --- | --- |
| Follow mood and relationships | Nine-component emotion spectrum, object-level appraisal collection, control-based expression; daily relationship list and live 3D graph |
| Try a different mood | 12 choices; generated preview, with simulation records kept separate |
| Manage sleep and energy | One sleep master switch; off means awake at once and energy always at 100% |
| Speak up naturally | Random proactive chances, topic avoidance and back-off after no reply; yields for 15 minutes around same-conversation scheduled greetings |
| Keep promises | Delayed promises become tasks and execute when due; the full task list updates automatically |
| Handle image tasks | Claims and settles the original promise with LivingHello; bounded repairs on known failures, unknown outcomes wait for verification |
| Keep experiences | Private journals and imagined dreams; optional local vectors or LivingMemory with independent read/write permission |
| Shape expression | Native persona, style summary with main-model auto-fill, character presets, independent prompt switches and dual-theme pages |
| Diagnose problems | One-click sanitized diagnostic ZIP of the last 72 hours at the top of the console; final-state log lines for object emotion analysis |
| Set up step by step | "Onboarding guide" at the top of the console: a six-step checklist (persona, relationships, sleep schedule, prompt injection, style summary, models) that opens from any tab and jumps to each setting |

> **🚀 First time here?** After installing, open `livingemotion → Settings → Quick start`, choose the persona mode and save. Rule-based mood needs no model. Not sure what to configure first? Open "Onboarding guide" at the top of the page (next to the diagnostic export button) for a six-step checklist.

## Contents

- [🚀 Getting Started](#-getting-started)
- [🧠 Core Features](#-core-features)
- [⚙️ Settings and Pages](#-settings-and-pages)
- [📚 Documentation](#-documentation)
- [❓ FAQ](#-faq)
- [🧩 Compatibility and Security](#-compatibility-and-security)
- [⌨️ Commands](#-commands)
- [📜 Changelog](#-changelog)

## 🚀 Getting Started

1. Install from this repository on AstrBot 4.29.1–4.31.x with Python 3.12 or later.
2. Open the plugin page `livingemotion → Settings`, select your persona mode and save.
3. Local mood rules work without model calls; enable generation and proactive features only as needed.
4. Configure an IANA timezone before enabling sleep. Disabling sleep keeps the persona awake at 100% energy.
5. Chat normally, then return to the TA page; state refreshes automatically.

## 🧠 Core Features

- **Mood**: four rule-based dimensions produce six base emotions without a model. Settings → Emotions adds the wronged, hurt and shyness object emotions and optional model refinement. TA shows nine emotion components. Control is written by the model and shapes the intensity of negative emotions and the speaking style.
- **Object emotion dimension**: Settings → Quick start → Object emotion dimension chooses conversation (default: each group and private chat stays separate) or person (one QQ shares the feeling across chats). Relationships, journals and memory stay isolated per conversation. Replies wait at most one second; a slower analysis finishes in the background.
- **Relationships**: neutral conversations with TA earn a little affinity, and clear emotional expressions earn more. Automatic gains stop at 99.0; administrator-set scores of 99.1–100 are fixed. The daily list updates at local midnight; the 3D graph and details show current values. See the [scoring rules](docs/user-guide.md#看情绪与关系).
- **Sleep and energy**: enable sleep under Settings and configure an IANA timezone. Disabling sleep keeps the persona awake at 100% energy.
- **Proactive chat**: fill in the existing real QQ account list under Settings and enable permission. Each random chance is evaluated before sending, and unanswered attempts back off.
- **Promises**: promises for later become tasks and execute when due, without another message from the user.
- **Journals and dreams**: manual generation is always available; automatic journals and dreams are opt-in. Optional local vectors or LivingMemory, with read and write permission granted separately.

## ⚙️ Settings and Pages

Open `livingemotion → Settings`. Follow the session persona or choose a native persona. Leave the shared model empty to follow the real session model; each purpose can override it. Feature switches are flat and independent and are saved together. The console refreshes automatically while preserving drafts; after a 409 conflict, reload and review your draft before saving again. The native AstrBot config page and the plugin page edit the same configuration. The style summary under the native persona can be written by hand or drafted with "Fill with the main model"; the draft only takes effect after "Save summary", and that model call may incur charges.

Defaults: enabled, active mode. Object emotion collection, the emotion model, random proactive chat, automatic journals, dreams and long-term memory are off by default; promises and sleep permission are on. Existing explicit settings are kept. Sleep needs a valid timezone. Group proactive chat needs both global and group permission, and listed numbers must match existing real conversations.

Model generation can incur provider charges. Unknown generation or delivery is not blindly retried. `sent` records acceptance by the sending interface, not user read confirmation. Normal use needs neither Node nor an external CDN.

## 📚 Documentation

The guides are written in Chinese.

| What you need | Entry |
| --- | --- |
| Install, upgrade and host requirements | [Installation](docs/installation.md) |
| Controls, daily operations, simulation and real sending | [User guide](docs/user-guide.md) |
| Every field, default, location, effect and example | [Configuration reference](docs/config-reference.md) |
| Nine emotions, object emotion dimension and auto-refresh | [Emotion spectrum](docs/ta-emotion-spectrum.md) |
| How control shapes mood, chat and history | [Control integration](docs/control-integration.md) |
| Exporting the sanitized diagnostic ZIP and understanding its contents and coverage | [Diagnostic guide](docs/diagnostics.md) |
| Save conflicts, nothing generated or sent | [Troubleshooting](docs/troubleshooting.md) |
| All topics and developer interfaces | [Documentation index](docs/README.md) |

## ❓ FAQ

**TA page is empty?**
A fresh install has no history yet. Confirm a valid native persona and an existing real conversation; state appears after normal interaction.

**Save returns 409?**
The configuration version changed. Reload, review your draft and save again; failed items are not saved.

**TA stays awake at 100% energy?**
Sleep is disabled. That is the intended behavior; changing the schedule does not enable it.

**Sleep is on but TA never sleeps on time?**
A valid IANA timezone is required. Cycles are created by the scheduler, not by opening the page.

**Proactive chat is not sent?**
Check active mode, global and group permission, the real source lists, time windows, silence, quiet hours, budgets, unanswered back-off and host yielding.

**Simulation produced text but no message?**
Preview only evaluates conditions without calling a model or sending. Test calls the model and writes a simulation log, which may incur model charges, and sends nothing. Only real sending contacts real targets.

**Dream button is unavailable?**
Manual dreams still need dream generation enabled, an available persona and a model. Manual journals do not need the automatic journal switch.

**Object emotions keep showing not collected?**
Enable wronged, hurt and shyness under Settings → Emotions, set Operating mode to Participate in expression and action, and select a conversation on TA. Each analysis writes one `[LE-对象情绪]` log line that shows the reason.

## 🧩 Compatibility and Security

| Platform | Intake and scope |
| --- | --- |
| QQ OneBot (`aiocqhttp`, e.g. NapCat) | Private and group emotion, relationships and reply injection; proactive chat from the QQ account list, with platform message IDs for verification |
| QQ official bot (`qq_official`) | Basic message intake; background delivery uses the host channel and receipts may be unknown |
| Telegram, Discord | Basic emotion, relationships and reply injection; the QQ account list does not apply, and real platform delivery has not been verified |
| WebChat | Currently rejected by the source code |

- Host: AstrBot 4.29.1–4.31.x with Python 3.12 or later; other versions need separate acceptance.
- Upgrades: SQLite upgrades automatically to v9 without backfilling old history. New defaults only fill missing items, and explicitly saved values win.
- Companion plugins: image receipts and original-promise settlement need LivingHello 2.9.0; the basic prompt mapping contract supports LH 2.8.0. LivingMemory is optional and reports unsupported when a capability is missing.
- Credentials: model keys are configured in the host's model management page; plugin settings store Provider IDs. Never put credentials in public reports.
- Admin pages require the administrator identity; resource tokens or client identity parameters grant no admin rights.
- Diagnostic bundles drop message bodies, redact credentials and alias accounts consistently.

Platform declarations cover basic message intake. QQ OneBot has isolated-host acceptance; real delivery and full capability on other adapters must be verified separately. See [platform compatibility](docs/compatibility.md).

## ⌨️ Commands

| Command | Permission | Effect |
| --- | --- | --- |
| `le_wake` | Host administrator only | Request waking TA; the prefix follows host settings. See [sleep rules](docs/sleep-energy-rules.md) |

## 📜 Changelog

Current version: `v0.14.38` (2027-01-02)

- When the prompt adjustment model is unavailable or out of quota, the promise notice no longer asks the user to supply a new description; it explains the backend model issue was logged and reported to admins.

- Image failure classification (repairable / auto-reschedulable / waiting bucket) is unified in `domain/image_failure.py` across handoff, settlement, execution and dispatch, and bound promises now mark repairable prompt-invalid `provider_error` consistently.

- Promises whose provider error explicitly says the prompt is invalid (`provider_error` with `invalid_request_error`/`invalid_parameter`) are now scheduled automatically; batches exhausted in promise rounds are rescheduled by round too, while auth errors, missing models and unidentified 4xx still wait for review.

- An explicit image safety rejection produces one factual notice. Legacy paused jobs use the original receipt to identify the failure.

- An explicit retry can resume a legacy image handoff paused before generation. A failed identity check reports that generation did not start.

- Reschedule image work by batch, retain the request and repair history, defer rate limits and ask once when retries run out.
- When the user only asks about progress and the main model leaves the prompt missing or blank, the promise is still restored once verbatim from the original picture; the injected promise contract now tells the model to call the image tool with `followup_id` and an empty `prompt` instead of asking the user to describe or change the picture.

- Missing-reference failures (`reference_missing`) now wait for adjustment and ask once, telling the user to resend the original image; a new `reference_asset` can resume the same promise. Failure notices no longer say “generate”: the fallback is a plain “I haven't got the photo back yet, let me check” line, and the notice prompts ask to speak in terms of taking photos.

- Reference-image promises are now wired through binding and follow-up: `bind_image_promise` accepts `use_reference` with a valid `reference_asset`, and `resume_image_followup` accepts a new `reference_asset` to resume a waiting reference task with a fresh image; production private-dialogue and proactive-wait changes are synced as well.\n- Reference-image failures are now redrafted once too: LH stores the uploaded reference image and keeps rewrite history (`reference_asset` / `repair_history` / `rejected_prompts`), and LE no longer excludes reference images from handoff, auto-redraft or user-adjustment resume; after both rounds fail the promise waits for user adjustment and asks once, and the resumed task keeps using the original reference image.\n- Permission is now decided once per message: lookup, image, promise and task entries reuse the same relationship willingness result, and ordinary messages without a recognized request pre-fetch it as a conditional willingness in conditional wording, so normal chat is not refused and real image requests are not missed. Accepted requests cannot be vetoed again by past refusals, mood or persona preference; promise bookkeeping only registers accepted and explicitly deferred items.
- The promise panel now counts rescheduled attempts separately from prompt edits within a round. It shows when a retry is in progress and when you can revise or cancel the request.
- Onboarding opens the correct night settings tab before focusing the catch-up or closing model.

- When an image promise is rejected for content review, LE now reschedules it in the background (each round asks LH to redraft a fresh prompt and generate again) and only tells the user once after all retries are exhausted, instead of stopping to ask whether to adjust; policy rejections, reference-image requests, unavailable prompt models and unknown results keep the previous pause behavior.
- Affectionate or teasing terms in intimate, sexual role-play or flirting contexts (such as "真是小骚货" or "骚逼 我想要了") are no longer misclassified as hurt or direct devaluation; during model refinement they map back to shyness (`shyness` / `warm_attention`). Statements that genuinely deny worth or the relationship (such as "你就是个废物", "滚" or "我不需要你了") still count as hurt.
- Proactive prompts now include the current local time with its IANA timezone, readable local timestamps and relative ages for historical materials (such as "about 15 hours ago" or "two days ago"), and local timestamps for recent dialogue. The model uses them to tell the present from the past instead of treating last night's or older state as current.
- When several image promises are waiting for adjustment and the user explicitly delegates the choice of which picture or new pose to the assistant (for example "你自己换一个摆法" / "你来挑"), the item passed by the tool can be resumed; if the user neither names an item nor authorizes the assistant to choose, explicit selection is still required so the model cannot pick an arbitrary item.
- Settings layout unification: paired start/end time and min/max range fields (do-not-disturb, active hours, nap, overnight fatigue, weather fetch window, emotion quiet hours, snooze range, random wait range) merge into one setting with two inputs; cross-midnight windows are labelled "to next day", ranges spell out minimum/maximum. Booleans become switches, units become input suffixes, and explanations move into the "?" bubble.
- Night settings switch to five tabs (schedule, energy, wake, catch-up, closing) in a fixed-height container: all panels render once and switching only toggles visibility, with no jump and the last tab remembered. Cards share one neutral surface, border and radius with 28px card padding, 18px above/below dividers, and dividers softened to 58% opacity.
- When an image promise has no further automatic dispatch (retry count exhausted, LH returned `exhausted`, or failures that never auto-retry), it stays resumable for a fixed 2-hour grace period and is then silently cancelled without messages, releasing its slot; first-time handoff waits keep the 24-hour window.
- After the user provides a new scene or specific change, `followup_id` can resume failures clearly known not to have started (content rejection, interface error, rate limit, quota exhaustion), resetting the dispatch count and rescheduling; unknown outcomes, delivery-unknown and interrupted runs still require verification and cannot be force-resumed.
- Unique relationships in diaries use the fifth-tier custom name first, then the first short phrase of the relationship note or the QQ nickname. Settings made after the day's chat still apply, and notes on ordinary relationships are never treated as names.
- Supports Multi API Router 2.0 groups and standalone pool APIs. Existing pinned upstream selections keep their original IDs.
- Neutral chat earns 0.1 affinity points and clear expressions of emotion earn 0.2. The existing rules for gratitude, care and deductions remain in place. Ordinary relationships can change again; special relationships stay fixed. Past scores are not recalculated.
- Random proactive conversations now look for material in the newest retained messages, with persona revision and access checks intact. The send log shows the behavior type, send attempt time, and cancellation reason.
- Adds the minimal third-party plugin event interface: internal actions such as BiliBot video evaluation can report `video_evaluated`, and LE maps the score to emotion signals; new sources only add an event-type mapping.
- Diary and dream input budgets now use provider tokens with a 200,000 safety cap and actual-material usage; legacy 32768 migrates automatically, legacy `window_per_scope=200` migrates to 400, and explicit smaller values stay unchanged.
- Diary, dream and share use one bounded multi-session material builder: up to 5 active sessions, four local-day windows, an emotion timeline, a relationship roster and optional memory fallback; each task keeps its own prompt.
- Adds first-run onboarding and a settings view that keeps drafts while editing budgets, switches and prompts.

Full history: [CHANGELOG.md](CHANGELOG.md) (Chinese).
