import json
import sqlite3

import pytest

from astrbot_plugin_livingemotion.contracts import Context, SceneKind, StateWrite, to_dict
from astrbot_plugin_livingemotion.domain.relationship import initial_relationship
from astrbot_plugin_livingemotion.storage import SQLiteStore
from astrbot_plugin_livingemotion.storage.console_data import (
    RELATIONSHIP_LIST_PREFIX, write_relationship_override,
)
from astrbot_plugin_livingemotion.storage.relationship_migration import MARKER_KEY


def _context(account):
    return Context("bot", "persona", "adapter", "qq", SceneKind.PRIVATE, f"chat-{account}",
                   account, audience=(account, "bot"), route=f"qq:FriendMessage:{account}")


def _group_context(account, group="20000"):
    return Context("bot", "persona", "adapter", "qq", SceneKind.GROUP, group,
                   account, audience=(account, "bot"), route=f"qq:GroupMessage:{group}")


def _marker_value(path):
    connection = sqlite3.connect(path)
    row = connection.execute("SELECT value FROM runtime_meta WHERE key=?",
                             (MARKER_KEY,)).fetchone()
    connection.close()
    return json.loads(row[0])


def _state_row(path, context, record_key):
    connection = sqlite3.connect(path)
    row = connection.execute(
        "SELECT version,updated_at,value_json FROM states "
        "WHERE scope_key=? AND kind='relationship' AND record_key=?",
        (context.scope_key, record_key)).fetchone()
    connection.close()
    return row


async def _open(path):
    store = SQLiteStore(path, clock=lambda: 1_800_000_001.0)
    await store.open()
    return store


async def _seed(store, context, *, score=200.0, reason_codes=("initial_relationship_default",)):
    await store.register_context(context)
    await store.initialize_state_mode(context, shared=False)
    value = to_dict(initial_relationship())
    value.update(score=score, stage="stage_1" if score < 260 else "stage_1",
                 reason_codes=list(reason_codes))
    assert (await store.write_states(context, 0, (
        StateWrite("relationship", value, 0, context.account_id),
    ))).accepted


@pytest.mark.asyncio
async def test_migration_only_moves_untouched_200_and_is_idempotent(tmp_path):
    path = tmp_path / "migration.sqlite3"
    store = await _open(path)
    try:
        plain = _context("10001")
        overridden = _context("10002")
        manual = _context("10003")
        other = _context("10004")
        await _seed(store, plain)
        await _seed(store, overridden)
        await _seed(store, manual, reason_codes=("manual_correction",))
        await _seed(store, other, score=300.0)
        await write_relationship_override(
            store, overridden, expected_version=0, actor_id="admin", reason="manual",
            score=30)
    finally:
        await store.close()

    connection = sqlite3.connect(path)
    connection.execute("DELETE FROM runtime_meta WHERE key=?", (MARKER_KEY,))
    connection.execute("INSERT INTO runtime_meta(key,value) VALUES(?,?)",
                       (RELATIONSHIP_LIST_PREFIX + "stale", json.dumps({"day": "old"})))
    connection.commit()
    connection.close()

    store = await _open(path)
    try:
        values = {}
        for context in (_context("10001"), _context("10002"), _context("10003"),
                        _context("10004")):
            record = await store.get_state(context, "relationship", context.account_id)
            values[context.account_id] = record.value["score"]
        assert values == {"10001": 260.0, "10002": 200.0, "10003": 200.0, "10004": 300.0}
        audits = await store.audit_records()
        migrated = [row for row in audits if row["action"] == "relationship.default_score_migrated"]
        assert len(migrated) == 1
        connection = sqlite3.connect(path)
        assert connection.execute("SELECT 1 FROM runtime_meta WHERE key=?",
                                  (RELATIONSHIP_LIST_PREFIX + "stale",)).fetchone() is None
        marker = json.loads(connection.execute(
            "SELECT value FROM runtime_meta WHERE key=?", (MARKER_KEY,)).fetchone()[0])
        connection.close()
        assert marker["migrated"] == 1 and marker["skipped_override"] == 1
        assert marker["skipped_manual"] == 1
    finally:
        await store.close()

    store = await _open(path)
    try:
        audits = await store.audit_records()
        assert len([row for row in audits
                    if row["action"] == "relationship.default_score_migrated"]) == 1
    finally:
        await store.close()


@pytest.mark.asyncio
async def test_group_scope_migrates_member_records_despite_scope_account(tmp_path):
    path = tmp_path / "group.sqlite3"
    store = await _open(path)
    try:
        first = _group_context("10001")
        second = _group_context("10002")
        overridden = _group_context("10003")
        await _seed(store, first)
        await _seed(store, second)
        await _seed(store, overridden)
        await write_relationship_override(
            store, overridden, expected_version=0, actor_id="admin", reason="manual",
            score=30)
    finally:
        await store.close()

    connection = sqlite3.connect(path)
    connection.execute("DELETE FROM runtime_meta WHERE key=?", (MARKER_KEY,))
    connection.commit()
    connection.close()

    store = await _open(path)
    try:
        values = {}
        for context in (first, second, overridden):
            record = await store.get_state(context, "relationship", context.account_id)
            values[context.account_id] = record.value["score"]
        assert values == {"10001": 260.0, "10002": 260.0, "10003": 200.0}
        audits = await store.audit_records()
        assert len([row for row in audits
                    if row["action"] == "relationship.default_score_migrated"]) == 2
    finally:
        await store.close()

    marker = _marker_value(path)
    assert marker["version"] == 2
    assert marker["migrated"] == 2 and marker["skipped_override"] == 1
    assert marker["skipped_invalid"] == 0


@pytest.mark.asyncio
async def test_existing_marker_with_skipped_invalid_repairs_group_rows(tmp_path):
    path = tmp_path / "repair.sqlite3"
    store = await _open(path)
    try:
        first = _group_context("10001")
        second = _group_context("10002")
        already = _group_context("10003")
        await _seed(store, first)
        await _seed(store, second)
        await _seed(store, already, score=260.0)
    finally:
        await store.close()

    connection = sqlite3.connect(path)
    connection.execute(
        "INSERT OR REPLACE INTO runtime_meta(key,value) VALUES(?,?)",
        (MARKER_KEY, json.dumps({"version": 1, "migrated": 0, "skipped_override": 0,
                                 "skipped_manual": 0, "skipped_invalid": 2,
                                 "snapshots_cleared": 0, "at": 1.0})),
    )
    connection.execute(
        "INSERT OR REPLACE INTO runtime_meta(key,value) VALUES(?,?)",
        (RELATIONSHIP_LIST_PREFIX + "stale", json.dumps({"day": "old"})),
    )
    connection.commit()
    before = connection.execute(
        "SELECT version,updated_at FROM states "
        "WHERE scope_key=? AND kind='relationship' AND record_key=?",
        (already.scope_key, already.account_id)).fetchone()
    connection.close()

    store = await _open(path)
    try:
        for context in (first, second, already):
            record = await store.get_state(context, "relationship", context.account_id)
            assert record.value["score"] == 260.0
        audits = await store.audit_records()
        assert len([row for row in audits
                    if row["action"] == "relationship.default_score_migrated"]) == 2
    finally:
        await store.close()

    connection = sqlite3.connect(path)
    after = connection.execute(
        "SELECT version,updated_at FROM states "
        "WHERE scope_key=? AND kind='relationship' AND record_key=?",
        (already.scope_key, already.account_id)).fetchone()
    assert after == before
    marker = json.loads(connection.execute(
        "SELECT value FROM runtime_meta WHERE key=?", (MARKER_KEY,)).fetchone()[0])
    assert marker["version"] == 2
    assert marker["migrated"] == 2 and marker["repaired"] == 2
    assert marker["skipped_invalid"] == 0 and marker["snapshots_cleared"] == 1
    assert connection.execute("SELECT 1 FROM runtime_meta WHERE key=?",
                              (RELATIONSHIP_LIST_PREFIX + "stale",)).fetchone() is None
    repaired_at = marker["at"]
    connection.close()

    store = await _open(path)
    try:
        audits = await store.audit_records()
        assert len([row for row in audits
                    if row["action"] == "relationship.default_score_migrated"]) == 2
    finally:
        await store.close()
    marker = _marker_value(path)
    assert marker["at"] == repaired_at and marker["migrated"] == 2


@pytest.mark.asyncio
async def test_private_scope_still_requires_matching_account(tmp_path):
    path = tmp_path / "private.sqlite3"
    store = await _open(path)
    try:
        matched = _context("10001")
        foreign = _context("10002")
        await _seed(store, matched)
        await _seed(store, foreign)
    finally:
        await store.close()

    connection = sqlite3.connect(path)
    connection.execute(
        "UPDATE states SET record_key=? "
        "WHERE scope_key=? AND kind='relationship' AND record_key=?",
        ("99999", foreign.scope_key, foreign.account_id),
    )
    connection.execute("DELETE FROM runtime_meta WHERE key=?", (MARKER_KEY,))
    connection.commit()
    connection.close()

    store = await _open(path)
    try:
        record = await store.get_state(matched, "relationship", matched.account_id)
        assert record.value["score"] == 260.0
        audits = await store.audit_records()
        assert len([row for row in audits
                    if row["action"] == "relationship.default_score_migrated"]) == 1
    finally:
        await store.close()

    row = _state_row(path, foreign, "99999")
    assert json.loads(row[2])["score"] == 200.0
    marker = _marker_value(path)
    assert marker["migrated"] == 1 and marker["skipped_invalid"] == 1
