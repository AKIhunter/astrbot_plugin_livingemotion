"""Absolute-time night scheduler. Every mutation is version/generation guarded."""

from __future__ import annotations

import asyncio
from contextvars import ContextVar
from dataclasses import replace
from datetime import datetime, time, timedelta
from pathlib import Path
from time import monotonic, time as wall_clock
from traceback import walk_tb
from zoneinfo import ZoneInfo

from astrbot.api import logger

from ..contracts import (
    ActorRole, Context, Event, Availability, NightPhase, NightState, SceneKind, SleepState, StateWrite, stable_key, to_dict,
)
from ..domain.night import (
    SleepCycle,
    advance_night,
    advance_life,
    apply_reply_receipt,
    begin_sleep,
    chat_wake,
    chat_wake_eligible,
    finish_waking,
    life_policy,
    night_availability,
    sleepless_state,
    start_life_reply,
    submit_life_reply,
    wake_night,
)
from ..services.catchup import CatchupPolicy, build_catchup, catchup_intent
from ..services.experience import ExperienceService, log_dream_skip
from .diagnostics import record_runtime
from .projector import snapshot

NIGHT_DISPLAY_ONLY = ContextVar("livingemotion_night_display_only", default=False)
_PLUGIN_ROOT = Path(__file__).resolve().parents[1]
_TICK_LOG_INTERVAL = 30 * 60
_TICK_LOG_KEYS = 64


def _fault_site(exc):
    site = "outside_plugin"
    for frame, line in walk_tb(exc.__traceback__):
        file = Path(frame.f_code.co_filename)
        if file.suffix == ".py" and file.is_relative_to(_PLUGIN_ROOT):
            site = f"{file.name}:{line} {frame.f_code.co_name}"
    return site


def _capture_tick_failure(store, state, exc, logged):
    at = wall_clock()
    stage, exc_type, site = state["stage"], type(exc).__name__, _fault_site(exc)
    signature = stage, exc_type, site
    previous = state["fault"]
    same = previous is not None and signature == (
        previous["stage"], previous["exception_type"], previous["site"])
    fault = {
        "at": at, "stage": stage, "exception_type": exc_type, "site": site,
        "first_at": previous["first_at"] if same else at,
        "count": previous["count"] + 1 if same else 1,
    }
    state["fault"] = fault
    now = monotonic()
    last_logged = logged.get(signature)
    if last_logged is not None and now - last_logged < _TICK_LOG_INTERVAL:
        return
    logged[signature] = now
    if len(logged) > _TICK_LOG_KEYS:
        del logged[min(logged, key=logged.__getitem__)]
    record_runtime(store, "scheduler_tick_failed", **fault)
    try:
        # 只传异常类名和代码位置，避免终端打印异常正文或源码行。
        logger.exception("[LE-scheduler] tick 失败 stage=%s site=%s exc=%s count=%s",
                         stage, site, exc_type, fault["count"], exc_info=False)
    except Exception:
        pass


class NightRuntime:
    def _sleep_allowed(self):
        # Legacy permissions migrate in Config; no hidden runtime switch.
        return bool(self.config.allow_sleep)

    def _night_v2(self):
        return getattr(self.config, "night_policy_version", 1) == 2 and bool(self.config.timezone)

    async def _pending_life_state(self, context):
        """A missing timezone must not replay v1 energy math over persisted v2."""
        record = await self.store.get_state(context, "night")
        return bool(record and record.value.get("policy_version") == 2)

    def _night_random(self, low, high):
        # Injectable inclusive source; no process-local sleep/wake result cache.
        import random
        source = getattr(self, "night_random", None)
        return (source or random.randint)(low, high)

    def night_timeline(self, now, *, state=None):
        """Preview absolute dates without drawing a new lie-in for an old cycle."""
        config = self.config
        tz = ZoneInfo(config.timezone)
        current = datetime.fromtimestamp(now, tz)
        start = datetime.combine(current.date(), time.fromisoformat(config.fatigue_start), tz)
        if current < start:
            start -= timedelta(days=1)
        deep = datetime.combine(start.date(), time.fromisoformat(config.deep_sleep_at), tz)
        wake = datetime.combine(start.date(), time.fromisoformat(config.wake_at), tz)
        if deep <= start:
            deep += timedelta(days=1)
        if wake <= deep:
            wake += timedelta(days=1)
        identifier = stable_key("night", start.timestamp(), config.timezone)
        lie = state.lie_in_minutes if state and (
            state.cycle_id == identifier or state.base_wake_at == wake.timestamp()
        ) else None
        target = wake.timestamp() + (lie or 0) * 60
        return {
            "cycle_id": identifier, "start": start.timestamp(), "drowsy": None,
            "deep": deep.timestamp(), "base_wake": wake.timestamp(), "wake": target,
            "lie_in_minutes": lie,
        }

    def _life_cycle(self, state, now):
        config = self.config
        if not self._sleep_allowed() or not config.timezone:
            return None
        timeline = self.night_timeline(now, state=state)
        # Existing admitted replies may finish across natural wake time.
        if (state.cycle_id and (state.cycle_kind in ("nap", "manual", "recovery", "awake")
                               or state.deep_sleep_at is None)
                and not (timeline["deep"] <= now < timeline["wake"]
                         or state.updated_at < timeline["wake"] <= now)):
            return None
        if (state.wake_at is not None and state.wake_at > now and state.cycle_id
                and not (state.cycle_kind in ("nap", "manual", "recovery")
                         and (timeline["deep"] <= now < timeline["wake"]
                              or state.updated_at < timeline["wake"] <= now))):
            return None
        # A persisted night target remains authoritative past fatigue_end.
        if (timeline["start"] <= now < timeline["wake"]
                or state.updated_at < timeline["wake"] <= now):
            # 跨起床时刻的离线推进仍需结算最近一次固定沉睡，不能漏掉满精力恢复。
            lie = timeline["lie_in_minutes"]
            if lie is None:
                lie = self._night_random(config.lie_in_min_minutes, config.lie_in_max_minutes)
            return SleepCycle(
                timeline["cycle_id"], "night", timeline["start"],
                timeline["base_wake"] + lie * 60, timeline["deep"], timeline["drowsy"],
                timeline["base_wake"], lie,
            )
        if config.nap_enabled:
            tz = ZoneInfo(config.timezone)
            current = datetime.fromtimestamp(now, tz)
            start = datetime.combine(current.date(), time.fromisoformat(config.nap_start), tz)
            end = datetime.combine(current.date(), time.fromisoformat(config.nap_end), tz)
            if end <= start:
                if current < end:
                    start -= timedelta(days=1)
                else:
                    end += timedelta(days=1)
            if start <= current < end:
                return SleepCycle(stable_key("nap", start.timestamp(), config.timezone),
                                  "nap", start.timestamp(), end.timestamp())
        return None

    def _recovery_cycle(self, state, now):
        """Persist one deadline per recovery; existing cycles keep their saved target."""
        config = self.config
        if not config.recovery_follow_wake_at:
            # 自定义时长不借用固定沉睡时间；夜间周期由 _life_cycle 优先接管。
            minutes = max(1, min(1440, config.recovery_max_minutes))
            return SleepCycle(stable_key("recovery", now, config.timezone),
                              "recovery", now, now + minutes * 60)
        tz = ZoneInfo(config.timezone)
        current = datetime.fromtimestamp(now, tz)
        base = datetime.combine(current.date(), time.fromisoformat(config.wake_at), tz)
        if (state.base_wake_at is not None and state.wake_at is not None
                and state.wake_at > now and state.lie_in_minutes is not None):
            base = datetime.fromtimestamp(state.base_wake_at, tz)
            lie = state.lie_in_minutes
        else:
            if base.timestamp() <= now:
                base += timedelta(days=1)
            lie = self._night_random(config.lie_in_min_minutes, config.lie_in_max_minutes)
        deep = datetime.combine(base.date(), time.fromisoformat(config.deep_sleep_at), tz)
        if deep >= base:
            deep -= timedelta(days=1)
        return SleepCycle(
            stable_key("recovery", now, config.timezone), "recovery", now,
            base.timestamp() + lie * 60,
            deep.timestamp() if self._sleep_allowed() else None,
            base_wake=base.timestamp(), lie_in_minutes=lie,
        )

    def _fatigue_windows(self, start, now):
        tz = ZoneInfo(self.config.timezone)
        day = datetime.fromtimestamp(start, tz).date() - timedelta(days=1)
        last = datetime.fromtimestamp(now, tz).date()
        # Long-offline recovery is capped only in work, not time: before the last
        # week rates saturate at a bound, and no old actions are replayed.
        if (last - day).days > 370:
            day = last - timedelta(days=370)
        windows = []
        while day <= last:
            left = datetime.combine(day, time.fromisoformat(self.config.fatigue_start), tz)
            right = datetime.combine(day, time.fromisoformat(self.config.fatigue_end), tz)
            if right <= left:
                right += timedelta(days=1)
            if right.timestamp() >= start and left.timestamp() <= now:
                windows.append((left.timestamp(), right.timestamp()))
            day += timedelta(days=1)
        return tuple(windows)

    def _advance_life(self, state, now, runtime=None):
        if not self._sleep_allowed():
            if runtime is not None:
                runtime.pop("manual_wake_until", None)
            return advance_life(state, now=now, allow_sleep=False)
        manual_until = (runtime or {}).get("manual_wake_until", 0)
        cycle = self._life_cycle(state, now) if manual_until <= now else None
        if cycle is not None and cycle.wake <= manual_until:
            # 管理员取消的固定沉睡不能在截止之后被离线结算重新奖励满精力。
            cycle = None
        return advance_life(
            state, now=now, cycle=cycle,
            fatigue_windows=self._fatigue_windows(state.updated_at, now),
            policy=life_policy(self.config),
            allow_sleep=self._sleep_allowed(),
            recovery_cycle_factory=(None if manual_until > now
                                    else self._recovery_cycle),
        )

    async def initialize_state_scope(self, context):
        return await self.store.initialize_state_mode(
            context, shared=getattr(self.config, "persona_shared_state", False),
        )

    async def night_snapshot(self, context):
        if NIGHT_DISPLAY_ONLY.get():
            return await self.night_display_snapshot(context)
        if self._night_v2():
            result = await self.advance_scope(context)
            if result is None:
                raise ValueError("night_state_unavailable")
            return result
        night = snapshot(await self.store.get_state(context, "night"), NightState,
                         updated_at=self.store.clock())
        if not self._sleep_allowed():
            return sleepless_state(night, now=self.store.clock())
        if night.policy_version == 2:
            return night
        return advance_night(night, now=self.store.clock(), enabled=self._sleep_allowed())

    async def night_display_snapshot(self, context):
        """页面只投影现有周期；自动刷新不能推进/写入睡眠状态。"""
        night = snapshot(await self.store.get_state(context, "night"), NightState,
                         updated_at=self.store.clock())
        if not self._sleep_allowed():
            return sleepless_state(night, now=self.store.clock())
        if self._night_v2():
            current, _ = advance_life(
                night, now=self.store.clock(), policy=life_policy(self.config),
                fatigue_windows=self._fatigue_windows(night.updated_at, self.store.clock()),
                allow_sleep=self._sleep_allowed())
            return current
        if night.policy_version == 2:
            return night
        return advance_night(night, now=self.store.clock(), enabled=self._sleep_allowed())

    async def availability(self, context, *, exempt=False):
        if self.effective_mode(context) != "active" or context.scene_kind == SceneKind.PUBLIC_COMMENT:
            return Availability(False, ("mode_or_source_unavailable",))
        try:
            state = await self.night_snapshot(context)
        except Exception:
            return Availability(False, ("state_unavailable",), block_chat=False)
        if self._night_v2() or state.policy_version == 2:
            allowed = (not self._sleep_allowed()
                       or self._night_v2() and state.display_state in
                       (SleepState.AWAKE, SleepState.GROGGY, SleepState.DROWSY))
            # Exempt is not a chat-wake bypass for deep sleep; authenticated
            # manual wake changes the state via advance_scope(action=night.wake).
            reason = (f"night_{state.display_state.value}" if self._night_v2()
                      else "night_timezone_required")
            return Availability(allowed, (reason,), not allowed)
        return night_availability(state, now=self.store.clock(),
                                  block_chat=self.config.night_block_chat, exempt=exempt,
                                  enabled=self._sleep_allowed())

    async def reply_started(self, context, reply_id, *, expected_generation=None):
        if not self._night_v2():
            if await self._pending_life_state(context) and self._sleep_allowed():
                return {"allowed": False, "status": "rejected",
                        "reason_code": "night_timezone_required", "ticket": None}
            return {"allowed": True, "status": "accepted", "reason_code": "night_v1",
                    "ticket": None}
        if self.effective_mode(context) != "active" or not await self.validate_context(context):
            return {"allowed": False, "status": "rejected", "reason_code": "context_changed"}

        def transform(state, runtime, now, attempt):
            state, changes = self._advance_life(state, now, runtime)
            state, allowed = start_life_reply(state, now=now, policy=life_policy(self.config))
            return state, changes, {"allowed": allowed,
                                    "reason_code": "reply_started" if allowed else "sleep_blocks_reply"}
        return await self.store.night_operation(
            context, transform, operation="reply_started", reply_id=reply_id,
            expected_generation=expected_generation,
        )

    async def reply_submitted(self, context, reply_id, *, ticket=None):
        """First final result enters host output, NOT evidence of delivery."""
        if not self._night_v2():
            if await self._pending_life_state(context) and self._sleep_allowed():
                return {"allowed": False, "status": "rejected",
                        "reason_code": "night_timezone_required"}
            return {"allowed": True, "status": "accepted", "reason_code": "night_v1"}
        if self.effective_mode(context) != "active" or not await self.validate_context(context):
            return {"allowed": False, "status": "rejected", "reason_code": "context_changed"}

        def transform(state, runtime, now, attempt):
            state, changes = self._advance_life(state, now, runtime)
            deadline = state.wake_window_deadline
            # 正常睡醒会清掉唤醒会话；同周期内已获准的在途回复仍可完成。
            # 提前清理、换会话或换周期不能借此放行。
            settled_wake = (
                bool(attempt["wake_session"]) and state.wake_session is None
                and state.display_state in (SleepState.AWAKE, SleepState.GROGGY)
                and state.wake_at is not None
                and attempt["started_at"] < state.wake_at <= now
                and attempt["cycle_id"] == state.cycle_id
            )
            valid = not self._sleep_allowed() or (
                state.display_state != SleepState.DEEP_SLEEP
                and (deadline is None or now < deadline)
                and (not attempt["wake_session"]
                     or attempt["wake_session"] == state.wake_session or settled_wake)
                and attempt["cycle_id"] == state.cycle_id
            )
            if not valid:
                return state, changes, {"allowed": False, "reason_code": "reply_submission_expired"}
            state, charge = submit_life_reply(
                state, now=now, policy=life_policy(self.config),
                allow_sleep=self._sleep_allowed(),
                pending_wake_replies=attempt.get("pending_wake_replies", 0),
            )
            return state, (*changes, *charge), {"allowed": True, "reason_code": "reply_submitted"}
        return await self.store.night_operation(
            context, transform, operation="reply_submitted", reply_id=reply_id, ticket=ticket,
        )

    async def wake_attempt(self, context, event):
        if not self._night_v2():
            return {"allowed": False, "status": "rejected", "reason_code": "night_v1"}
        if self.effective_mode(context) != "active" or not await self.validate_context(context):
            return {"allowed": False, "status": "rejected", "reason_code": "context_changed"}

        def transform(state, runtime, now, attempt):
            state, changes = self._advance_life(state, now, runtime)
            if not now - 7200 <= event.occurred_at <= now:
                return state, changes, {"allowed": False, "reason_code": "wake_event_expired"}
            dice = (self._night_random(0, 9), self._night_random(0, 9)) if (
                state.wake_score is None and state.energy < 10
                and chat_wake_eligible(state, event, policy=life_policy(self.config))
            ) else (0, 0)
            state, allowed, reason = chat_wake(state, event, policy=life_policy(self.config),
                                              dice=dice)
            if allowed or reason == "wake_roll_failed":
                changes = (*changes, {"occurred_at": now, "category": "wake",
                                     "before_units": state.energy_units,
                                     "after_units": state.energy_units, "reason_code": reason})
            return state, changes, {"allowed": allowed, "reason_code": reason}
        return await self.store.night_operation(context, transform, operation="wake", event=event)

    async def begin_reply(self, context, attempt_id):
        return bool((await self.reply_started(context, attempt_id))["allowed"])

    async def submit_reply(self, context, submission_id, *, attempt_id=None):
        # submission_id must be the stable logical reply ID, not a chunk/TTS ID.
        identifier = attempt_id or submission_id
        ticket = await self.store.reply_ticket(context, identifier) if self._night_v2() else None
        return bool((await self.reply_submitted(context, identifier, ticket=ticket))["allowed"])

    async def try_chat_wake(self, context, event_key, is_private, native_at_bot):
        if type(is_private) is not bool or type(native_at_bot) is not bool:
            return False
        if is_private != (context.scene_kind == SceneKind.PRIVATE):
            return False
        event = await self.store.archived_event(context, event_key)
        if event is None:
            return False
        if native_at_bot and context.scene_kind == SceneKind.GROUP:
            event = replace(event, signals=(*event.signals, "native_bot_mention"))
        return bool((await self.wake_attempt(context, event))["allowed"])

    def sleep_window(self, now):
        config = self.config
        if not config.timezone or not self._sleep_allowed():
            return None
        tz = ZoneInfo(config.timezone)
        current = datetime.fromtimestamp(now, tz)
        start = datetime.combine(current.date(), time.fromisoformat(config.sleep_at), tz)
        end = datetime.combine(current.date(), time.fromisoformat(config.wake_at), tz)
        if end <= start:
            if current < end:
                start -= timedelta(days=1)
            else:
                end += timedelta(days=1)
        return (start.timestamp(), end.timestamp()) if start <= current < end else None

    async def advance_scope(self, context, *, recovering=False, action=None):
        if context.scene_kind == SceneKind.PUBLIC_COMMENT or not self.config.enabled:
            return None
        if action == "night.sleep" and not self._sleep_allowed():
            return None
        if self._night_v2():
            if action and not await self.validate_context(context):
                return None
            def transform(state, runtime, now, attempt):
                # 手动作息是管理员的一次性指令：只改作息状态，绝不改动精力。
                # 之前的实现会让手动叫醒后精力跳到满值，用户看到的就是"刷满"。
                before_units = state.energy_units
                state, changes = self._advance_life(state, now, runtime)
                if not self._sleep_allowed():
                    return state, changes, {"allowed": True, "reason_code": "sleep_disabled"}
                if action == "night.wake":
                    manual_wake_until = (state.wake_at if state.wake_at is not None
                                         and state.wake_at > now
                                         else self.night_timeline(now)["wake"])
                    state = replace(
                        state, display_state=SleepState.AWAKE, phase=NightPhase.AWAKE,
                        wake_at=now, cycle_id=None, sleep_started_at=None, sleep_stage=None,
                        deep_sleep_at=None, drowsy_at=None, wake_score=None, wake_failures=0,
                        wake_session=None, wake_replies_used=0, wake_reply_limit=0,
                        first_reply_submitted_at=None, wake_window_deadline=None, quiet_since=now,
                        reason_codes=("manual_wake",),
                    )
                    # Suppress re-entering this planned cycle after admin wake.
                    runtime["manual_wake_until"] = manual_wake_until
                elif action == "night.sleep":
                    runtime.pop("manual_wake_until", None)
                    cycle = self._recovery_cycle(state, now)
                    state = replace(state, wake_at=None)
                    # 手动入睡也须先获得睡眠总开关授权。
                    state, added = advance_life(state, now=now, cycle=cycle,
                                               policy=life_policy(self.config),
                                               allow_sleep=self._sleep_allowed())
                    state = replace(state, display_state=SleepState.DEEP_SLEEP,
                                    phase=NightPhase.ASLEEP,
                                    sleep_started_at=state.sleep_started_at or now)
                    changes = (*changes, *added)
                elif runtime.get("manual_wake_until", 0) > now:
                    state = replace(state, display_state=SleepState.AWAKE, phase=NightPhase.AWAKE,
                                    wake_at=None, cycle_id=None, cycle_started_at=None,
                                    deep_sleep_at=None, drowsy_at=None, sleep_started_at=None,
                                    sleep_stage=None)
                if action:
                    # 恢复动手前的精力值：手动操作不结算、不奖励、不惩罚。
                    if before_units is not None:
                        state = replace(state, energy_units=before_units,
                                        energy=before_units / 10)
                    changes = (*changes, {
                        "occurred_at": now, "category": "manual",
                        "before_units": before_units if before_units is not None
                        else state.energy_units,
                        "after_units": state.energy_units,
                        "reason_code": action,
                    })
                return state, changes, {"allowed": True, "reason_code": action or "night_clock"}
            result = await self.store.night_operation(
                context, transform, operation="manual" if action else "tick",
            )
            return result.get("night") if result["status"] == "accepted" else None
        generation = await self.store.get_generation(context)
        for _ in range(3):
            now = self.store.clock()
            record = await self.store.get_state(context, "night")
            night = snapshot(record, NightState, updated_at=now)
            if night.policy_version == 2 and self._sleep_allowed():
                # Keep absolute windows, energy units and attempts intact until
                # the configured life policy can resume them.
                return night
            runtime = dict(record.value.get("_runtime", {})) if record else {}
            night = advance_night(night, now=now, enabled=self._sleep_allowed(),
                                  recovering=recovering)
            if action == "night.wake":
                night = wake_night(night, now=now, reason="manual",
                                   enabled=self._sleep_allowed())
            elif action == "night.sleep":
                night = begin_sleep(night, context, now=now, wake_at=now + 8 * 3600,
                                    manual=True, enabled=self._sleep_allowed())
            elif not recovering and self.effective_mode(context) == "active":
                window = self.sleep_window(now)
                if window and runtime.get("schedule_key") != str(window[0]):
                    # Mark the window once, including when settling cannot complete.
                    runtime["schedule_key"] = str(window[0])
                    pending = self._pending_replies.get(context.scope_key)
                    message_id = pending[0] if pending and pending[1] > now else None
                    night = begin_sleep(night, context, now=now, wake_at=window[1],
                                        message_id=message_id, enabled=self._sleep_allowed())
            rows = []
            watermark = await self.store.human_watermark(context)
            policy = CatchupPolicy(max_rows=min(200, self.config.window_per_scope))
            if night.phase == NightPhase.WAKING:
                rows = await self.store.read_window(
                    context, after_seq=night.unread_watermark, limit=policy.max_rows,
                )
            catchup = build_catchup(
                night, context, rows, now=now, high_watermark=watermark,
                generation=generation, runtime=runtime.get("catchup", {}), policy=policy,
            )
            night, runtime["catchup"] = catchup["night"], catchup["runtime"]
            intent = None
            if (not recovering and catchup["summary"] is not None
                    and not catchup["has_more"] and self.config.autonomy_enabled):
                intent = catchup_intent(catchup["summary"], night, context,
                                        now=now, generation=generation)
            if night.phase == NightPhase.WAKING and not catchup["has_more"]:
                night = finish_waking(night, now=now, enabled=self._sleep_allowed())
            if self.closed or not self.config.enabled:
                return None
            if action and not await self.validate_context(context, generation):
                return None
            result = await self.store.write_states(context, generation, (
                StateWrite("night", {**to_dict(night), "_runtime": runtime},
                           record.version if record else 0,
                           owner=record.owner if record else self.store.state_owner(context)),
            ))
            if result.accepted:
                if intent and self.effective_mode(context) == "active":
                    self.spawn_action(self.behavior.execute_intent(intent))
                return night
            if result.reason_code != "version_conflict":
                return None
        return None

    async def night_guard(self, context, original, *, identity_guard=None):
        if self.effective_mode(context) != "active" or not self._sleep_allowed():
            return False
        record = await self.store.get_state(context, "night")
        if record is None:
            return False
        persisted = snapshot(record, NightState)
        now = self.store.clock()
        if persisted.updated_at > now:
            return False
        # 校验仅投影当前周期，不写入状态或生成新周期，以免使已选素材失效。
        if self._night_v2():
            current, _ = advance_life(
                persisted, now=now, policy=life_policy(self.config),
                allow_sleep=self._sleep_allowed(),
            )
        elif persisted.policy_version == 2:
            return False
        else:
            current = advance_night(persisted, now=now, enabled=self._sleep_allowed())
        # 只复核「仍在同一段睡眠里且没到起床时间」；不再要求正好 REM。
        # 自动做梦的时长门槛由 ExperienceService 按 dream_start_after_minutes 判定。
        return (current.phase == NightPhase.ASLEEP
                and current.sleep_started_at is not None
                and current.sleep_started_at == original.sleep_started_at
                and current.wake_at is not None and now < current.wake_at
                and await (identity_guard or self.validate_context)(context))


    async def confirm_reply(self, receipt):
        """Trusted transport-confirmation port, not a model or HTTP callback."""
        if self._night_v2():
            return False
        context = receipt.context
        generation = await self.store.get_generation(context)
        for _ in range(3):
            if not await self.validate_context(context, generation):
                return False
            record = await self.store.get_state(context, "night")
            if record is None:
                return False
            if record.value.get("policy_version") == 2:
                return False
            night = apply_reply_receipt(snapshot(record, NightState), receipt,
                                        now=self.store.clock(), enabled=self._sleep_allowed())
            result = await self.store.write_states(context, generation, (
                StateWrite("night", {**record.value, **to_dict(night)}, record.version,
                           owner=record.owner),
            ))
            if result.reason_code != "version_conflict":
                return result.accepted

    def spawn_action(self, work):
        async def bounded():
            try:
                return await work
            except asyncio.CancelledError:
                raise
            except Exception:
                self._task_fault = "background_action_failed"
        task = asyncio.create_task(bounded(), name="livingemotion-action")
        self._actions.add(task)
        task.add_done_callback(self._actions.discard)
        return task

    async def _tick_loop(self):
        from ..storage.console_data import refresh_relationship_lists, relationship_list_delay
        state = self._scheduler_state = {
            "stage": None, "in_flight": False, "started_at": None,
            "finished_at": None, "last_success_at": None, "fault": None,
        }
        logged = {}
        while not self.closed and self.config.enabled:
            await asyncio.sleep(min(self.config.scheduler_seconds,
                                    relationship_list_delay(self.store.clock(), self.config)))
            state.update(stage="relationship_refresh", in_flight=True, started_at=wall_clock())
            try:
                # 即使无人打开控制台，零点也更新日列表；3D 和运行时好感继续实时计算。
                await refresh_relationship_lists(self.store, self.instance_id, self.config)
                state["stage"] = "tick"
                await self.tick()
                self._task_fault = ""
                state.update(last_success_at=wall_clock(), fault=None)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                self._task_fault = "scheduler_tick_failed"
                _capture_tick_failure(self.store, state, exc, logged)
            finally:
                state.update(in_flight=False, finished_at=wall_clock())

    async def _manual_persona_text(self, context) -> str:
        """手动生成时的人格文本：不依赖实时事件，按已记录的会话路由现取。

        取不到就用空串（生成仍然只依据已入库素材），绝不为了凑字段编造人格。
        """
        adapter = getattr(self.bridge, "persona", None)
        if adapter is None:
            return ""
        try:
            snapshot = await adapter.resolve(context)
            prompt = getattr(getattr(snapshot, "persona", None), "prompt", "")
        except Exception:
            return ""
        if not isinstance(prompt, str) or len(prompt) > 16000:
            return ""
        return await self.persona_style(context.persona_id, prompt)

    async def queue_experience(
        self, context, kind: str, *, manual: bool = False, night: NightState | None = None,
        day: str | None = None, contexts=None,
    ) -> dict:
        """可信管理端/定时器共用入口。

        manual=True：管理员在控制台显式点了按钮。此时不要求"此刻有实时消息"，
        也不要求梦境睡够时长——素材早已入库，人格按已记录的路由现取。
        """
        if kind not in ("diary", "dream"):
            return {"status": "rejected", "reason_code": "experience_kind_invalid"}
        if manual:
            from uuid import uuid4
            return await self.console_experience_generate(
                str(uuid4()), (await self.manual_persona())[0], kind, actor_id="console")
        day = day or datetime.fromtimestamp(self.store.clock(), ZoneInfo(
            self.config.timezone or "Asia/Shanghai")).date().isoformat()
        # 自动梦境被前置门禁拦下时原本只剩一个返回值，页面之外看不到；补一条
        # 去重日志。queue_dream 内部的门禁会按更细的原因自己记日志。
        dream_key = f"auto:{context.scope_key}" if kind == "dream" else ""

        def log_skip(reason):
            if dream_key:
                log_dream_skip(reason, key=dream_key, store=self.store,
                               scope_key=context.scope_key)

        if await self.store.auto_daily_blocked(context, kind, day):
            log_skip("daily_content_preserved")
            return {"status": "skipped", "reason_code": "daily_content_preserved"}
        result = {"status": "skipped", "reason_code": "generation_disabled"}
        service = None
        try:
            if (not self.closed and self.config.enabled and self.config.mode == "active"
                    and getattr(self.config, kind + "_enabled")):
                if self.effective_mode(context) != "active":
                    result = {"status": "skipped", "reason_code": "observe_only"}
                    log_skip("observe_only")
                else:
                    source = await self.bridge.current(context)
                    persistent = source is None
                    persisted_prompt = (await self.automatic_persona(context))[0] if persistent else ""
                    if not persistent and not await self.validate_context(context):
                        result = {"status": "rejected", "reason_code": "context_changed"}
                        log_skip("context_changed")
                    else:
                        persona_text = (await self.persona_style(
                                            context.persona_id, source.persona.prompt)
                                        if source is not None
                                        else await self.persona_style(
                                            context.persona_id, persisted_prompt))
                        service = (await self.experience_service(context, persistent=True)
                                   if persistent else await self.experience_service(context))
                        memory_event = None
                        if source is not None:
                            try:
                                memory_event = source.event()
                            except Exception:
                                memory_event = None
                        if kind == "diary":
                            result = await service.queue_diary(
                                context, day=day, persona_text=persona_text, manual=manual,
                                contexts=contexts, memory_event=memory_event,
                            )
                        else:
                            if night is None:
                                night = await self.night_snapshot(context)
                            if not isinstance(night, NightState):
                                raise ValueError("night_state_unavailable")
                            result = await service.queue_dream(
                                context, night, persona_text=persona_text, manual=manual,
                            )
            elif dream_key:
                log_skip("generation_disabled")
        except ValueError as exc:
            # 只公开约定的诊断码，不把供应商异常消息传给控制台。
            code = str(exc)
            if code not in {
                "provider_budget_contract_unavailable", "provider_budget_contract_unsupported",
                "model_unavailable", "experience_service_limit", "night_state_unavailable",
                "persona_unavailable", "source_unavailable", "context_changed",
            }:
                code = "experience_preparation_unavailable"
            result = {"status": ("rejected" if code in (
                "persona_unavailable", "source_unavailable", "context_changed") else "unavailable"),
                "reason_code": code}
            log_skip(code)
        except Exception:
            result = {"status": "unavailable", "reason_code": "experience_preparation_unavailable"}
            log_skip("experience_preparation_unavailable")
        # 触发时间：页面用它显示「什么时候点的」，而不是让管理员自己猜。
        result.setdefault("attempted_at", self.store.clock())
        result.setdefault("day", day)
        # 尚未到点、已经有内容、睡醒后的正常跳过，不覆盖最新实际任务结果。
        if result.get("reason_code") not in {
            "diary_not_due", "daily_content_preserved", "experience_exists",
            "experience_attempt_limit", "dream_success_limit", "generation_in_progress",
            "dream_requires_live_rem", "generation_disabled", "duplicate_job",
        }:
            await self.store.record_auto_experience_status(context, kind, result)
        attempts = getattr(self, "_experience_attempts", None)
        if attempts is None:
            attempts = self._experience_attempts = {}
        key = (context.account_key, kind)
        attempts.pop(key, None)
        attempts[key] = (dict(result), service)
        while len(attempts) > 512:
            attempts.pop(next(iter(attempts)))
        return result

    def experience_status(self, context, kind: str) -> dict:
        """有界、仅元数据；queued 不代表已生成，读取时合并最终任务状态。"""
        attempt = getattr(self, "_experience_attempts", {}).get((context.account_key, kind))
        if attempt is None:
            return {"status": "unavailable", "reason_code": "experience_not_attempted"}
        result, service = attempt
        if result.get("job_id") and service is not None and (
            result["status"] == "queued" or result.get("reason_code") == "duplicate_job"
        ):
            return {**result, **service.outcome(result["job_id"])}
        return dict(result)

    async def maybe_dream_wake(self, context):
        """Explicit owner consent; no synthetic QQ route, private body or model send."""
        if (not self.config.dream_owner_notify or not self.config.dream_owner_qq
                or not self._sleep_allowed()
                or context.scene_kind != SceneKind.PRIVATE or context.platform.lower() != "qq"
                or context.account_id != self.config.dream_owner_qq):
            return
        for candidate in await self.store.dream_wake_candidates(context, self.store.clock()):
            profile = candidate["profile"]
            if profile.get("night_event") not in ("anger", "fear") or profile.get("nap"):
                continue
            source = Context.from_dict(candidate["source"])
            if profile.get("recipient") != self.config.dream_owner_qq:
                continue
            # One intent per persona/night/recipient, even if two dreams occur.
            key = stable_key("dream-wake", context.instance_id, context.persona_id,
                             profile.get("cycle_id") or profile.get("sleep_started_at"),
                             context.account_key)
            generation, revision = await self.store.get_generation(context), self.revision
            async def authorized(target, gen, rev):
                now = self.store.clock()
                if (self.closed or not self.config.enabled or not self.config.dream_owner_notify
                        or not self._sleep_allowed()
                        or self.revision != rev or self.effective_mode(target) != "active"
                        or target.account_id != self.config.dream_owner_qq
                        or target.scope_key in self.config.muted_scopes.split()
                        or not await self.validate_context(target, gen)
                        or not await self.validate_context(source, candidate["generation"])
                        or await self.store.get_generation(source) != candidate["generation"]
                        or not profile.get("wake_at") or not now < profile["wake_at"]):
                    return False
                owner = self.store.state_owner(source)
                # A saved dream belongs to the state mode/generation at creation.
                if profile.get("state_owner") != (to_dict(owner) if owner else None):
                    return False
                loaded = await self.store.load_experience(candidate["id"])
                if not loaded or loaded[0].dream_profile != profile:
                    return False
                current = await self.night_snapshot(source)
                return bool(current and current.wake_at == profile["wake_at"] and (
                    current.cycle_id == profile.get("cycle_id") if profile.get("cycle_id") else
                    current.sleep_started_at == profile.get("sleep_started_at")))
            async def submitted(target, intent, text):
                if not await authorized(target, generation, revision):
                    return False
                if self._night_v2():
                    def transform(state, runtime, now, attempt):
                        state, changes = self._advance_life(state, now, runtime)
                        state = replace(state, display_state=SleepState.GROGGY, phase=NightPhase.DROWSY,
                            wake_session="dream:" + intent, wake_replies_used=0,
                            wake_reply_limit=max(1, self.config.wake_reply_limit),
                            first_reply_submitted_at=now, wake_window_deadline=now + 300,
                            reason_codes=("dream_wake",))
                        state, charge = submit_life_reply(state, now=now, policy=life_policy(self.config),
                                                          allow_sleep=self.config.allow_sleep)
                        return state, (*changes, *charge), {"allowed": True, "reason_code": "dream_wake"}
                    result = await self.store.night_operation(target, transform,
                        operation="dream_wake", expected_generation=generation)
                    if result.get("allowed") is not True:
                        return False
                # Submission is a real host attempt, never a fabricated receipt.
                event = Event(intent, "livingemotion.host", "bot_reply_submitted", target,
                    ActorRole.BOT, self.store.clock(), intent, actor_id=target.bot_id, body=text)
                result = await self.api.ingest_event(event)
                return result.get("status") in ("accepted", "duplicate")
            text = ("刚刚被一个难过又吓人的梦惊醒了……你醒着的话，可以陪我说两句吗？"
                    if profile["night_event"] == "fear" else
                    "刚才梦里被气醒了，心里还有点不平。你醒着的话，我想和你说说。")
            await self.behavior.execute_control(context, intent_id=key, purpose="dream_wake",
                generate=lambda: self._ready_text(text), authorize=authorized, on_submit=submitted,
                generation=generation, revision=revision)
            return

    async def queue_diary_candidates(self, contexts, day):
        """按人格聚合当天所有私聊/群聊；写入 context 优先私聊。

        预筛只读本地库，不创建模型服务；完整授权仍由生成入口逐条复核。
        不再“找到第一个有素材的会话就返回”，否则一篇日记只能写一个场景。
        """
        zone = ZoneInfo(self.config.timezone or "Asia/Shanghai")
        target = datetime.fromisoformat(day).date()
        start = datetime.combine(target, time.min, zone).timestamp()
        end = datetime.combine(target + timedelta(days=1), time.min, zone).timestamp()
        candidates = [
            context for context in contexts
            if context.scene_kind != SceneKind.PUBLIC_COMMENT
        ]
        # A revoked registration must not enter the multi-scope material set:
        # the final guard would reject the whole day after the model call.
        valid = []
        for context in candidates:
            stored = await self.store.registered_context(context)
            if (
                stored is None
                or (
                    stored.identity_revision == context.identity_revision
                    and stored.persona_revision == context.persona_revision
                )
                or (
                    getattr(self, "bridge", None) is not None
                    and await self.bridge.current(context) is not None
                )
            ):
                valid.append(context)
        candidates = valid
        if not candidates:
            return {"status": "skipped", "reason_code": "no_qualified_material"}
        material_contexts = []
        for context in reversed(candidates):
            materials = await ExperienceService.local_materials_for(
                self.store, context, now=self.store.clock())
            if any(start <= item.evidence.occurred_at < end for item in materials):
                material_contexts.append(context)
        # A private archive should not be glued to whichever group spoke last.
        # Prefer scopes with a live source so a revoked registration cannot
        # swallow the whole day's diary before another scope is tried.
        live_material = []
        bridge = getattr(self, "bridge", None)
        for context in material_contexts:
            try:
                if bridge is not None and await bridge.current(context) is not None:
                    live_material.append(context)
            except Exception:
                continue
        writable = live_material or material_contexts
        private = [
            context for context in writable
            if context.scene_kind == SceneKind.PRIVATE
        ]
        ordered = list(dict.fromkeys(
            [*private, *material_contexts, *reversed(candidates)]
        ))
        fallback = {
            "no_qualified_material", "context_changed", "source_unavailable",
            "observe_only", "generation_disabled",
        }
        result = {"status": "skipped", "reason_code": "no_qualified_material"}
        for write_context in ordered:
            result = await self.queue_experience(
                write_context, "diary", day=day, contexts=tuple(candidates))
            if result.get("reason_code") not in fallback:
                return result
        return result

    async def tick(self):
        if self.closed or not self.config.enabled:
            return
        from .feeling import maybe_feeling
        await maybe_feeling(self)
        now = self.store.clock()
        proactive_scopes = set()
        proactive_contexts = {c.scope_key: c for c in self._contexts.values()}
        experience_contexts = {}
        for source in self._contexts.values():
            if source.scene_kind != SceneKind.PUBLIC_COMMENT:
                experience_contexts.setdefault(source.persona_id, []).append(source)
        for context in tuple(self._contexts.values()):
            if context.scene_kind == SceneKind.PUBLIC_COMMENT:
                continue
            closing = getattr(self, "maybe_close_conversation", None)
            if closing is not None and self.effective_mode(context) == "active":
                await closing(context)
            night = await self.advance_scope(context)
            # 画像整理与睡眠无关：到点就在后台跑一次，不阻塞主调度循环。
            # 消息进归档后一直攒着，这里只负责"定期把攒的东西读一遍"。
            try:
                enabled = getattr(self.config, "profile_autofill_enabled", True)
                due = await self._profile_due(context) if enabled else False
                if enabled and due and len(self._actions) < self.config.queue_size:
                    task = asyncio.create_task(self.maybe_refresh_profile(context))
                    self._actions.add(task)
                    task.add_done_callback(self._actions.discard)
            except Exception as exc:
                logger.warning("[LE-profile] tick 判断失败 exc=%s", type(exc).__name__)
            if night is not None and night.phase == NightPhase.WAKING:
                # 自然醒且这一夜确有未读时才主动爬楼，不等群里有人说话。
                try:
                    await self._wake_catchup_if_unread(context, night)
                except Exception:
                    pass
            if (self.effective_mode(context) == "active"
                    and await self.validate_context(context)):
                await self.maybe_dream_wake(context)
            # 每人格只调度一次；日记按日期回退会话，梦境仍使用最近会话的睡眠状态。
            candidates = experience_contexts[context.persona_id]
            write_here = context == candidates[-1]
            if self.config.diary_enabled and write_here:
                # 每次调度至多补昨天一篇，独立日期去重，不覆盖现有手动内容。
                if self.config.diary_backfill_yesterday:
                    yesterday = (datetime.fromtimestamp(now, ZoneInfo(
                        self.config.timezone or "Asia/Shanghai")).date() - timedelta(days=1)).isoformat()
                    await self.queue_diary_candidates(candidates, yesterday)
                today = datetime.fromtimestamp(now, ZoneInfo(
                    self.config.timezone or "Asia/Shanghai")).date().isoformat()
                await self.queue_diary_candidates(candidates, today)
            if self.config.dream_enabled and write_here:
                await self.queue_experience(context, "dream", night=night)
            if (self.effective_mode(context) != "active"
                    or not await self.validate_context(context)):
                continue
            if self.config.autonomy_enabled and len(self._actions) < self.config.queue_size:
                if (context.scope_key not in proactive_scopes
                        and context == proactive_contexts[context.scope_key]):
                    proactive_scopes.add(context.scope_key)
                    await self.maybe_proact(context)
        if now - self._last_cleanup >= 3600:
            await self.store.cleanup()
            self._last_cleanup = now

    async def mark_request_read(self, event):
        if self._night_v2():
            return
        raw = event.get_extra("livingemotion:context")
        source_id = str(getattr(event.message_obj, "message_id", "") or "")
        if not raw or not self.config.enabled:
            return
        from ..contracts import Context
        context = Context.from_dict(raw)
        if not await self.validate_context(context):
            return
        generation = await self.store.get_generation(context)
        for _ in range(3):
            record = await self.store.get_state(context, "night")
            if record is None:
                return
            night = snapshot(record, NightState)
            if night.policy_version == 2:
                return
            rows = await self.store.read_window(context, after_seq=night.unread_watermark, limit=1)
            # Confirm only the contiguous message actually consumed by this request.
            if not rows or rows[0]["metadata_json"]["source_id"] != source_id:
                return
            updated = replace(night, unread_watermark=rows[0]["seq"])
            result = await self.store.write_states(context, generation, (
                StateWrite("night", {**record.value, **to_dict(updated)}, record.version,
                           owner=record.owner),
            ))
            if result.reason_code != "version_conflict":
                return
