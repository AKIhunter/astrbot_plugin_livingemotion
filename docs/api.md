# API v1

适用0.11.2；按api.py、page_api/routes.py、validation.py和Console核对。
本页同时列出公开进程内门面和全部23项注册管理路由。
注册不等于应用已接通：emotion-image-save当前缺少应用入口，返回503。

## 进程内门面

可信插件每次从宿主发现当前激活实例并使用plugin.api，不缓存重载前对象，
不跨插件读私有配置或SQL。响应含api_version=1/status/reason_code，
先核对status再读data；外层ok不保证内层业务成功。

| async方法 | 输入 | 结果与作用 |
| --- | --- | --- |
| get_capabilities | 可选context | schema_version、operations、实例、实际领域/执行/模型能力 |
| resolve_producer_context | 受信source字典 | 完整Context；不接受自定实例或路由 |
| ingest_event | Event或字典 | accepted/duplicate/rejected、event_key、generation、versions |
| get_bot_state | Context | 当前bot状态、version、generation |
| get_current_emotion | context或关键字event | 当前情绪、labels、affect、影响回复许可 |
| get_observation | Context，含账号 | 对方观察；缺失/到期为null |
| get_relationship | Context，含账号 | score/normalized及版本 |
| get_availability | Context | available/block_chat及reason_codes |
| preview_behavior | Context | eligible/reason_codes，model_calls=0/sends=0 |
| get_health | 无 | 存储、队列和结构化健康原因 |
| get_action_policy | context、关键字event | image-policy.v1，新需求生图许可；已有义务单独判定 |
| get_image_prompt_retry_policy | 同上 | 新版有限改词是否可以接手 |
| handoff_image_failure | 同上 | image-followup.v1，同一真实失败的交接 |
| resume_image_followup | 同上及promise_id/prompt | 具体新画面恢复原waiting事项；纯重试、未知结果不授权 |
| bind_image_promise | context、event | image-result.v1；读取受控binding，收费前原子领取 |
| settle_image_promise | context、event | 同契约；sent/failed/unknown原事项回执结算 |

Context隔离宿主实例、Bot、适配器、平台、场景、会话、账号、人格及修订。
producer resolver支持private/public_comment；private场景ID等于账号，
公开评论使用真实稳定线程ID且无route。一般Context可有group，
不代表producer入口支持group。resolver成功不等于事件提交或发送授权。
Event必填event_id/producer/event_type/context/actor_role/occurred_at/source_id；
human actor_id匹配来源。时间为有限非负UTC秒，bool不可冒充数字。
authorization和代际须最终复核；历史、梦与摘要不伪造成新互动。

对象采集启用且存在有效同代关系状态时，`get_current_emotion.data` 可附加
`context_emotions`、`context_emotions_version=1` 和 `context_emotions_state_version`。
原 `emotions` 六项及 affect 等字段保持兼容；附加值仅含达到表达阈值的当前对象分量。
`context_emotions_state_version` 是所用状态记录的版本：会话维度为关系记录版本，
用户维度为该 QQ 人级记录版本（尚无记录时为 0）。
`console/state.data.context_emotions` 则返回 version、scope_kind、context_id、target、
enabled、dimension 与 emotions，提供实测零值及低于阈值的衰减值；全局、关闭、来源不匹配或未采集时为空。
dimension 取 `conversation`（会话维度）或 `user`（用户维度，同一 QQ 的私聊与各群共用一份），只随配置变化；
用户维度下 `context_id` 可传 TA 页下拉给出的人级键，返回该 QQ 的全部会话。
TA 概览迁为九项情绪谱，Console 不再返回已移除的 `emotion_curve` 历史曲线字段。
0.7.0六项仍保留原字段，愤怒、悲伤、恐惧使用已衰减的掌控感调节；
中性0.5与旧公式相同。普通回复状态的bot附加control/control_style，见[掌控感](control-integration.md)。
`emotion_model_analysis`筛选匹配只忽略route，其余Context字段继续严格核对。

## 第三方插件极简事件

AstrBot 事件总线上的消息 LE 本来就能观察；插件内部完成、不经过总线的动作
（例如 BiliBot 看完视频后的评价）需要主动调用 `ingest_event` 上报。LM 的写入
通知只作为兜底，不应成为其它插件上报信息的唯一通道。

最简事件仍要满足 Event 提交信封：`event_id`、`producer`、`event_type`、
`context`、`actor_role`、`occurred_at`、`source_id`。其中 `context` 由
`resolve_producer_context` 生成，不接受插件自造实例或路由；来源、类型、
情绪和摘要只看这几个字段：

| 字段 | 含义 |
| --- | --- |
| `producer` | 来源插件，例如 `bilibot` |
| `event_type` | 事件类型，例如 `video_evaluated` |
| `signals` | 情绪倾向；用 LE 规则表里的信号名，例如 `joy`、`disappointment`、`interaction` |
| `confidence` | 0–1 强度；来源按自己的评分或概率换算 |
| `body` | 可选一句话摘要；不放完整视频内容、私聊正文或凭据 |

`actor_role=bot` 时 `actor_id` 必须等于 `context.bot_id`，表示这是插件自己的动作，
不是用户互动；这类事件不改关系分，也不改作息精力。用户互动仍用
`actor_role=human` 且 `actor_id` 等于 `context.account_id`；BiliBot 现有的
`human_interaction` 事件继续走 human 规则。LE 在
`domain/emotion.py` 维护两段映射：`PRODUCER_EVENT_SIGNALS` 登记每种事件类型
允许携带的信号，`RULES` 统一维护信号到四维情绪的增量。新来源只在
`PRODUCER_EVENT_SIGNALS` 加一行，不复制情绪增量表。当前已登记
`video_evaluated`（允许 `joy`、`disappointment`、`interaction`）；未登记的事件类型
仍会归档，但不会改变情绪（`unsupported_event`）。

示例（BiliBot 评分 8.6，倾向开心）：

```json
{
  "producer": "bilibot",
  "event_type": "video_evaluated",
  "event_id": "2f1c0f6a9d3e4b7c8a5d6e7f8091a2b3c4d5e6f708192a3b4c5d6e7f8091a2b3",
  "source_id": "video:BV1xx:1765000000",
  "context": {"…": "resolve_producer_context 返回的 data"},
  "actor_role": "bot",
  "actor_id": "context.bot_id 的值",
  "occurred_at": 1765000000.0,
  "signals": ["joy"],
  "confidence": 0.69,
  "body": "看完B站视频《示例》，评分 8.6/10",
  "reliable_source": true
}
```

调用方只核对 `status`；失败只记自己的日志，不得影响评价、LM 写入或主流程。
同一 `producer + context + account_id + source_id + event_type` 重复提交返回
`duplicate`，无需自行补偿。`occurred_at` 是有限非负 UTC 秒；早于两小时或
未来时间不会改变情绪。

## 生图绑定与回执

LH 2.9.2在同一受信事件extra写入受控结构，再调用公开门面：

```json
{"promise_id":"原事项ID","request_id":"原请求ID","prompt":"窗边的猫","use_reference":false}
```

binding存于_livinghello_image_binding；原事项scheduled、图片类型、来源和代次一致，
且没有宿主所有权才返回data.status=bound。失败不调用上游。
receipt存于_livinghello_image_result，在上面字段追加status=sent/failed/unknown，
可含kind、revised、original_prompt、attempted_prompt、auto_prompt_retry、adjustment_asked。
sent只表示发送调用受理；同请求重复回执幂等，成功不能降级。
明确失败且新版许可有效才回到原ID retry_ready，未知图片副作用暂停。
状态和trace同事务落库，缓存TTL使用当前配置。详见[承诺](promise.md)。

## 管理HTTP与认证

页面通过宿主bridge-sdk访问console相对端点；外部当前v1路径：

```text
/api/v1/plugins/extensions/astrbot_plugin_livingemotion/console/<端点>
```

所有读写使用Dashboard管理员Bearer令牌。资源token、cookie-only、API Key、
客户端actor_id/admin不能替代身份；handler注入实际actor并在请求前后复核。
GET只接受单值白名单参数；POST不接受query，要求application/json，
拒绝重复JSON键、NaN/Infinity、NUL、未知字段和类型混用。
一般请求32KiB，config 512KiB，emotion-image-save 732KiB。

成功为`{"status":"ok","data":{"api_version":1}}`，业务需继续核对data.status。
失败为status=error/code/message/data=null；响应no-store。
400 validation_error须修输入；401/403须核对身份/许可；
409 version_conflict须重读，generation_in_progress等任务完成；
503 unavailable须先读回状态，写操作不盲重试；
504 timeout与502 empty_response仅style-summary-draft返回，表示等待超时或模型没有返回正文。

## 全部23项管理路由

S为ScopeSelection：persona_id/view_scope=global/private/group/context_id/platform。
context_id是后端发布的账号级account_key，不能替换QQ号或scope_key。
global汇总真实来源，不创建全局发送路由。state/configuration可无参数或旧context_id，
新范围参数需人格；records需kind及旧会话或新范围。
列表page默认1（1–1000000）、page_size固定10，query最多200字。

| 方法 / 端点 | 输入 | 主要结果或效果 |
| --- | --- | --- |
| GET state | 可选S | revision、config、actions、状态/健康、selection、action_target |
| GET configuration | 同state | 轻量config对象；保存前优先读它 |
| GET emotion-dimension-preview | target=user或conversation；可选context_id | 维度切换前的只读预览：将合并/清空的记录数、涉及账号数、当前会话能否拿到初始值 |
| POST emotion-dimension-migrate | expected_revision、confirmed=true；可选reason | 已切到用户维度但历史未合并时补做合并；幂等并写审计 |
| GET scopes | 可选S | 人格、平台、会话选择及counts |
| GET records | S、kind=emotion/behavior/diary/dream、分页/query | items/total；行为含完整promises与总数，私人体验含正文/来源 |
| POST config | patch、expected_revision；可选context_id/reason/receipt=state或config | 原生保存、运行态替换与回执 |
| POST preview | context_id | 行为资格预览，0模型/0发送 |
| POST action | context_id/action/expected_revision/confirmed=true；可选reason、置顶字段、promise_id或mention_qq | 下述动作；最终复核业务守卫 |
| GET relationships | S、分页/query、limit、graph_scope=matched/all | items为日列表；nodes与live_items实时；list_snapshot提供日期/时区/计算时间 |
| POST relationship | persona_id/platform/account_id或context_id、expected_version、score或note、reason | CAS编辑好感；需编辑许可。99.1–100 分固定，旧客户端传入的 `frozen` 不再决定是否冻结。 |
| POST profile | persona_id、platform/account_id或context_id、interests/tags/note | 读写单个对象的兴趣、标签与备注；空数组清除 |
| POST self-profile | persona_id、interests/tags/note | 读写人格自画像；只影响当前人格 |
| GET energy | S、分页、event_type | 精力事件与曲线 |
| GET settings-options | 无 | 人格、chat/embedding模型选项，不含密钥 |
| GET persona-description | persona_id | 原生人格说明，最多16000字符 |
| GET style-summary | persona_id | 当前摘要、是否custom/available |
| POST style-summary-save | persona_id/text；可选reason | 最多2000字符，空串恢复默认 |
| POST style-summary-draft | persona_id | 主模型按原生人格设定写风格摘要草稿；只返回文本，不保存，可能产生模型费用 |
| POST memory-sync | 可选context_id | 当前提供者实际同步能力与结果 |
| POST behavior-simulate | 可选context_id/persona_id/emotion/request_id | 生成模拟日志，sends=0；模型可收费 |
| GET emotion-images | 无 | 情绪图片配置、各mood可用项 |
| GET emotion-image | mood/index | 图片读取结果，不产生消息 |
| POST emotion-image-save | mood及data_url/index/remove | 当前应用入口缺失，503 |
| POST experience-generate | request_id/persona_id/kind=diary或dream | 接受或复用后台私人任务 |
| GET experience-task | request_id | 同人格任务状态，查询不再次派发模型 |
| GET diagnostics/export | 无；拒绝所有查询参数 | 管理员下载近72小时脱敏 ZIP；非 JSON DTO；单插件只允许一个任务 |

行为记录包含 `purpose`（行为类型）、`reason`（结果原因码）和 `attempted_at`（进入发送阶段的 Unix 秒；未进入时为 `null`）。
`created_at` 是意图创建时间。兼容字段 `timestamp` 优先取 `attempted_at`，否则取 `created_at`。
未进入发送阶段的记录可能已生成过正文；仅凭 `attempted_at` 为空无法判断。

action白名单是night.sleep/night.wake/diary.generate/dream.generate/behavior.send/experience.pin/promise.cancel。
睡眠动作仍需allow_sleep及当前可用动作；唤醒不加精力。
behavior.send跳过时机/冷却等软条件，保留硬闸门；它会真实发送。
behavior.send可选mention_qq指定群聊@对象：情绪变更的触发者优先，其次用它；
目标不在本群时退回不@；私聊忽略。
experience.pin需entry_id、pinned与相反的expected_pinned；无模型、无发送。
promise.cancel需promise_id；仅取消当前目标、同代次的scheduled/awaiting/waiting/unknown任务。
事务中核对身份与状态，running拒绝取消；返回cancelled且model_calls=0/sends=0。
取消只停止后续处理，不撤销上游请求、不补发未知图片。页面成功后自动读回。
当前没有clear_context、全库删除或local_lite录入HTTP端点。

style-summary-draft只接persona_id，返回persona_id/text/characters/available/model，
不写入摘要，需再调style-summary-save才生效。主模型指通用生成模型provider_id；
留空时取该人格最近一次真实会话当前的聊天模型，最后退回fallback_provider_id。
只依据原生人格设定生成，最多2000字符，与人格设定同语言。
输入受model_input_tokens、输出受model_output_tokens、超时受model_timeout_seconds约束，
人格设定放不下时按输入上限截断；每次恰好调用一次模型，不占每日额度，操作者写入审计记录。
同一时刻只允许一份草稿，上一份未完成返回409 generation_in_progress。
人格不存在、没有设定或超过16000字符返回400 validation_error；
等待超过model_timeout_seconds返回504 timeout，模型调用结束却没有正文返回502 empty_response，
没有可用模型或生成失败返回503 unavailable；这几种情况都不写入任何内容。

## 配置保存与任务幂等

config.revision是配置版本，state.revision是动作版本，不混用。
patch非空，仅接公开Config字段，合并当前值后做跨字段校验；
原生保存失败不确认成功，冲突保留草稿。数字参数见[配置参考](config-reference.md)，
天气过渡0–7200秒、缓存1–168小时步进0.1。可请求receipt=config快速读回。

```json
{"expected_revision":"读取的config.revision","patch":{"allow_sleep":false},"receipt":"config"}
```

experience request_id为16–64位ASCII字母/数字/下划线/连字符或UUID；
同ID同人格/类型复用，身份/类型不同冲突，同日正在运行时返回已有ID。
轮询返回ID，成功正文从records读取。手动生成无需自动开关，梦仍需dream_enabled。
输入上限200000 token（按实际素材使用，不凑满）、输出请求8192 Token、90秒，模型费用与生成结果单独验收。
情绪0–1、原生pleasure -1–1、关系0–1000、energy_percent 0–100；
旧night.energy为0–1，不能重复归一化。来源/清晰度/置顶规则见[体验](experience.md)。
