"""weapi / eapi 加密与登录接口参数构造测试（不发真实请求）。"""

import base64
import hashlib
import json

from Crypto.Cipher import AES
from Crypto.Util.Padding import unpad

from app.netease_crypto import (
    EAPI_KEY,
    IV,
    PRESET_KEY,
    eapi_encrypt,
    rsa_encrypt_secret_key,
    weapi_encrypt,
)
from app.netease_login import NeteaseLoginClient


def _aes_cbc_decrypt(ciphertext: bytes, key: bytes) -> bytes:
    cipher = AES.new(key, AES.MODE_CBC, IV)
    return unpad(cipher.decrypt(ciphertext), AES.block_size)


def test_weapi_params_roundtrip_with_fixed_secret_key():
    secret_key = "0123456789abcdef"
    data = {"type": 1, "csrf_token": ""}
    form = weapi_encrypt(data, secret_key=secret_key)

    first = _aes_cbc_decrypt(base64.b64decode(form["params"]), secret_key.encode())
    plain = _aes_cbc_decrypt(base64.b64decode(first), PRESET_KEY)
    assert json.loads(plain) == data
    assert len(form["encSecKey"]) == 256
    int(form["encSecKey"], 16)  # 必须是合法十六进制


def test_rsa_encrypt_secret_key_is_deterministic():
    # 无填充 RSA 是确定性的：同一密钥两次结果一致，长度固定 256 hex。
    a = rsa_encrypt_secret_key("0123456789abcdef")
    b = rsa_encrypt_secret_key("0123456789abcdef")
    assert a == b
    assert len(a) == 256


def test_eapi_params_roundtrip_and_digest():
    path = "/api/login/qrcode/unikey"
    data = {"type": 1}
    form = eapi_encrypt(path, data)

    cipher = AES.new(EAPI_KEY, AES.MODE_ECB)
    plain = unpad(
        cipher.decrypt(bytes.fromhex(form["params"])), AES.block_size
    ).decode()
    text = json.dumps(data, separators=(",", ":"))
    digest = hashlib.md5(f"nobody{path}use{text}md5forencrypt".encode()).hexdigest()
    assert plain == f"{path}-36cd479b6b5-{text}-36cd479b6b5-{digest}"


class _FakeResponse:
    status_code = 200

    def json(self):
        return {"code": 200}


class _FakeCookies:
    def get(self, name, default=""):
        return default

    def get_dict(self):
        return {}


class _FakeSession:
    def __init__(self):
        self.cookies = _FakeCookies()
        self.calls = []

    def post(self, url, data=None, params=None, headers=None, timeout=None):
        self.calls.append({"url": url, "data": data, "params": params})
        return _FakeResponse()


def test_captcha_endpoints_build_weapi_forms():
    session = _FakeSession()
    client = NeteaseLoginClient(session=session)

    client.captcha_sent("13800000000")
    client.captcha_verify("13800000000", "1234")
    client.login_cellphone_captcha("13800000000", "1234")

    urls = [c["url"] for c in session.calls]
    assert urls == [
        "https://music.163.com/weapi/sms/captcha/sent",
        "https://music.163.com/weapi/sms/captcha/verify",
        "https://music.163.com/weapi/login/cellphone",
    ]
    for call in session.calls:
        assert set(call["data"]) == {"params", "encSecKey"}
        assert len(call["data"]["encSecKey"]) == 256
