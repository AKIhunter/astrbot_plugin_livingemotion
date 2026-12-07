"""首次启用新手引导：首次安装待引导、老用户自动完成、保存后不再弹。"""
import json
from pathlib import Path
from types import SimpleNamespace

from astrbot_plugin_livingemotion.runtime import onboarding
from test_configuration_receipt import NativeConfig, SaveConsole
from test_management_dto import ConsoleDouble


def make_plugin(data_dir, *, first_deploy=False, config_path=None):
    config = NativeConfig({})
    if first_deploy:
        config.first_deploy = True
    if config_path is not None:
        config.config_path = str(config_path)
    return SimpleNamespace(data_dir=data_dir, native_config=config)


def status_file(data_dir):
    return Path(data_dir) / onboarding.FILE_NAME


def test_first_install_is_pending_and_persisted(tmp_path):
    plugin = make_plugin(tmp_path / "plugin_data", first_deploy=True)
    assert onboarding.snapshot(plugin)["pending"] is True
    disk = json.loads(status_file(tmp_path / "plugin_data").read_text(encoding="utf-8"))
    assert disk["status"] == onboarding.PENDING
    assert disk["source"] == "first_enable"


def test_missing_config_file_counts_as_first_install(tmp_path):
    plugin = make_plugin(tmp_path / "plugin_data", config_path=tmp_path / "missing.json")
    assert onboarding.snapshot(plugin)["pending"] is True


def test_existing_user_is_completed_without_prompt(tmp_path):
    config_path = tmp_path / "astrbot_plugin_livingemotion_config.json"
    config_path.write_text("{}", encoding="utf-8")
    plugin = make_plugin(tmp_path / "plugin_data", config_path=config_path)
    assert onboarding.snapshot(plugin)["pending"] is False
    disk = json.loads(status_file(tmp_path / "plugin_data").read_text(encoding="utf-8"))
    assert disk["status"] == onboarding.COMPLETED
    assert disk["source"] == "existing_user"


def test_close_without_save_stays_pending(tmp_path):
    plugin = make_plugin(tmp_path / "plugin_data", first_deploy=True)
    assert onboarding.snapshot(plugin)["pending"] is True
    # 模拟重新打开页面：重新读盘而不是复用内存状态。
    del plugin._onboarding_state
    assert onboarding.snapshot(plugin)["pending"] is True


def test_completed_state_wins_after_reload(tmp_path):
    plugin = make_plugin(tmp_path / "plugin_data", first_deploy=True)
    onboarding.complete(plugin, "config_saved")
    assert onboarding.snapshot(plugin)["pending"] is False
    reloaded = make_plugin(tmp_path / "plugin_data", first_deploy=True)
    assert onboarding.snapshot(reloaded)["pending"] is False


async def test_console_save_completes_onboarding(le_store, le_context, tmp_path):
    app = SaveConsole(le_store, le_context)
    app.data_dir = tmp_path / "plugin_data"
    app.native_config.first_deploy = True
    assert onboarding.snapshot(app)["pending"] is True

    await app.update_config({"home_city": "成都"}, expected_revision=app.config_revision,
                            reason="", actor_id="synthetic-admin", receipt="config")

    assert onboarding.snapshot(app)["pending"] is False
    disk = json.loads(status_file(tmp_path / "plugin_data").read_text(encoding="utf-8"))
    assert disk["status"] == onboarding.COMPLETED
    assert disk["source"] == "config_saved"


async def test_console_state_exposes_onboarding_pending(le_store, le_context, tmp_path):
    app = ConsoleDouble(le_store, le_context)
    app.data_dir = tmp_path / "plugin_data"
    app.native_config = NativeConfig({})
    app.native_config.first_deploy = True
    state = await app.console_state()
    assert state["onboarding"] == {"pending": True, "status": onboarding.PENDING}
