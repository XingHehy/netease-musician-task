from app import repository as repo


def test_settings_roundtrip():
    repo.set_setting("test_key", "42")
    assert repo.get_setting("test_key") == "42"
    assert repo.get_setting_int("test_key", 0) == 42
    repo.set_setting("test_key", "not-a-number")
    assert repo.get_setting_int("test_key", 7) == 7
    assert repo.get_setting("missing_key", "fallback") == "fallback"


def test_settings_bool():
    repo.set_setting("test_flag", "1")
    assert repo.get_setting_bool("test_flag", False) is True
    repo.set_setting("test_flag", "0")
    assert repo.get_setting_bool("test_flag", True) is False
    assert repo.get_setting_bool("missing_flag", True) is True


def test_account_crud():
    account_id = repo.create_account("13900001111", "secret", run_time="08:00")
    acc = repo.get_account(account_id)
    assert acc is not None
    assert acc["phone"] == "13900001111"
    assert acc["account_role"] == "musician"
    assert acc["daily_tasks_enabled"] == 1

    repo.update_account(account_id, cookie_status="expired", nickname="测试")
    acc = repo.get_account(account_id)
    assert acc["cookie_status"] == "expired"
    assert acc["nickname"] == "测试"

    # 白名单外的字段不许写进去
    repo.update_account(account_id, id=99999)
    assert repo.get_account(account_id)["id"] == account_id

    repo.delete_account(account_id)
    assert repo.get_account(account_id) is None


def test_player_role_defaults():
    account_id = repo.create_account("13900002222", "secret", account_role="player")
    acc = repo.get_account(account_id)
    assert acc["daily_tasks_enabled"] == 0
    assert acc["local_listen_enabled"] == 1
    repo.delete_account(account_id)
