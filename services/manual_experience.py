"""A bounded on-demand private generator, independent of automatic eligibility."""
import asyncio
from dataclasses import dataclass
from datetime import datetime
from zoneinfo import ZoneInfo

from astrbot.api import logger

from ..adapters.weather import WeatherReport
from ..contracts import ContentKind, Experience
from ..prompt_precision import prompt_mood
from ..runtime.background import ModelResultUnknown
from .experience import (
    parse_entry,
    system_prompt_for,
    _plain,
    emotion_snapshot,
)
from .experience_input import (
    DIARY_MATERIAL_CHARS,
    payload_for_experience,
    payload_json,
)
from ..storage.experiences import owner_key
from ..domain.dreaming import DEFAULT_THEMES, dream_profile


@dataclass(frozen=True)
class ManualSnapshot:
    request_id: str
    context: object
    kind: str
    day: str
    timezone: str
    accepted_at: float
    persona: str
    fingerprint: str
    binding: object
    generations: tuple
    materials: tuple
    body_chars: int
    home_city: str
    retention_days: int = 30
    mood: object = None
    themes: tuple = DEFAULT_THEMES
    current_emotions: object = None
    relationships: tuple = ()
    source_summary: dict | None = None
    input_tokens: int = 200000


class ManualExperienceService:
    def __init__(self, store, *, capture, current, commit, weather):
        self.store = store
        self.capture, self.current, self.commit, self.weather = capture, current, commit, weather
        self.queue = asyncio.Queue(maxsize=16)
        self.worker = None
        self.closed = False
        self.lock = asyncio.Lock()
        # 队列里 + 正在跑的按类型计数：保存模型配置前用它判断会不会打断生成。
        self._pending: dict[str, int] = {}

    def active(self, kind: str) -> bool:
        return self._pending.get(kind, 0) > 0

    def _count(self, kind: str, delta: int) -> None:
        value = self._pending.get(kind, 0) + delta
        if value > 0:
            self._pending[kind] = value
        else:
            self._pending.pop(kind, None)

    async def submit(self, request_id, persona_id, kind, day=""):
        async with self.lock:
            if self.closed:
                raise ValueError("executor_stopped")
            snapshot = await self.capture(request_id, persona_id, kind, day)
            result, created = await self.store.accept_experience_job(
                request_id, snapshot.context, kind, snapshot.day, snapshot.timezone,
                snapshot.generations, snapshot.fingerprint)
            if created:
                try:
                    self.queue.put_nowait(snapshot)
                except asyncio.QueueFull:
                    await self.store.mark_experience_job(request_id, "cancelled", "queue_full")
                    return await self.store.experience_job(request_id, owner_key(
                        snapshot.context.instance_id, persona_id))
                self._count(kind, 1)
                if self.worker is None or self.worker.done():
                    self.worker = asyncio.create_task(self._work(), name="livingemotion-manual-experience")
            return result

    async def _work(self):
        while not self.closed and not self.queue.empty():
            snapshot = self.queue.get_nowait()
            dispatched = False
            try:
                if not await self.current(snapshot):
                    raise ValueError("persona_or_model_changed")
                # 手动与自动共用实际上游检查；离线替身显式提供该契约。
                await snapshot.binding.preflight()
                weather = WeatherReport(snapshot.home_city, snapshot.day, snapshot.timezone)
                if snapshot.home_city:
                    try:
                        candidate = await asyncio.wait_for(self.weather.get(
                            snapshot.home_city, snapshot.day, snapshot.timezone), 5)
                        if (isinstance(candidate, WeatherReport) and candidate.day == snapshot.day
                                and candidate.city == snapshot.home_city and candidate.timezone == snapshot.timezone
                                and candidate.status == "ok" and isinstance(candidate.summary, str)
                                and 0 < len(candidate.summary) <= 128 and _plain(candidate.summary)
                                and not any(ord(c) < 32 for c in candidate.summary)):
                            weather = candidate
                    except Exception:
                        pass
                # 手动与自动共用同一套 payload：场景标签、关系、记忆、情绪弧线
                # 都来自共享 builder，避免两套逻辑漂移。
                mood = dict(snapshot.mood or {})
                if "emotions" not in mood:
                    # Older callers/tests supplied the six-axis map directly.
                    mood = {"emotions": dict(mood), "basis": "daily_recorded_mean"}
                emotions = dict(mood.get("emotions") or {})
                dream = (prompt_mood(dream_profile(emotions, snapshot.themes))
                         if snapshot.kind == "dream" else None)
                system = system_prompt_for(snapshot.kind)
                hard_limit = min(int(snapshot.input_tokens), 200000)

                def attempt(selected, chars):
                    payload = payload_for_experience(
                        snapshot.kind,
                        context=snapshot.context,
                        persona_text=snapshot.persona,
                        mood=prompt_mood(mood) if mood else None,
                        dream=dream,
                        materials=tuple(selected),
                        relationships=snapshot.relationships,
                        diary_day=snapshot.day,
                        home_city=snapshot.home_city,
                        timezone=snapshot.timezone,
                        body_chars=snapshot.body_chars,
                        material_chars=chars,
                    )
                    text = payload_json(payload)
                    tokens = snapshot.binding.count(system, text)
                    return text, tokens

                if snapshot.kind == "diary":
                    # Same rule as automatic diary: try all material first,
                    # then drop whole windows only when the actual token count
                    # exceeds the safety cap.
                    try:
                        data, tokens = attempt(
                            snapshot.materials, DIARY_MATERIAL_CHARS)
                        if not 0 < tokens <= hard_limit:
                            raise ValueError("input_token_limit")
                        selected = tuple(snapshot.materials)
                    except ValueError:
                        selected = ()
                        data = ""
                        window_end = len(snapshot.materials)
                        while (
                            window_end > 0
                            and not snapshot.materials[window_end - 1].window
                        ):
                            window_end -= 1
                        for count in range(
                            len(snapshot.materials) - 1, window_end - 1, -1
                        ):
                            try:
                                data, tokens = attempt(
                                    snapshot.materials[:count], DIARY_MATERIAL_CHARS)
                            except ValueError:
                                continue
                            if 0 < tokens <= hard_limit:
                                selected = tuple(snapshot.materials[:count])
                                break
                        window_only = tuple(
                            item for item in snapshot.materials if item.window)
                        human_only = tuple(
                            item for item in window_only
                            if item.evidence.kind == ContentKind.INTERACTION)
                        if not selected:
                            for candidate in (window_only, human_only):
                                try:
                                    data, tokens = attempt(
                                        candidate, DIARY_MATERIAL_CHARS)
                                except ValueError:
                                    continue
                                if 0 < tokens <= hard_limit:
                                    selected = candidate
                                    break
                        if not selected:
                            starts = []
                            last_window = None
                            for index, item in enumerate(human_only):
                                key = item.window or f"single:{item.evidence.source_id}:{index}"
                                if key != last_window:
                                    starts.append(index)
                                    last_window = key
                            for keep in range(len(starts) - 1, 0, -1):
                                count = starts[keep]
                                try:
                                    data, tokens = attempt(
                                        human_only[:count], DIARY_MATERIAL_CHARS)
                                except ValueError:
                                    continue
                                if 0 < tokens <= hard_limit:
                                    selected = tuple(human_only[:count])
                                    break
                        if not selected:
                            first_count = starts[1] if len(starts) > 1 else len(human_only)
                            for chars in (800, 600, 400, 300, 200, 120):
                                try:
                                    data, tokens = attempt(
                                        human_only[:first_count], chars)
                                except ValueError:
                                    continue
                                if 0 < tokens <= hard_limit:
                                    selected = tuple(human_only[:first_count])
                                    break
                        if not selected:
                            data, tokens = attempt((), 0)
                            if not 0 < tokens <= hard_limit:
                                raise ValueError("input_token_limit")
                            selected = ()
                else:
                    plans = [
                        (len(snapshot.materials), 1200),
                        (len(snapshot.materials), 600), (6, 600),
                        (3, 400), (1, 300), (0, 0),
                    ]
                    selected = ()
                    data = ""
                    for count, chars in plans:
                        count = min(count, len(snapshot.materials))
                        data, tokens = attempt(
                            snapshot.materials[:count], chars)
                        if 0 < tokens <= hard_limit:
                            selected = tuple(snapshot.materials[:count])
                            break
                    else:
                        raise ValueError("input_token_limit")
                if not await self.current(snapshot):
                    raise ValueError("persona_or_model_changed")
                if not await self.store.mark_experience_job(snapshot.request_id, "running", "generating"):
                    continue
                await self.store.record_manual_dispatch(
                    snapshot.request_id, snapshot.context, snapshot.day, snapshot.kind)
                dispatched = True
                raw = await asyncio.wait_for(
                    snapshot.binding.generate(system, data, 8192, 90), 90)
                parsed = parse_entry(raw, allowed_sources={m.evidence.source_id for m in selected},
                                     max_chars=min(2000, snapshot.body_chars))
                if not await self.current(snapshot):
                    raise ValueError("persona_or_model_changed")
                header = (f"日期：{snapshot.day}\n住所：{snapshot.home_city or '未配置'}\n"
                          f"天气：{weather.summary if weather.status == 'ok' else '未获取'}\n\n"
                          if snapshot.kind == "diary" else f"日期：{snapshot.day} · 想象\n\n")
                if snapshot.kind == "diary":
                    emotional = emotion_snapshot(
                        dict(mood.get("emotions") or {}), at=snapshot.accepted_at)
                    emotional["peak"] = mood.get("peak")
                    emotional["timeline"] = mood.get("timeline")
                else:
                    emotional = emotion_snapshot(
                        dict(snapshot.current_emotions or {}), at=snapshot.accepted_at)
                entry = Experience(
                    "", snapshot.context, ContentKind(snapshot.kind), snapshot.day,
                    snapshot.accepted_at, header + parsed.body,
                    evidence=tuple(m.evidence for m in selected
                                   if m.evidence.source_id in parsed.source_ids),
                    expires_at=snapshot.accepted_at + snapshot.retention_days * 86400, clarity=1.0,
                    title=parsed.title if snapshot.kind == "diary" else "",
                    emotion_snapshot=emotional)
                await self.commit(snapshot, entry)
                await self.store.finish_quota("manual:" + snapshot.request_id,
                                             status="succeeded", reason_code="private_archive_updated")
            except asyncio.CancelledError:
                await self.store.mark_experience_job(
                    snapshot.request_id, "unknown" if dispatched else "cancelled",
                    "reload_after_dispatch" if dispatched else "reload_before_dispatch")
                if dispatched:
                    await self.store.finish_quota("manual:" + snapshot.request_id,
                                                 status="unknown", reason_code="reload_after_dispatch")
                raise
            except Exception as exc:
                unknown = isinstance(exc, (TimeoutError, ModelResultUnknown))
                status = "unknown" if unknown else "failed"
                known = {"input_token_limit", "persona_or_model_changed", "entry_changed",
                         "job_changed", "model_body_invalid", "model_sources_invalid",
                         "model_body_unsafe", "model_error_envelope", "stale_generation",
                         "model_preflight_http_error", "model_preflight_timeout",
                         "model_preflight_unavailable", "model_output_invalid", "model_response_invalid",
                         "provider_result_unknown"}
                reason = (str(exc) if str(exc) in known else
                          "model_timeout" if isinstance(exc, TimeoutError) and not isinstance(
                              exc, ModelResultUnknown) else
                          "model_result_unknown" if unknown else "generation_failed")
                http_status = getattr(exc, "http_status", None)
                if type(http_status) is int:
                    reason = f"{reason}:{http_status}"
                logger.info(
                    "%s completed: day=%s status=%s reason=%s", snapshot.kind, snapshot.day, status, reason)
                await self.store.mark_experience_job(snapshot.request_id, status, reason)
                if dispatched:
                    await self.store.finish_quota("manual:" + snapshot.request_id,
                                                 status=status, reason_code=reason)
            finally:
                self._count(snapshot.kind, -1)
                self.queue.task_done()

    async def close(self):
        self.closed = True
        if self.worker is not None:
            self.worker.cancel()
            await asyncio.gather(self.worker, return_exceptions=True)
        while not self.queue.empty():
            snapshot = self.queue.get_nowait()
            await self.store.mark_experience_job(snapshot.request_id, "cancelled", "reload_before_dispatch")
            self._count(snapshot.kind, -1)
            self.queue.task_done()


def accepted_day(now, timezone):
    timezone = timezone or "Asia/Shanghai"
    return datetime.fromtimestamp(now, ZoneInfo(timezone)).date().isoformat(), timezone
