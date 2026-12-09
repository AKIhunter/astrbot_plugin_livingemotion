"""Active-behavior materials read the newest window and keep revision isolation."""

from dataclasses import replace

import pytest

from astrbot_plugin_livingemotion.config import Config
from astrbot_plugin_livingemotion.contracts import ActorRole, Context, Event, SceneKind
from astrbot_plugin_livingemotion.ports.memory import MemoryRequest
from astrbot_plugin_livingemotion.runtime.materials import Materials
from astrbot_plugin_livingemotion.storage import SQLiteStore


class MaterialsHarness(Materials):
    def __init__(self, store):
        self.store = store
        self.config = store.config
        self.memory = None

    async def validate_context(self, context):
        return True


@pytest.mark.asyncio
async def test_proactive_materials_read_latest_window_and_filter_old_revision(tmp_path):
    # 200 is the legacy raw value; the effective retention is 400.
    config = Config.from_mapping({"window_per_scope": 200, "window_global": 10000})
    assert config.window_per_scope == 400
    store = SQLiteStore(tmp_path / "materials.db", config=config,
                        clock=lambda: 1_800_000_001.0)
    await store.open()
    try:
        old = Context("bot-1", "persona-1", "adapter-1", "platform-1",
                      SceneKind.PRIVATE, "chat-1", "human-1",
                      route="verified:test:chat-1", persona_revision="old",
                      audience=("human-1", "bot-1"))
        current = replace(old, persona_revision="new")
        for index in range(205):
            context = old if index < 200 else current
            recorded = await store.commit_event(Event(
                f"event-{index}", "test", "message", context, ActorRole.HUMAN,
                1_800_000_000.0, f"source-{index}", actor_id="human-1",
                body=f"msg-{index}",
            ), 0)
            assert recorded.accepted

        harness = MaterialsHarness(store)
        request = MemoryRequest("request-1", "proactive:care_checkin", current)
        local = await harness.local_behavior_materials(request)
        assert [item.text for item in local] == [f"msg-{index}" for index in range(200, 205)]
        assert all(item.evidence.context.persona_revision == "new" for item in local)
        assert not await harness.local_behavior_materials(replace(request, purpose="simulation"))

        # The proactive path keeps one eligible item for care_checkin; the
        # rotation may pick any new-revision message, never an old one.
        selected = await harness.behavior_materials(request)
        assert len(selected.materials) == 1
        assert selected.materials[0].text in {f"msg-{index}" for index in range(200, 205)}

        # The old read path only sees the oldest 200 rows, all from the old revision.
        oldest = await store.read_window(current)
        assert all(row["metadata_json"]["context"]["persona_revision"] == "old"
                   for row in oldest)
    finally:
        await store.close()
