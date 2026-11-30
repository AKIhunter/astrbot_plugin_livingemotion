"""对象情绪维度切换时的历史数据迁移。

会话维度：对象情绪嵌在 ``states``（kind='relationship'）的
``_account_affect.context_emotions`` 里，每个会话一份。
用户维度：对象情绪存在 ``owner_states``（kind='context_emotion'），
键为实例+人格+平台+账号，一人一份。

本模块只读写上述两类已有记录，不建表、不改 schema；因此既能在插件内
调用，也能作为单文件脚本直接对 SQLite 库执行。所有合并/拆分都在一个
``BEGIN IMMEDIATE`` 事务内完成，失败整体回滚。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import sqlite3
import sys
import time
from dataclasses import dataclass

PERSON_KIND = "context_emotion"
ACTIVE_SCENES = frozenset(("private", "group"))
CONTEXT_KEYS = ("context_emotions", "context_emotions_persona", "context_emotions_epoch")
MAX_STATE_CHARS = 4096
MAX_ROW_CHARS = 65536


def _dump(value) -> str:
    return json.dumps(value, ensure_ascii=True, sort_keys=True,
                      separators=(",", ":"), allow_nan=False)


def account_person_key(instance_id: str, persona_id: str, platform: str,
                       account_id: str) -> str:
    """与 contracts.account_person_key 同值；本模块保持零依赖。"""
    raw = _dump([instance_id, persona_id, platform, account_id])
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _finite(value, minimum=0.0) -> bool:
    return (type(value) in (int, float) and math.isfinite(value) and value >= minimum)


def _valid_state(state) -> bool:
    if not isinstance(state, dict) or state.get("version") != 1:
        return False
    if any(not isinstance(state.get(key), list) for key in ("items", "support", "seen")):
        return False
    if not _finite(state.get("updated_at", 0)):
        return False
    try:
        return len(_dump(state)) <= MAX_STATE_CHARS
    except (TypeError, ValueError, OverflowError):
        return False


@dataclass(frozen=True)
class ConversationRecord:
    scope_key: str
    generation: int
    version: int
    updated_at: float
    account_id: str
    scene_kind: str
    scene_id: str
    person_key: str
    state: dict
    persona: str
    epoch: str
    scope: dict

    @property
    def items(self) -> int:
        return len(self.state.get("items") or ())

    def detail(self) -> dict:
        return {"account_id": self.account_id, "scene_kind": self.scene_kind,
                "scene_id": self.scene_id, "updated_at": self.updated_at,
                "items": self.items, "scope_key": self.scope_key[:12]}


@dataclass(frozen=True)
class PersonRecord:
    owner_key: str
    version: int
    updated_at: float
    value: dict
    state: dict
    persona: str
    epoch: str


def _parse_scope(raw):
    try:
        scope = json.loads(raw) if raw else None
    except (TypeError, ValueError):
        return None
    if not isinstance(scope, dict):
        return None
    for key in ("instance_id", "persona_id", "platform", "scene_kind", "scene_id"):
        if not isinstance(scope.get(key), str) or not scope[key]:
            return None
    return scope


def _scan(conn):
    """返回 (有效会话记录, 统计)。只读取当前 generation 的关系状态。"""
    rows = conn.execute(
        """SELECT s.scope_key, s.generation, s.version, s.updated_at, s.record_key,
                  s.value_json, g.context_json, g.generation
           FROM states s LEFT JOIN scopes g ON g.scope_key=s.scope_key
           WHERE s.kind='relationship' AND s.record_key<>''""").fetchall()
    records, stats = [], {"scanned": 0, "without_emotions": 0, "stale": 0,
                          "invalid_scope": 0, "invalid_value": 0, "invalid_state": 0,
                          "audit_only": 0}
    for row in rows:
        stats["scanned"] += 1
        (scope_key, generation, version, updated_at, account_id, value_json,
         scope_json, scope_generation) = row
        if scope_json is None or scope_generation != generation:
            stats["stale"] += 1
            continue
        scope = _parse_scope(scope_json)
        if scope is None:
            stats["invalid_scope"] += 1
            continue
        try:
            value = json.loads(value_json)
        except (TypeError, ValueError):
            stats["invalid_value"] += 1
            continue
        affect = value.get("_account_affect") if isinstance(value, dict) else None
        state = affect.get("context_emotions") if isinstance(affect, dict) else None
        if state is None:
            stats["without_emotions"] += 1
            continue
        person_key = account_person_key(scope["instance_id"], scope["persona_id"],
                                        scope["platform"], account_id)
        if (not _valid_state(state) or "owner" in state and state["owner"] != person_key):
            stats["invalid_state"] += 1
            continue
        if scope["scene_kind"] not in ACTIVE_SCENES:
            # 群聊与私聊之外的对象情绪只留在原记录里作审计，不参与合并。
            stats["audit_only"] += 1
            continue
        records.append(ConversationRecord(
            scope_key=scope_key, generation=generation, version=version,
            updated_at=updated_at, account_id=account_id,
            scene_kind=scope["scene_kind"], scene_id=scope["scene_id"],
            person_key=person_key, state=state,
            persona=(affect.get("context_emotions_persona")
                     if isinstance(affect.get("context_emotions_persona"), str) else ""),
            epoch=(affect.get("context_emotions_epoch")
                   if isinstance(affect.get("context_emotions_epoch"), str) else ""),
            scope=scope))
    return records, stats


def _person_records(conn):
    result, invalid = {}, 0
    for row in conn.execute(
            """SELECT owner_key, version, updated_at, value_json
               FROM owner_states WHERE kind=?""", (PERSON_KIND,)):
        owner_key, version, updated_at, payload = row
        try:
            value = json.loads(payload)
        except (TypeError, ValueError):
            invalid += 1
            continue
        state = value.get("context_emotions") if isinstance(value, dict) else None
        if (not isinstance(value, dict) or not isinstance(value.get("target"), str)
                or not isinstance(state, dict) or not _valid_state(state)
                or not _finite(updated_at)):
            invalid += 1
            continue
        result[owner_key] = PersonRecord(
            owner_key=owner_key, version=version, updated_at=updated_at, value=value,
            state=state, persona=(value.get("persona")
                                  if isinstance(value.get("persona"), str) else ""),
            epoch=(value.get("epoch") if isinstance(value.get("epoch"), str) else ""))
    return result, invalid


def _person_versions(conn):
    """包括解析失败的行：覆盖时沿用旧版本号递增，避免版本回退。"""
    return {row[0]: row[1] for row in conn.execute(
        "SELECT owner_key, version FROM owner_states WHERE kind=?", (PERSON_KIND,))}


def _groups(records):
    grouped = {}
    for record in records:
        grouped.setdefault(record.person_key, []).append(record)
    return grouped


def _winner(records):
    # 最近更新优先；同一时刻取情绪项更多、再按会话键稳定排序。
    return max(records, key=lambda item: (item.updated_at, item.items, item.scope_key))


def _audit(conn, *, now, actor_id, reason, action, value):
    reason = (reason or "").strip()
    if not actor_id or not reason:
        raise ValueError("invalid audit")
    payload = _dump(value)
    if len(payload) > MAX_ROW_CHARS:
        raise ValueError("audit payload too large")
    conn.execute(
        """INSERT INTO audit(scope_key,generation,action,reason_code,occurred_at,
           actor_id,value_json) VALUES(?,?,?,?,?,?,?)""",
        ("", 0, action, "emotion_dimension", now, actor_id, payload))


def preview_merge(conn):
    records, scan = _scan(conn)
    people, invalid_people = _person_records(conn)
    grouped = _groups(records)
    pending, kept = [], 0
    accounts = set()
    for person_key, items in grouped.items():
        winner = _winner(items)
        current = people.get(person_key)
        if (current is not None and current.value.get("target") == winner.account_id
                and current.updated_at >= winner.updated_at):
            kept += 1
            continue
        pending.extend(items)
        accounts.add(winner.account_id)
    return {
        "records": len(pending), "accounts": len(accounts),
        "total_records": len(records), "total_accounts": len(grouped),
        "groups": len({item.person_key for item in pending}),
        "kept_accounts": kept, "existing_people": len(people),
        "invalid_people": invalid_people,
        **{key: scan[key] for key in ("scanned", "stale", "invalid_scope",
                                      "invalid_value", "invalid_state", "audit_only")},
    }


def merge_to_people(conn, *, actor_id, reason, now=None):
    """把同一账号在群/私聊里的会话情绪并成人级记录；取最近更新的一条。"""
    now = time.time() if now is None else now
    conn.execute("BEGIN IMMEDIATE")
    try:
        records, scan = _scan(conn)
        people, invalid_people = _person_records(conn)
        versions = _person_versions(conn)
        grouped = _groups(records)
        created = updated = kept = pending_records = 0
        details = []
        for person_key, items in sorted(grouped.items()):
            winner = _winner(items)
            current = people.get(person_key)
            target_ok = current is not None and current.value.get("target") == winner.account_id
            if target_ok and current.updated_at >= winner.updated_at:
                kept += 1
                details.append({"account_id": winner.account_id, "action": "kept",
                                "scenes": sorted({item.scene_kind for item in items}),
                                "sources": len(items)})
                continue
            pending_records += len(items)
            persona = winner.persona or (current.persona if target_ok else "")
            epoch = winner.epoch or (current.epoch if target_ok else "")
            payload = _dump({"version": 1, "target": winner.account_id,
                             "persona": persona, "epoch": epoch,
                             "context_emotions": winner.state})
            if len(payload) > MAX_ROW_CHARS:
                raise ValueError("person state payload too large")
            if target_ok:
                conn.execute(
                    """UPDATE owner_states SET version=?,updated_at=?,value_json=?
                       WHERE owner_key=? AND kind=?""",
                    (current.version + 1, now, payload, person_key, PERSON_KIND))
                updated += 1
                action = "updated"
            else:
                version = versions.get(person_key, 0) + 1
                conn.execute(
                    """INSERT INTO owner_states(owner_key,kind,version,updated_at,value_json)
                       VALUES(?,?,?,?,?)
                       ON CONFLICT(owner_key,kind) DO UPDATE SET
                       version=excluded.version,updated_at=excluded.updated_at,
                       value_json=excluded.value_json""",
                    (person_key, PERSON_KIND, version, now, payload))
                created += 1
                action = "created"
            details.append({"account_id": winner.account_id, "action": action,
                            "scenes": sorted({item.scene_kind for item in items}),
                            "sources": len(items), "winner_scene": winner.scene_kind,
                            "items": winner.items})
        stats = {"direction": "merge", "records": pending_records,
                 "accounts": created + updated, "total_records": len(records),
                 "total_accounts": len(grouped), "created": created, "updated": updated,
                 "kept": kept, "invalid_people": invalid_people,
                 **{key: scan[key] for key in ("scanned", "stale", "invalid_scope",
                                               "invalid_value", "invalid_state",
                                               "audit_only")}}
        _audit(conn, now=now, actor_id=actor_id, reason=reason,
               action="context_emotions.migrate", value=stats)
        conn.commit()
        return {**stats, "details": details}
    except BaseException:
        conn.rollback()
        raise


def preview_fork(conn):
    records, scan = _scan(conn)
    people, _invalid_people = _person_records(conn)
    return {"records": len(records), "accounts": len({item.account_id for item in records}),
            "groups": len({item.person_key for item in records}),
            "people": len(people),
            **{key: scan[key] for key in ("scanned", "stale", "invalid_scope",
                                          "invalid_value", "invalid_state", "audit_only")}}


def _account_token(scope, scope_key, account_id):
    return {"account_key": hashlib.sha256(_dump([scope_key, account_id])).hexdigest(),
            "persona_revision": scope.get("persona_revision", "0"),
            "identity_revision": scope.get("identity_revision", "0"),
            "audience": list(scope.get("audience") or ())}


def _scene_value(conn, scope_key, account_id):
    row = conn.execute(
        """SELECT version,value_json FROM states WHERE scope_key=?
           AND kind='relationship' AND record_key=?""",
        (scope_key, account_id)).fetchone()
    if row is None:
        return None, None
    try:
        value = json.loads(row[1])
    except (TypeError, ValueError):
        return row[0], None
    return row[0], value


def _write_scene(conn, scope_key, account_id, version, value, now):
    payload = _dump(value)
    if len(payload) > MAX_ROW_CHARS:
        raise ValueError("scene state payload too large")
    conn.execute(
        """UPDATE states SET version=?,updated_at=?,value_json=?
           WHERE scope_key=? AND kind='relationship' AND record_key=?""",
        (version + 1, now, payload, scope_key, account_id))


def fork_to_conversation(conn, *, current_scope_key=None, current_generation=None,
                         current_account_id=None, current_token=None,
                         actor_id, reason, now=None):
    """拆回会话维度：只把当前账号的合并情绪复制到当前会话，其余会话清零。"""
    now = time.time() if now is None else now
    conn.execute("BEGIN IMMEDIATE")
    try:
        records, scan = _scan(conn)
        people, invalid_people = _person_records(conn)
        current_key = (current_scope_key, current_account_id)
        cleared, copied, accounts = 0, False, set()
        cleared_rows = []
        for record in records:
            accounts.add(record.account_id)
            if (record.scope_key, record.account_id) == current_key:
                continue  # 当前会话在下面一次写完：先清零，再放合并值。
            version, value = _scene_value(conn, record.scope_key, record.account_id)
            affect = value.get("_account_affect") if isinstance(value, dict) else None
            if version is None or not isinstance(affect, dict):
                continue
            for key in CONTEXT_KEYS:
                affect.pop(key, None)
            value["_account_affect"] = affect
            _write_scene(conn, record.scope_key, record.account_id, version, value, now)
            cleared += 1
            cleared_rows.append(record)
        if current_scope_key and current_generation is not None and current_account_id:
            scope_row = conn.execute(
                "SELECT context_json FROM scopes WHERE scope_key=?",
                (current_scope_key,)).fetchone()
            scope = _parse_scope(scope_row[0]) if scope_row else None
            version, value = _scene_value(conn, current_scope_key, current_account_id)
            if scope is not None and version is not None and isinstance(value, dict):
                person_key = account_person_key(scope["instance_id"], scope["persona_id"],
                                                scope["platform"], current_account_id)
                person = people.get(person_key)
                affect = value.get("_account_affect")
                affect = dict(affect) if isinstance(affect, dict) else {}
                had_context = "context_emotions" in affect
                for key in CONTEXT_KEYS:
                    affect.pop(key, None)
                if person is not None and person.value.get("target") == current_account_id:
                    # 群聊 scope 的 context_json 可能属于另一个成员；优先用调用方传来的
                    # 当前会话真实 token，其次保留原记录的 token。
                    if isinstance(current_token, dict):
                        affect["context"] = dict(current_token)
                    elif not isinstance(affect.get("context"), dict):
                        affect["context"] = _account_token(scope, current_scope_key,
                                                           current_account_id)
                    affect["context_emotions"] = person.state
                    affect["context_emotions_persona"] = person.persona
                    affect["context_emotions_epoch"] = person.epoch
                    copied = True
                if copied or had_context:
                    if affect:
                        value["_account_affect"] = affect
                    else:
                        value.pop("_account_affect", None)
                    _write_scene(conn, current_scope_key, current_account_id,
                                 version, value, now)
                    cleared += 1
                    cleared_rows.append(next(
                        (item for item in records
                         if item.scope_key == current_scope_key
                         and item.account_id == current_account_id), None))
        stats = {"direction": "fork", "records": cleared, "accounts": len(accounts),
                 "copied": copied, "people": len(people), "invalid_people": invalid_people,
                 **{key: scan[key] for key in ("scanned", "stale", "invalid_scope",
                                               "invalid_value", "invalid_state",
                                               "audit_only")}}
        _audit(conn, now=now, actor_id=actor_id, reason=reason,
               action="context_emotions.migrate", value=stats)
        conn.commit()
        return {**stats,
                "details": [item.detail() for item in cleared_rows if item is not None]}
    except BaseException:
        conn.rollback()
        raise


def _print_human(stats):
    print(json.dumps(stats, ensure_ascii=False, indent=2))


def main(argv=None):
    parser = argparse.ArgumentParser(description="LivingEmotion 对象情绪维度迁移")
    parser.add_argument("--db", required=True, help="livingemotion.sqlite3 路径")
    parser.add_argument("--mode", required=True,
                        choices=("preview-merge", "preview-fork", "merge", "fork"))
    parser.add_argument("--actor", default="offline-migration")
    parser.add_argument("--reason", default="对象情绪维度历史数据迁移")
    parser.add_argument("--current-scope", default="")
    parser.add_argument("--current-account", default="")
    parser.add_argument("--current-generation", type=int, default=0)
    parser.add_argument("--backup", action="store_true",
                        help="写操作前复制一份单文件备份（sqlite online backup）")
    args = parser.parse_args(argv)
    conn = sqlite3.connect(args.db, timeout=30)
    try:
        if args.mode.startswith("preview"):
            stats = preview_merge(conn) if args.mode == "preview-merge" else preview_fork(conn)
            _print_human(stats)
            return 0
        if args.backup:
            target = f"{args.db}.migration-{time.strftime('%Y%m%dT%H%M%S')}"
            with sqlite3.connect(target) as backup:
                conn.backup(backup)
            print(f"backup: {target}", file=sys.stderr)
        if args.mode == "merge":
            stats = merge_to_people(conn, actor_id=args.actor, reason=args.reason)
        else:
            if not args.current_scope or not args.current_account:
                stats = fork_to_conversation(
                    conn, actor_id=args.actor, reason=args.reason)
            else:
                stats = fork_to_conversation(
                    conn, current_scope_key=args.current_scope,
                    current_generation=args.current_generation,
                    current_account_id=args.current_account,
                    actor_id=args.actor, reason=args.reason)
        _print_human(stats)
        return 0
    finally:
        conn.close()


if __name__ == "__main__":
    raise SystemExit(main())
