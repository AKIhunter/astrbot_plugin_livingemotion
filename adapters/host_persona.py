"""宿主人格选择接口的兼容层。

AstrBot 4.30 起 ``resolve_selected_persona`` 只收 umo/platform_name 并返回三项；
4.29 收四参、返回四项。这里按宿主实际签名传参，再按返回长度统一成三项。
"""

from __future__ import annotations

import inspect


def _accepts_conversation_persona(resolver) -> bool:
    """宿主是否还能收 conversation_persona_id（含 **kwargs 形式的兼容实现）。"""
    try:
        params = inspect.signature(resolver).parameters
    except (TypeError, ValueError):
        return True
    if "conversation_persona_id" in params:
        return True
    return any(p.kind is inspect.Parameter.VAR_KEYWORD for p in params.values())


async def resolve_selected(manager, *, umo, conversation_persona_id, platform_name):
    """按宿主签名解析当前会话人格，返回 ``(persona_id, persona, special)``。"""
    resolver = manager.resolve_selected_persona
    if _accepts_conversation_persona(resolver):
        result = await resolver(
            umo=umo,
            conversation_persona_id=conversation_persona_id,
            platform_name=platform_name,
        )
    else:
        result = await resolver(umo=umo, platform_name=platform_name)
    if len(result) == 4:
        persona_id, persona, _ignored, special = result
        return persona_id, persona, special
    return result[0], result[1], result[2]
