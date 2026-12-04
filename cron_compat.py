"""AstrBot cron wakeup compatibility for 4.29 extras and 4.30 AgentWakeupEvent."""

from __future__ import annotations


def is_cron_wakeup(event) -> bool:
    """Return True when the host routed a scheduled task through this event.

    AstrBot 4.29 CronMessageEvent carries ``cron_job`` in its extras. AstrBot
    4.30 AgentWakeupEvent keeps the target platform identity and exposes the
    trigger only through ``source="cron"``. Do not match the platform name:
    LivingEmotion also builds its own ``cron``-platform promise events, which
    must keep flowing through the image paths.
    """
    getter = getattr(event, "get_extra", None)
    if callable(getter):
        try:
            if getter("cron_job"):
                return True
        except Exception:
            pass
    if getattr(event, "source", None) != "cron":
        return False
    try:
        from astrbot.core.platform.agent_wakeup_event import AgentWakeupEvent
    except ImportError:
        AgentWakeupEvent = None
    if AgentWakeupEvent is not None and isinstance(event, AgentWakeupEvent):
        return True
    # Offline tests and host doubles do not import the 4.30 class.
    return type(event).__name__ == "AgentWakeupEvent"
