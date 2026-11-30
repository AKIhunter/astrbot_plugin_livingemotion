"""关系页画像读取：跨该账号的所有来源会话取最新，而不是只读 sources[0]。"""

from dataclasses import replace

from astrbot_plugin_livingemotion.contracts import Context, SceneKind
from astrbot_plugin_livingemotion.storage import SQLiteStore
from astrbot_plugin_livingemotion.storage.console_data import query_relationships, write_profile


async def test_relationship_profile_reads_latest_across_account_scopes(tmp_path):
    clock = [1_800_000_000.0]
    store = SQLiteStore(tmp_path / "profile-scope.sqlite3", clock=lambda: clock[0])
    await store.open()
    try:
        private = Context("bot-1", "persona-1", "adapter-1", "platform-1",
                          SceneKind.PRIVATE, "private-chat", "human-1")
        group = replace(private, scene_kind=SceneKind.GROUP, scene_id="group-chat")
        # groups 先注册，private 后注册：关系节点会把 private 当作 sources[0]。
        await store.register_context(group)
        clock[0] += 10
        await store.register_context(private)
        clock[0] += 10
        await write_profile(store, private, interests=["旧画像"])
        clock[0] += 10
        await write_profile(store, group, interests=["新画像"])

        selection = {"persona_id": private.persona_id, "view_scope": "global",
                     "context_id": "", "platform": ""}
        graph = await query_relationships(store, "local", selection)
        node = next(item for item in graph["nodes"] if item["account_id"] == "human-1")
        assert node["sources"][0]["view_scope"] == "private"
        assert node["profile"]["interests"] == ["新画像"]
    finally:
        await store.close()
