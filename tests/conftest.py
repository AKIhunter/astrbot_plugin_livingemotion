from dataclasses import replace
import zipfile

import pytest

# Runtime code always uses the host API; only this offline lane supplies a double.
from astrbot_plugin_livingemotion.scripts.offline_host import install_offline_api

install_offline_api()

from astrbot_plugin_livingemotion.contracts import ActorRole, Context, Event, SceneKind
from astrbot_plugin_livingemotion.storage import SQLiteStore


@pytest.fixture
def le_log():
    from astrbot.api import logger

    clear = getattr(logger, "clear", None)
    if clear is not None:
        clear()
        yield logger
        clear()
        return
    # 真实宿主 logger 没有离线记录器的 clear/text；在它之上挂一个只读记录器，
    # 不改变宿主日志输出，只给断言提供文本。
    import importlib

    handler_base = importlib.import_module("logging").Handler
    records = []

    class _Recorder(handler_base):
        def emit(self, record):
            try:
                records.append(record.getMessage())
            except Exception:
                pass

    handler = _Recorder()
    logger.addHandler(handler)

    class _Mirror:
        text = property(lambda self: "\n".join(records))

        @staticmethod
        def clear():
            records.clear()

    try:
        yield _Mirror()
    finally:
        logger.removeHandler(handler)


@pytest.fixture
def le_export():
    from astrbot_plugin_livingemotion.runtime.diagnostics import prepare

    def export(app):
        recorder, snapshot, sources = prepare(app)
        bundle = recorder.export(snapshot, sources)
        try:
            with zipfile.ZipFile(bundle.path) as archive:
                return {name: archive.read(name).decode() for name in archive.namelist()}
        finally:
            bundle.close()

    return export


@pytest.fixture
def le_context():
    return Context("bot-1", "persona-1", "adapter-1", "platform-1",
                   SceneKind.PRIVATE, "chat-1", "human-1", route="verified:test:chat-1")


@pytest.fixture
def le_event(le_context):
    return Event("event-1", "test-producer", "message", le_context, ActorRole.HUMAN,
                 1_800_000_000.0, "source-1", actor_id="human-1", body="synthetic test body")


@pytest.fixture
async def le_store(tmp_path):
    store = SQLiteStore(tmp_path / "livingemotion.sqlite3", clock=lambda: 1_800_000_001.0)
    await store.open()
    yield store
    await store.close()


@pytest.fixture
def le_event_factory(le_event):
    def create(number, **changes):
        return replace(le_event, event_id=f"event-{number}", source_id=f"source-{number}",
                       **changes)
    return create
