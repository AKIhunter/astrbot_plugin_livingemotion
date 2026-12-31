"""AstrBot entry point; domain/storage imports remain independent of this file."""

import sys

from astrbot.api import AstrBotConfig, logger
from astrbot.api.event import AstrMessageEvent, filter
from astrbot.api.provider import ProviderRequest
from astrbot.api.star import Context, Star, StarTools, register

from .runtime.application import Application
from .runtime.diagnostics import native_step
from .runtime.reply_alert import ALERT_ID, ALERT_TEXT, ReplyBlockAlert
from .cron_compat import is_cron_wakeup
from .livinghello_coupling import allowed as coupling_allowed

def _private_route(event) -> str | None:
    """只在私聊里回告警：群里冒出技术提示会毁掉角色扮演。"""
    umo = getattr(event, "unified_msg_origin", None)
    if not isinstance(umo, str):
        return None
    parts = umo.split(":")
    return umo if len(parts) >= 2 and parts[1] == "FriendMessage" else None


@register("astrbot_plugin_livingemotion", "AKIhunter",
          "Independent source-scoped bot state", "0.14.28")
class LivingEmotionPlugin(Star):
    api_version = 1

    def get_prompt_snapshot(self):
        """Read-only runtime contract; peer plugins never read our config file."""
        from .prompt_bundle import variant_for, DATA
        return {"contract": DATA["contract"], "release": DATA["release"],
                "variant": variant_for(self.application.config.character_preset)}

    def __init__(self, context: Context, config: AstrBotConfig):
        super().__init__(context, config)
        self.application = Application(
            context, config,
            StarTools.get_data_dir("astrbot_plugin_livingemotion"),
        )
        self.application.diagnostic_logger = getattr(self, "logger", None)
        self.api = None
        self.page_api = None
        self.reply_alert = ReplyBlockAlert()

    async def initialize(self) -> None:
        await self.application.initialize()
        # 首次安装/首次启用时立刻定下引导状态；老用户直接记为完成，不打扰。
        try:
            from .runtime.onboarding import resolve as resolve_onboarding
            onboarding = resolve_onboarding(self.application)
            logger.info("[LivingEmotion] 新手引导状态：%s", onboarding["status"])
        except Exception as exc:
            logger.warning("[LivingEmotion] 新手引导状态判定失败: %r", exc)
        self.api = self.application.api
        # Handler ownership is separate; the final page package supplies its F1 guard.
        try:
            from .page_api import PageAPI
        except ImportError:
            return
        self.page_api = PageAPI(self.context, self.application)
        self.page_api.register()

    @filter.event_message_type(filter.EventMessageType.ALL, priority=11000)
    async def observe_message(self, event: AstrMessageEvent):
        # Share only host-authenticated admin status with downstream consumers.
        if event.is_admin() is True:
            event.set_extra("livingemotion:control_request", "admin")
        elif event.get_extra("livingemotion:control_request") == "admin":
            event.set_extra("livingemotion:control_request", None)
        if is_cron_wakeup(event):
            # 定时任务不进入普通消息采集；图片/承诺路径由各自入口直接处理。
            return
        try:
            await self.application.on_message(event)
            if not coupling_allowed(self.context, "livingemotion"):
                return
            raw = event.get_extra("livingemotion:context")
            if raw and self.application.config.enabled:
                from .contracts import Context as SourceContext
                context = SourceContext.from_dict(raw)
                if self.application.effective_mode(context) == "active":
                    # The host reads this before on_llm_request. Buffer the
                    # response so sleep/identity checks run before any output.
                    event.set_extra("enable_streaming", False)
                exempt = event.get_extra("livingemotion:control_request") in ("wake", "admin")
                availability = await self.application.availability(
                    context, exempt=exempt,
                )
                if "state_unavailable" in availability.reason_codes:
                    native_step(self.application, event, "observe_availability", "failed",
                                reason="state_unavailable", context=context)
                if availability.block_chat:
                    native_step(self.application, event, "observe_message", "stopped", context=context,
                                reason=next(iter(availability.reason_codes), "unknown"))
                    self._note_livinghello_blocked(event, context, availability)
                    event.stop_event()
        except Exception as exc:
            # Optional state must not turn normal chat into a host plugin error.
            native_step(self.application, event, "observe_availability", "failed",
                        reason="state_unavailable", exc=exc)
            event.set_extra("livingemotion:unavailable", "state_unavailable")

    def _note_livinghello_blocked(self, event, context, availability) -> None:
        """夜间拦截群消息前，给 LivingHello 的「最近判定」补一条可读记录。

        只写日志：不改放行结果、不调模型、不消耗预算。对端没装或没实现这个方法
        就静默跳过，任何异常都不影响主流程。
        """
        try:
            if getattr(getattr(context, "scene_kind", None), "value", "") != "group":
                return
            plugin = None
            for name in ("astrbot_plugin_LivingHello", "astrbot_plugin_livinghello"):
                plugin = self.application.bridge.discover(name)
                if plugin is not None:
                    break
            note = getattr(plugin, "note_peer_block", None)
            if not callable(note):
                return
            codes = getattr(availability, "reason_codes", ()) or ()
            state = str(codes[0]) if codes else "sleep"
            message_id = ""
            obj = getattr(event, "message_obj", None)
            if obj is not None:
                message_id = str(getattr(obj, "message_id", "") or "")
            note(
                peer="livingemotion",
                reason="blocked_by_night:" + state,
                group_id=str(getattr(context, "scene_id", "") or ""),
                platform=str(getattr(context, "platform", "") or ""),
                session_kind="group",
                sender_id=str(getattr(context, "account_id", "") or ""),
                adapter_id=str(getattr(context, "adapter_id", "") or ""),
                message_id=message_id,
                detail="夜间睡眠状态，未参与判定",
            )
        except Exception:
            pass

    @filter.on_llm_request(priority=11000)
    async def supplement_request(self, event: AstrMessageEvent, request: ProviderRequest):
        try:
            await self.application.on_llm_request(event, request)
        except Exception as exc:
            native_step(self.application, event, "supplement_request", "failed", phase="prepare", exc=exc)
            raise

    @filter.on_llm_request(priority=-sys.maxsize - 1)
    async def buffer_final_request(self, event: AstrMessageEvent, request: ProviderRequest):
        if not coupling_allowed(self.context, "livingemotion"):
            return
        raw = event.get_extra("livingemotion:context")
        if not raw or self.application.closed or not self.application.config.enabled:
            return
        from .contracts import Context as SourceContext
        if self.application.effective_mode(SourceContext.from_dict(raw)) != "active":
            return
        # Third-party runners read this after the request hooks. Live mode in
        # the native runner always streams and has no guarded submission point.
        event.set_extra("enable_streaming", False)
        if event.get_extra("action_type") == "live":
            native_step(self.application, event, "buffer_final_request", "stopped",
                        reason="live_submission_unsupported")
            event.stop_event()
            event.set_extra("livingemotion:unavailable", "live_submission_unsupported")
        else:
            native_step(self.application, event, "buffer_final_request", "ready")

    @filter.on_llm_request(priority=-sys.maxsize - 2)
    async def arbitrate_future_tasks(self, event: AstrMessageEvent, request: ProviderRequest):
        if self.application.closed:
            return
        self.application._promises().ownership.wrap_tools(event, request)

    # LH、第三方防抖及 LE 自身的流式门禁都在此前执行。宿主遇到停止即跳出，
    # 因此被否决的请求不会在这里占用回复 ID；本钩子仍可在调用主模型前拒绝重入。
    @filter.on_llm_request(priority=-sys.maxsize - 11)
    async def admit_final_request(self, event: AstrMessageEvent, request: ProviderRequest):
        await self.application.admit_llm_request(event, request)

    @getattr(filter, "after_message_sent", lambda **kw: lambda fn: fn)(
        priority=-sys.maxsize - 2)
    async def remember_sent_promises(self, event: AstrMessageEvent):
        native_step(self.application, event, "after_message_sent", "observed")
        try:
            await self.application.on_reply_sent(event)
        except Exception as exc:
            native_step(self.application, event, "after_message_sent", "failed", exc=exc)
            raise

    @getattr(filter, "on_agent_begin", lambda **kw: lambda fn: fn)()
    async def observe_agent_begin(self, event: AstrMessageEvent, run_context):
        native_step(self.application, event, "agent_begin", "observed")

    @getattr(filter, "on_agent_done", lambda **kw: lambda fn: fn)()
    async def observe_agent_done(self, event: AstrMessageEvent, run_context, response):
        native_step(self.application, event, "agent_done", "observed")

    @filter.on_llm_response(priority=11000)
    async def confirm_consumption(self, event: AstrMessageEvent, response):
        if not coupling_allowed(self.context, "livingemotion"):
            return
        native_step(self.application, event, "on_llm_response", "observed")
        try:
            await self.application.mark_request_read(event)
        except Exception as exc:
            native_step(self.application, event, "confirm_consumption", "failed", exc=exc)
            raise

    # 必须排在 LivingHello 的发送前复核（priority=-sys.maxsize）之前：
    # 睡前晚安在这时并入 chain，才会被它的分段、表情装饰与逐包投递照常处理。
    # 与下方 submit_reply 同款防御式取钩子：测试桩与旧宿主可能没有这个钩子。
    @getattr(filter, "on_decorating_result", lambda **kw: lambda fn: fn)(
        priority=-sys.maxsize + 1)
    async def merge_closing(self, event: AstrMessageEvent):
        if not coupling_allowed(self.context, "livingemotion"):
            return
        try:
            await self.application.merge_closing_into_reply(event)
        except Exception as exc:
            # 并入失败只放弃晚安本身，绝不能拖垮正常回复的投递。
            native_step(self.application, event, "merge_closing", "failed", exc=exc)
            logger.warning("[LE-closing] 睡前晚安并入失败", exc_info=True)

    # 早于 LivingHello 的发送前复核（priority=-sys.maxsize）：先按原文提取
    # promise 标记并从可见正文移除，避免其被 LH 标点清理改写。落库仍在 after-sent。
    @getattr(filter, "on_decorating_result", lambda **kw: lambda fn: fn)(
        priority=-sys.maxsize + 2)
    async def capture_promise_marks(self, event: AstrMessageEvent):
        try:
            await self.application.capture_promise_marks(event)
        except Exception as exc:
            native_step(self.application, event, "capture_promise_marks", "failed", exc=exc)

    # Runs after LivingHello's last decoration. The time is a host submission
    # boundary; neither this hook nor after-sent proves platform delivery.
    @getattr(filter, "on_decorating_result", lambda **kw: lambda fn: fn)(
        priority=-sys.maxsize - 1)
    async def submit_reply(self, event: AstrMessageEvent):
        if not coupling_allowed(self.context, "livingemotion"):
            return
        outcome = "ok"
        try:
            allowed = await self.application.on_reply_submitted(event)
            if allowed is False:
                outcome = "blocked"
        except Exception as exc:
            # A failed final check cannot authorize a buffered response.
            allowed = False
            outcome = "error"
            native_step(self.application, event, "reply_submission", "failed",
                        reason="reply_validation_failed", exc=exc)
            event.set_extra("livingemotion:unavailable", "reply_validation_failed")
        if outcome == "blocked":
            # 只有状态机真的拦下回复才计数；校验异常不算「静音」。
            await self._alert_blocked_reply(event)
        elif outcome == "ok":
            self.reply_alert.record_allowed()
        if allowed is False:
            clear = getattr(event, "clear_result", None)
            if callable(clear):
                clear()
            event.stop_event()

    async def _alert_blocked_reply(self, event: AstrMessageEvent) -> None:
        """连续被拦到阈值就提醒一次：日志里留 ID，私聊里回一句话。"""
        if not self.reply_alert.record_blocked():
            return
        logger.warning("%s 连续 %d 次回复被状态机拦截",
                       ALERT_ID, self.reply_alert.threshold)
        route = _private_route(event)
        if route is None:
            return
        try:
            await self.context.send_message(route, self.application.bridge.chain(ALERT_TEXT))
        except Exception:
            logger.warning("%s 告警投递失败", ALERT_ID, exc_info=True)

    @filter.command("le_wake", priority=12000)
    async def wake(self, event: AstrMessageEvent):
        # Deep sleep can only be bypassed by the host's authenticated admin.
        if event.is_admin() is not True:
            return
        event.set_extra("livingemotion:control_request", "admin")
        await self.application.on_message(event)
        raw = event.get_extra("livingemotion:context")
        if raw:
            from .contracts import Context as SourceContext
            await self.application.advance_scope(SourceContext.from_dict(raw), action="night.wake")
        yield event.plain_result("livingEmotion: wake requested")

    async def terminate(self) -> None:
        if self.page_api is not None:
            self.page_api.stop_accepting()
        await self.application.terminate()
