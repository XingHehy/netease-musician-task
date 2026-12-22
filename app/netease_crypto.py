"""网易云音乐 weapi / eapi 请求参数加密。

所谓“签名验证”其实是参数加密，密钥都硬编码在官方前端 JS 里：

weapi（网页端，如 /weapi/login/cellphone、/weapi/login/qrcode/unikey）
    1. 业务参数 JSON 先用固定密钥 PRESET_KEY 做 AES-128-CBC 加密；
    2. 再用每次随机生成的 16 位密钥加密第二层，Base64 后即 params；
    3. 随机密钥逆序后用网易 RSA 公钥做无填充 RSA 运算，
       得到 256 位十六进制 encSecKey。

eapi（客户端，如 /eapi/login/qrcode/unikey）
    digest = MD5("nobody" + 路径 + "use" + 参数JSON + "md5forencrypt")
    明文 = 路径 + "-36cd479b6b5-" + 参数JSON + "-36cd479b6b5-" + digest
    用固定密钥 EAPI_KEY 做 AES-128-ECB 加密，转大写十六进制即 params。
"""

from __future__ import annotations

import base64
import hashlib
import json
import secrets
import string

from Crypto.Cipher import AES
from Crypto.Util.Padding import pad

PRESET_KEY = b"0CoJUm6Qyw8W8jud"
IV = b"0102030405060708"
EAPI_KEY = b"e82ckenh8dichen8"
BASE62 = string.ascii_letters + string.digits

# 网易前端硬编码的 RSA 公钥（1024 位，指数 0x010001）。
RSA_MODULUS = int(
    "00e0b509f6259df8642dbc35662901477df22677ec152b5ff68ace615bb7b725152b"
    "3ab17a876aea8a5aa76d2e417629ec4ee341f56135fccf695280104e0312ecbda925"
    "57c93870114af6c9d05c4f7f0c3685b7a46bee255932575cce10b424d813cfe4875d"
    "3e82047b97ddef52741d546b8e289dc6935b3ece0462db0a22b8e7",
    16,
)
RSA_EXPONENT = 0x010001


def _aes_cbc_encrypt(plaintext: bytes, key: bytes) -> bytes:
    cipher = AES.new(key, AES.MODE_CBC, IV)
    return cipher.encrypt(pad(plaintext, AES.block_size))


def _aes_ecb_encrypt(plaintext: bytes, key: bytes) -> bytes:
    cipher = AES.new(key, AES.MODE_ECB)
    return cipher.encrypt(pad(plaintext, AES.block_size))


def create_secret_key(length: int = 16) -> str:
    return "".join(secrets.choice(BASE62) for _ in range(length))


def rsa_encrypt_secret_key(secret_key: str) -> str:
    """随机密钥逆序后做无填充 RSA，返回 256 位十六进制字符串。"""
    reversed_key = secret_key[::-1].encode()
    message = int.from_bytes(reversed_key, "big")
    encrypted = pow(message, RSA_EXPONENT, RSA_MODULUS)
    return f"{encrypted:0256x}"


def weapi_encrypt(data: dict, secret_key: str | None = None) -> dict:
    """把业务参数 dict 加密成 weapi 表单字段 {params, encSecKey}。"""
    secret_key = secret_key or create_secret_key()
    text = json.dumps(data, ensure_ascii=False, separators=(",", ":")).encode()
    first = base64.b64encode(_aes_cbc_encrypt(text, PRESET_KEY))
    params = base64.b64encode(
        _aes_cbc_encrypt(first, secret_key.encode())
    ).decode()
    return {"params": params, "encSecKey": rsa_encrypt_secret_key(secret_key)}


def eapi_encrypt(url_path: str, data: dict) -> dict:
    """把业务参数 dict 加密成 eapi 表单字段 {params}。

    url_path 是参与摘要的接口路径，如 "/api/login/qrcode/unikey"，
    必须与服务端预期一致，换路径摘要就对不上。
    """
    text = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
    digest = hashlib.md5(
        f"nobody{url_path}use{text}md5forencrypt".encode()
    ).hexdigest()
    plaintext = f"{url_path}-36cd479b6b5-{text}-36cd479b6b5-{digest}".encode()
    params = _aes_ecb_encrypt(plaintext, EAPI_KEY).hex().upper()
    return {"params": params}
