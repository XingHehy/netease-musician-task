from app.account_identity import account_label, mask_phone


def test_mask_phone_normal():
    assert mask_phone("13812345678") == "138****5678"


def test_mask_phone_short_and_empty():
    assert mask_phone("") == ""
    assert mask_phone(None) == ""
    assert mask_phone("12") == "****"
    assert mask_phone("12345") == "1****5"


def test_account_label_with_nickname():
    acc = {"nickname": "小明", "phone": "13812345678"}
    assert account_label(account=acc) == "小明（138****5678）"


def test_account_label_phone_only():
    assert account_label(phone="13812345678") == "138****5678"
