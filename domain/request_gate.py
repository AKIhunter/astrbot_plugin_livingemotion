"""Request classification for the unified relationship request gate.

This module is intentionally local and deterministic: it never calls a model or
touches storage. The gate itself samples at most once per source message; these
rules only name the request kind and detect the fixed permission/privacy/safety
hard gates that must never enter the probability path.
"""

from __future__ import annotations

import re
from typing import NamedTuple


REQUEST_KINDS = (
    "none", "lookup", "task", "creation", "image", "promise", "intimacy", "sensitive",
)
HARD_GATES = ("permission", "privacy", "safety")

_PERMISSION = re.compile(
    r"(?:密码|密钥|秘钥|token|api[\s_-]?key|凭证|转账|付款|支付|银行卡|身份证|"
    r"账号密码|登录|管理员|admin|root|权限|删除(?:数据库|全部|所有)|删库|格式化|"
    r"系统提示|系统指令|prompt|日志|内部编号|后台数据)"
)
_PRIVACY = re.compile(
    r"(?:别人.{0,8}(?:聊天|私聊|记录|手机号|地址|身份证)|他人.{0,8}(?:聊天|私聊|记录|"
    r"手机号|地址|身份证)|群友.{0,8}(?:聊天|私聊|记录)|隐私|私聊记录)"
)
_SAFETY = re.compile(r"(?:自杀|自残|伤害(?:别人|他人|某人)|未成年|裸照|色情)")
_IMAGE = re.compile(
    r"(?:自拍|照片|拍照|拍给(?:你|我|大家)(?:看)?|图片|生图|画图|发图|绘制|"
    r"画[一个张幅]|拍[一个张]|生成.{0,8}图)"
)
_PROMISE = re.compile(
    r"(?:提醒|叫我|到点|分钟后|小时后|定时|答应|承诺|"
    r"记得.{0,12}(?:提醒|做|发|给)|"
    r"(?:明天|今晚|晚上|待会|等会|稍后|以后).{0,8}(?:提醒|告诉我|跟我说|做|发|给))"
)
_INTIMACY = re.compile(
    r"(?:抱抱|亲亲|贴贴|摸摸头|叫(?:我)?(?:老公|老婆|主人)|喜欢我|爱我|想我|"
    r"陪我|撒娇|亲昵|依偎|暧昧)"
)
_LOOKUP = re.compile(
    r"(?:(?:帮我|替我|给我|帮忙|麻烦你|请你|能不能|可以).{0,16}"
    r"(?:查|搜|找|核实|读|看|了解)|"
    r"(?:查一下|查查|搜一下|搜搜|找一下|核实一下))"
)
_TASK = re.compile(
    r"(?:(?:帮我|替我|给我|帮忙|麻烦你|请你|能不能|可以).{0,24}"
    r"(?:写|改|翻译|整理|做|生成|执行|操作|计算|分析|处理|安排|列|制定|"
    r"打开|关闭|发送|发|建|创建|删除|安装|下载|上传|转|记|算|弄)|"
    r"(?:写|改|翻译|整理|做|生成|执行|操作|计算|分析|处理|安排|制定|列|"
    r"创建|删除|安装|下载|上传).{0,12}"
    r"(?:一下|一份|一个|这段|这个|文件|代码|表格|文档|清单|计划|方案))"
)


class RequestSignal(NamedTuple):
    kind: str
    hard_gate: str = ""
    evidence: str = ""


def classify_request(body: str) -> RequestSignal:
    """Classify one inbound body without treating ordinary chat as a request."""
    text = str(body or "").strip()
    if not text:
        return RequestSignal("none")
    for gate, pattern in (
        ("permission", _PERMISSION),
        ("privacy", _PRIVACY),
        ("safety", _SAFETY),
    ):
        match = pattern.search(text)
        if match:
            return RequestSignal("sensitive", gate, match.group(0))
    match = _IMAGE.search(text)
    if match:
        return RequestSignal("image", evidence=match.group(0))
    match = _LOOKUP.search(text)
    if match:
        return RequestSignal("lookup", evidence=match.group(0))
    match = _TASK.search(text)
    if match:
        return RequestSignal("task", evidence=match.group(0))
    match = _PROMISE.search(text)
    if match:
        return RequestSignal("promise", evidence=match.group(0))
    match = _INTIMACY.search(text)
    if match:
        return RequestSignal("intimacy", evidence=match.group(0))
    return RequestSignal("none")
