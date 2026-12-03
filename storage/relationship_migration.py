"""One-shot relationship default-score migration.

Only untouched default records (score == 200 and no console override) move to
260. Manual corrections and every other score stay byte-for-byte unchanged.
The marker and all row updates share one transaction, so a crash retries the
whole operation instead of leaving a half-migrated database.

A relationship record belongs to its scope. Group scopes hold one record per
member, so ``states.record_key`` (the member account) must not have to equal the
scope context's ``account_id`` (the account which first created the scope).
0.14.2 also repairs databases which 0.14.0/0.14.1 marked as done after skipping
those member records as invalid.
"""

from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass, replace
from typing import Any

from astrbot.api import logger

from ..contracts import Context, SceneKind, account_person_key, canonical_json
from ..domain.relationship import relationship_stage

MARKER_KEY = "relationship.default_score.v260"
MARKER_VERSION = 2
OVERRIDE_PREFIX = "console.relationship.override.v1:"
DAILY_LIST_PREFIX = "console.relationship.daily.v1:"
ACTION = "relationship.default_score_migrated"
REASON = "score_200_to_260"
ACTOR = "system:relationship-default-score-v260"


@dataclass(frozen=True)
class MigrationResult:
    ran: bool
    migrated: int = 0
    skipped_override: int = 0
    skipped_manual: int = 0
    skipped_invalid: int = 0
    snapshots_cleared: int = 0


def _marker(connection: sqlite3.Connection) -> dict[str, Any] | None:
    row = connection.execute("SELECT value FROM runtime_meta WHERE key=?",
                             (MARKER_KEY,)).fetchone()
    if row is None:
        return None
    try:
        value = json.loads(row[0])
    except (TypeError, ValueError):
        return {"invalid": True}
    return value if isinstance(value, dict) else {"invalid": True}


def _score(value: Any) -> float | None:
    if type(value) not in (int, float) or isinstance(value, bool):
        return None
    return float(value)


def _count(value: Any) -> int:
    return value if type(value) is int and value >= 0 else 0


def _repair_needed(marker: dict[str, Any] | None) -> bool:
    """Only a marker written before 0.14.2 can hide previously skipped rows."""
    return bool(
        marker
        and marker.get("invalid") is not True
        and _count(marker.get("version")) < MARKER_VERSION
        and _count(marker.get("skipped_invalid")) > 0
    )


def _state_account(context: Context, record_key: str) -> str | None:
    """Account owning a relationship record, or None when it is foreign.

    Private scopes keep the strict record_key == account_id rule. Group scopes
    hold one relationship per member, so any non-empty record_key is valid.
    """
    if not record_key:
        return None
    if record_key == context.account_id or context.scene_kind == SceneKind.GROUP:
        return record_key
    return None


def migrate_default_relationship_score(
    connection: sqlite3.Connection, *, now: float,
) -> MigrationResult:
    """Run once per database, plus one repair pass for pre-0.14.2 markers."""
    marker = _marker(connection)
    if marker is not None and not _repair_needed(marker):
        return MigrationResult(ran=False)
    connection.execute("BEGIN IMMEDIATE")
    try:
        marker = _marker(connection)
        repair = _repair_needed(marker)
        if marker is not None and not repair:
            connection.commit()
            return MigrationResult(ran=False)
        rows = connection.execute(
            "SELECT s.scope_key,s.generation,s.record_key,s.version,s.value_json,"
            "c.context_json FROM states s JOIN scopes c ON c.scope_key=s.scope_key "
            "WHERE s.kind='relationship'"
        ).fetchall()
        migrated = skipped_override = skipped_manual = skipped_invalid = 0
        for row in rows:
            try:
                value = json.loads(row["value_json"])
                context = Context.from_dict(json.loads(row["context_json"]))
            except (TypeError, ValueError, KeyError):
                skipped_invalid += 1
                continue
            if not isinstance(value, dict) or _score(value.get("score")) != 200.0:
                continue
            account = _state_account(context, row["record_key"])
            if account is None:
                skipped_invalid += 1
                continue
            person = context if account == context.account_id else replace(
                context, account_id=account)
            override_key = OVERRIDE_PREFIX + account_person_key(person)
            if connection.execute("SELECT 1 FROM runtime_meta WHERE key=?",
                                  (override_key,)).fetchone() is not None:
                skipped_override += 1
                continue
            reasons = value.get("reason_codes")
            if isinstance(reasons, list) and "manual_correction" in reasons:
                skipped_manual += 1
                continue
            before = {"score": value.get("score"), "stage": value.get("stage")}
            value["score"] = 260.0
            value["stage"] = relationship_stage(260.0)
            encoded = canonical_json(value)
            cursor = connection.execute(
                "UPDATE states SET value_json=?,version=version+1 "
                "WHERE scope_key=? AND kind='relationship' AND record_key=? AND version=?",
                (encoded, row["scope_key"], row["record_key"], row["version"]),
            )
            if cursor.rowcount != 1:
                skipped_invalid += 1
                continue
            connection.execute(
                "INSERT INTO audit(scope_key,generation,action,reason_code,occurred_at,"
                "actor_id,value_json) VALUES(?,?,?,?,?,?,?)",
                (row["scope_key"], row["generation"], ACTION, REASON, now, ACTOR,
                 canonical_json({"before": before,
                                 "after": {"score": 260.0, "stage": relationship_stage(260.0)}})),
            )
            migrated += 1
        snapshots = 0
        if migrated:
            cursor = connection.execute(
                "DELETE FROM runtime_meta WHERE key LIKE ?", (DAILY_LIST_PREFIX + "%",))
            snapshots = max(0, cursor.rowcount)
        if repair:
            marker_value = {
                "version": MARKER_VERSION,
                "migrated": _count(marker.get("migrated")) + migrated,
                "skipped_override": _count(marker.get("skipped_override")),
                "skipped_manual": _count(marker.get("skipped_manual")),
                "skipped_invalid": skipped_invalid,
                "snapshots_cleared": _count(marker.get("snapshots_cleared")) + snapshots,
                "repaired": migrated,
                "at": now,
            }
        else:
            marker_value = {
                "version": MARKER_VERSION, "migrated": migrated,
                "skipped_override": skipped_override, "skipped_manual": skipped_manual,
                "skipped_invalid": skipped_invalid, "snapshots_cleared": snapshots,
                "at": now,
            }
        connection.execute(
            "INSERT INTO runtime_meta(key,value) VALUES(?,?) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            (MARKER_KEY, canonical_json(marker_value)),
        )
        connection.commit()
        if migrated or skipped_invalid:
            logger.warning(
                "[LE-migrate] relationship default 200->260 migrated=%d override=%d "
                "manual=%d invalid=%d snapshots=%d",
                migrated, skipped_override, skipped_manual, skipped_invalid, snapshots,
            )
        return MigrationResult(True, migrated, skipped_override, skipped_manual,
                               skipped_invalid, snapshots)
    except BaseException:
        connection.rollback()
        raise
