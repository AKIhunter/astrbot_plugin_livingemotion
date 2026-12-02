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
