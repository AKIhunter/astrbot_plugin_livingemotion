"""Read actual OneBot private sends after a locally verified human turn."""

import asyncio

from astrbot.api import logger

from ..contracts import SceneKind, rebuild_route, stable_key


def _content(parts):
    if not isinstance(parts, list):
        return ""
    out = []
    for part in parts:
        if not isinstance(part, dict):
            continue
        kind, data = part.get("type"), part.get("data")
        if kind == "text" and isinstance(data, dict) and isinstance(data.get("text"), str):
            out.append(data["text"])
        elif kind in ("image", "face", "record", "video", "file", "forward", "json"):
            out.append({"image": "[图片]", "face": "[表情]", "record": "[语音]",
                        "video": "[视频]", "file": "[文件]", "forward": "[转发]",
                        "json": "[分享]"}[kind])
    return "".join(out).strip()


class HistoryNotCurrent(Exception):
    """A verified QQ history exists but cannot safely be joined to this turn."""


def has_extra_sends(submitted, sent):
    """Host replies can be split into several QQ bubbles. Compare the full text
    in order, disregarding spacing; any extra send means a follow-up is pending.
    Do not guess intent from keywords, punctuation or a time interval.
    """
    compact = lambda rows: "".join("".join(r["text"].split()) for r in rows)
    return bool(sent) and compact(sent) != compact(submitted)


async def private_sends(host, context, recent):
    """None: different/unsupported platform; list: actual sends since the anchor.

    Never import a different human turn/persona from platform history. Match the
    latest local human by message ID and time, then accept only bot -> exact peer.
    """
    if (context.platform != "qq" or context.scene_kind != SceneKind.PRIVATE
            or context.scene_id != context.account_id
            or context.route != rebuild_route(context)):
        return None
    peer = context.account_id
    ids = [s[3:] for s in context.audience if s.startswith("qq:") and s[3:].isascii()
           and s[3:].isdigit() and s[3:] != peer]
    if len(ids) != 1 or not peer.isascii() or not peer.isdigit():
        return None
    bot = ids[0]
    if context.bot_id != stable_key(context.instance_id, context.adapter_id, "aiocqhttp", "qq", bot):
        return None
    platform = getattr(host, "get_platform_inst", lambda _: None)(context.adapter_id)
    if platform is None or platform.meta().name != "aiocqhttp" or platform.meta().id != context.adapter_id:
        return None
    anchor = next((r for r in reversed(recent) if r["role"] == "human"), None)
    if not anchor:
        raise HistoryNotCurrent
    try:
        result = await asyncio.wait_for(platform.get_client().call_action(
            "get_friend_msg_history", self_id=int(bot), user_id=int(peer), count=64), 4)
    except Exception as exc:
        logger.debug("[LE-behavior] QQ 私聊历史不可用: %s", type(exc).__name__)
        # Do not guess which messages got through during a timeout. Platforms
        # which explicitly do not implement the optional action retain local context.
        if getattr(exc, "retcode", None) in (1404, 1405):
            return None
        raise HistoryNotCurrent from exc
    messages = result.get("messages") if isinstance(result, dict) else None
    if not isinstance(messages, list):
        raise HistoryNotCurrent
    ordered = []
    for msg in messages:
        if not isinstance(msg, dict) or msg.get("message_type") != "private":
            continue
        sender = msg.get("sender")
        who = str(sender.get("user_id")) if isinstance(sender, dict) else ""
        target, at = str(msg.get("target_id")), msg.get("time")
        # SnowLuma omits target_id for incoming messages. Incoming rows are
        # anchors only: check the exact local message ID, never import their text.
        if (who != str(msg.get("user_id"))
                or not ((who == bot and target == peer) or (who == peer and target in ("None", bot)))
                or type(at) not in (int, float) or not at >= int(anchor["at"])):
            continue
        ordered.append((at, who, _content(msg.get("message")), str(msg.get("message_id", ""))))
    ordered.sort(key=lambda row: row[0])  # stable: preserve platform order within a second
    humans = [(i, at, mid) for i, (at, who, _, mid) in enumerate(ordered) if who == peer]
    if not humans:
        raise HistoryNotCurrent
    i, at, mid = humans[-1]
    if int(at) != int(anchor["at"]) or not mid or mid != anchor.get("event_id"):
        raise HistoryNotCurrent
    return [{"at": at, "role": "bot", "text": txt or "[非文本消息]"}
            for at, who, txt, _ in ordered[i + 1:] if who == bot]
