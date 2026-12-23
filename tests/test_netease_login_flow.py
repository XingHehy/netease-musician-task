"""二维码/短信登录流程状态机测试（假 client，不发真实请求）。"""

import pytest

from app.netease_login_flow import QrLoginFlow, QrState, SmsLoginFlow, SmsState


class FakeQrClient:
    def __init__(self, check_codes):
        self.check_codes = list(check_codes)
        self.key_seq = 0

    def qr_unikey(self, transport="eapi"):
        self.key_seq += 1
        return 200, {"code": 200, "unikey": f"key-{self.key_seq}"}

    def qr_check(self, unikey, transport="eapi"):
        code = self.check_codes.pop(0) if self.check_codes else 801
        return 200, {"code": code}


def test_qr_generate_and_waiting():
    flow = QrLoginFlow(FakeQrClient([801]))
    url = flow.generate()
    assert url == "https://music.163.com/login?codekey=key-1"
    assert flow.poll_once() is QrState.WAITING


def test_qr_expired_auto_refreshes():
    flow = QrLoginFlow(FakeQrClient([800, 801]), max_refresh=3)
    flow.generate()
    assert flow.poll_once() is QrState.WAITING  # 过期后自动刷新继续等待
    assert flow.unikey == "key-2"
    assert flow.refresh_count == 1
    assert flow.poll_once() is QrState.WAITING


def test_qr_expired_stops_after_max_refresh():
    flow = QrLoginFlow(FakeQrClient([800, 800]), max_refresh=1)
    flow.generate()
    flow.poll_once()  # 第一次过期刷新
    assert flow.poll_once() is QrState.EXPIRED  # 超上限不再刷新


def test_qr_scanned_confirmed_and_risk():
    flow = QrLoginFlow(FakeQrClient([802, 803]))
    flow.generate()
    assert flow.poll_once() is QrState.SCANNED
    assert flow.poll_once() is QrState.CONFIRMED

    risk = QrLoginFlow(FakeQrClient([8821]))
    risk.generate()
    assert risk.poll_once() is QrState.RISK_CAPTCHA


class FakeSmsClient:
    def __init__(self, sent_code=200, verify_code=200, login_code=200):
        self.sent_code = sent_code
        self.verify_code = verify_code
        self.login_code = login_code
        self.sent_calls = 0

    def captcha_sent(self, phone, ctcode="86"):
        self.sent_calls += 1
        return 200, {"code": self.sent_code}

    def captcha_verify(self, phone, captcha, ctcode="86"):
        return 200, {"code": self.verify_code}

    def login_cellphone_captcha(self, phone, captcha, countrycode="86"):
        return 200, {"code": self.login_code}


def test_sms_flow_happy_path_and_cooldown():
    client = FakeSmsClient()
    flow = SmsLoginFlow(client, "13800000000")
    assert flow.send(now=1000.0) is SmsState.SENT
    with pytest.raises(RuntimeError):
        flow.send(now=1030.0)  # 冷却内拒绝重复发码
    assert client.sent_calls == 1
    assert flow.verify_and_login("1234") is SmsState.LOGGED_IN


def test_sms_flow_risk_captcha_classification():
    flow = SmsLoginFlow(FakeSmsClient(login_code=8821), "13800000000")
    flow.send(now=1000.0)
    assert flow.verify_and_login("1234") is SmsState.RISK_CAPTCHA

    bad = SmsLoginFlow(FakeSmsClient(verify_code=503), "13800000000")
    bad.send(now=1000.0)
    assert bad.verify_and_login("0000") is SmsState.FAILED
