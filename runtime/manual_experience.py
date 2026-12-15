"""Administrator private persona archives; no fabricated messaging event or route."""
import json
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from ..adapters.weather import OpenMeteoWeather
from ..adapters.memory.base import material_allowed
from ..config import Config
from ..contracts import Context, SceneKind, stable_key
from ..services.experience_input import build_diary_input
from ..services.manual_experience import ManualExperienceService, ManualSnapshot, accepted_day
from ..storage.experiences import owner_key
from ..domain.dreaming import six_emotions


class ManualExperienceRuntime:
    async def manual_persona(self):
        if self.closed or Config.from_mapping(self.native_config) != self.config:
            raise ValueError("executor_stopped")
        manager = getattr(self.host, "persona_manager", None)
        identifier = (self.config.persona_id if self.config.persona_mode == "explicit" else
                      getattr(manager, "default_persona", "") if self.config.persona_mode == "follow" else "")
        if not identifier or identifier == "[%None]":
            raise ValueError("persona_unavailable")
        persona = await manager.get_persona(identifier)
        if persona is None:
            raise ValueError("persona_unavailable")
        prompt = persona.system_prompt
        if not isinstance(prompt, str) or len(prompt) > 16000:
            raise ValueError("persona_unavailable")
        fingerprint = stable_key(identifier, prompt, persona.begin_dialogs)
        return identifier, prompt, fingerprint

    def private_archive_context(self, persona_id, fingerprint):
        # This context is never registered in source_contexts or _contexts. It cannot
        # become a QQ sending route or grant access to an external memory provider.
        return Context(
            "admin-private", persona_id, "livingemotion.console", "console", SceneKind.PRIVATE,
            "persona-archive", persona_revision=fingerprint, identity_revision="admin-private",
            audience=("admin-private",), route=None, instance_id=self.instance_id)

    async def capture_manual_experience(self, request_id, persona_id, kind, day=""):
        if kind not in ("diary", "dream"):
            raise ValueError("experience_kind_invalid")
        identifier, prompt, persona_revision = await self.manual_persona()
        if persona_id != identifier:
            raise ValueError("persona_changed")
        # 使用 LivingEmotion 自己的风格摘要，不把原生人格整段塞进请求。
        prompt = await self.persona_style(identifier, prompt)
        binding = await self.manual_model_binding(kind)
        context = self.private_archive_context(identifier, persona_revision)
        now = self.store.clock()
        _, timezone = accepted_day(now, self.config.timezone)
        local = datetime.fromtimestamp(now, ZoneInfo(timezone)).date()
        if day:
            if kind != "diary":
                raise ValueError("diary_date_invalid")
            try:
                selected = date.fromisoformat(day)
            except (TypeError, ValueError):
                raise ValueError("diary_date_invalid") from None
            if selected not in (local, local - timedelta(days=1)):
                raise ValueError("diary_backfill_out_of_range")
        else:
            selected = local
        day = selected.isoformat()
        start = datetime.combine(selected, time.min, ZoneInfo(timezone)).timestamp()
        end = datetime.combine(selected + timedelta(days=1), time.min, ZoneInfo(timezone)).timestamp()
        real_contexts = tuple(
            source for source in await self.store.list_contexts()
            if source.instance_id == self.instance_id
            and source.persona_id == identifier
            and source.scene_kind != SceneKind.PUBLIC_COMMENT
        )
        memory_context = next(
            (source for source in real_contexts
             if source.scene_kind == SceneKind.PRIVATE), None,
        ) or (real_contexts[0] if real_contexts else None)
        # External LivingMemory only accepts a real host event; reuse the live
        # source for the same memory context and otherwise fall back locally.
        memory_event = None
        bridge = getattr(self, "bridge", None)
        if bridge is not None and memory_context is not None:
            try:
                source = await bridge.current(memory_context)
                if source is not None:
                    memory_event = source.event()
            except Exception:
                memory_event = None
        diary_input = await build_diary_input(
            self.store, context,
            day_start=start, day_end=end, now=now, timezone=timezone,
            memory=self.memory, memory_context=memory_context,
            memory_event=memory_event,
            mood_context=memory_context,
            contexts=real_contexts,
        )
        materials = tuple(
            item for item in diary_input.materials
            if item.evidence.context.account_id
            and material_allowed(item, item.evidence.context, now)
        )
        sources = {
            source.scope_key: (source, await self.store.get_generation(source))
            for source in diary_input.source_contexts
        }
        sources[context.scope_key] = (context, await self.store.get_generation(context))
        generations = tuple(sources.values())
        fingerprint = stable_key(persona_revision, self.revision, binding.fingerprint)
        mood = diary_input.mood
        current_emotions = dict(mood.get("current_emotions") or {})
        return ManualSnapshot(
            request_id, context, kind, day, timezone, now, prompt,
            fingerprint, binding, generations, materials,
            min(2000, self.config.experience_body_chars), self.config.home_city,
            getattr(self.config, kind + "_retention_days"), mood,
            json.loads(self.config.dream_theme_pool), current_emotions,
            relationships=diary_input.relationships,
            source_summary=dict(diary_input.stats),
            input_tokens=self.config.model_input_tokens,
        )

    async def weather_emotions(self, affect):
        """六维情绪 = 五维的纯函数投影。

        天气已下沉为四维回落目标的偏移（见 decay_affect 的 drift），不再在这里
        叠加：往派生量加常数会在 negative=0（愉悦为正）时凭空造出悲伤。
        保留方法名与签名，避免改动调用方。
        """
        from ..domain.dreaming import six_emotions
        return six_emotions(affect)

    async def manual_snapshot_current(self, snapshot):
        try:
            identifier, _, revision = await self.manual_persona()
            binding = await self.manual_model_binding(snapshot.kind)
            if identifier != snapshot.context.persona_id or stable_key(
                    revision, self.revision, binding.fingerprint) != snapshot.fingerprint:
                return False
            return all([await self.store.get_generation(c) == g for c, g in snapshot.generations])
        except Exception:
            return False

    async def commit_manual_snapshot(self, snapshot, entry):
        async with self._config_lock:
            if not await self.manual_snapshot_current(snapshot):
                raise ValueError("persona_or_model_changed")
            await self.store.commit_manual_experience(snapshot.request_id, entry)

    async def initialize_manual_experience(self):
        await self.store.recover_experience_jobs()
        self._manual_weather = OpenMeteoWeather(clock=self.store.clock)
        self.manual_experience = ManualExperienceService(
            self.store, capture=self.capture_manual_experience, current=self.manual_snapshot_current,
            commit=self.commit_manual_snapshot, weather=self._manual_weather)

    async def console_experience_generate(self, request_id, persona_id, kind, *, actor_id, day=""):
        from .console import ApplicationError
        self._open()
        self._actor(actor_id, "控制台手动生成/重写")
        await self.refresh_config()
        # 手动梦境是强制生成：睡眠时长、REM、夜间窗口、每晚次数上限一律不拦，
        # 唯一前提是「梦境生成」这个开关开着（手动链路本来也不走自动门禁）。
        if kind == "dream" and not self.config.dream_enabled:
            raise ApplicationError("validation_error", "梦境生成已在设置里关闭，请先开启梦境生成。")
        try:
            identifier, _, _ = await self.manual_persona()
            if identifier != persona_id:
                raise ValueError("persona_changed")
            target_day = day or accepted_day(self.store.clock(), self.config.timezone)[0]
            previous = await self.store.experience_job(request_id, owner_key(self.instance_id, identifier))
            if previous:
                if previous["kind"] != kind or previous["day"] != target_day:
                    raise ValueError("request_identity_conflict")
                return previous
            active = await self.store.latest_experience_job(owner_key(self.instance_id, identifier), kind)
            if active and active["status"] in ("queued", "running") and active["day"] == target_day:
                return active
            return await self.manual_experience.submit(request_id, persona_id, kind, day=day)
        except ValueError as exc:
            if str(exc) in ("persona_changed", "request_identity_conflict"):
                raise ApplicationError("version_conflict", "人格或请求身份已变化，请刷新") from None
            if str(exc) in ("diary_date_invalid", "diary_backfill_out_of_range"):
                raise ApplicationError("validation_error", "日记日期只能是今天或昨天") from None
            raise ApplicationError("unavailable", "手动生成不可用：" + (
                str(exc) if str(exc) in ("queue_full", "persona_unavailable", "executor_stopped",
                                        "provider_budget_contract_unavailable") else "model_unavailable")) from None

    async def console_experience_task(self, request_id):
        from .console import ApplicationError
        self._open()
        await self.refresh_config()
        identifier, _, _ = await self.manual_persona()
        result = await self.store.experience_job(request_id, owner_key(self.instance_id, identifier))
        if result is None:
            raise ApplicationError("validation_error", "当前人格下没有这个生成请求")
        return result

    async def manual_experience_state(self):
        identifier, _, revision = await self.manual_persona()
        day, timezone = accepted_day(self.store.clock(), self.config.timezone)
        owner = owner_key(self.instance_id, identifier)
        state = {"persona_id": identifier, "day": day, "timezone": timezone,
                 "timezone_defaulted": not bool(self.config.timezone), "scope": "persona_private"}
        for kind in ("diary", "dream"):
            job = await self.store.latest_experience_job(owner, kind)
            daily = await self.store.daily_revision(owner, kind, day)
            state[kind] = job or {"status": "idle", "reason_code": ""}
            state[kind + "_today"] = daily
        return state
