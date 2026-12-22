"""网易云音乐接口登录原型：二维码登录 + 短信验证码登录。

只做接口层，不碰账号存储：调用方拿到 cookie 后自行决定怎么保存
（MUSIC_U 等价于账号本身，绝不能写日志）。

注意风控：签名/加密对了不等于能登录。第三方客户端扫码确认后
可能被返回 8821，要求走网易自己的验证码 SDK；境外机房出口 IP
被拦的概率更高。浏览器登录仍应保留为兜底。
"""

from __future__ import annotations

import requests

from app.netease_crypto import eapi_encrypt, weapi_encrypt

WEB_BASE = "https://music.163.com"
EAPI_BASE = "https://interfacepc.music.163.com"

_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
    ),
    "Referer": "https://music.163.com/",
    "Content-Type": "application/x-www-form-urlencoded",
}


class NeteaseLoginClient:
    """最小接口登录客户端。session 可注入，便于测试和复用 cookie。"""

    def __init__(self, session: requests.Session | None = None, timeout: int = 15):
        self.session = session or requests.Session()
        self.timeout = timeout

    # -- 底层请求 -----------------------------------------------------

    def _post_weapi(self, path: str, data: dict) -> tuple[int, dict]:
        payload = dict(data)
        payload.setdefault("csrf_token", self._csrf_token())
        form = weapi_encrypt(payload)
        resp = self.session.post(
            f"{WEB_BASE}/weapi{path}",
            data=form,
            params={"csrf_token": payload["csrf_token"]},
            headers=_HEADERS,
            timeout=self.timeout,
        )
        return resp.status_code, _json_or_empty(resp)

    def _post_eapi(self, path: str, data: dict) -> tuple[int, dict]:
        payload = dict(data)
        payload.setdefault(
            "header",
            {
                "os": "pc",
                "appver": "3.0.18.203152",
                "osver": "Microsoft-Windows-10-Professional-build-22631-64bit",
                "deviceId": "netease-musician-task",
            },
        )
        form = eapi_encrypt(path, payload)
        resp = self.session.post(
            f"{EAPI_BASE}/eapi{path.removeprefix('/api')}",
            data=form,
            headers=_HEADERS,
            timeout=self.timeout,
        )
        return resp.status_code, _json_or_empty(resp)

    def _csrf_token(self) -> str:
        return self.session.cookies.get("__csrf", "") or ""

    def cookies(self) -> dict:
        return self.session.cookies.get_dict()

    # -- 二维码登录 ---------------------------------------------------

    def qr_unikey(self, transport: str = "weapi") -> tuple[int, dict]:
        """取二维码 unikey。成功时响应含 unikey，拼
        https://music.163.com/login?codekey=<unikey> 即扫码链接。"""
        if transport == "eapi":
            return self._post_eapi("/api/login/qrcode/unikey", {"type": 1})
        return self._post_weapi("/login/qrcode/unikey", {"type": 1})

    def qr_check(self, unikey: str, transport: str = "weapi") -> tuple[int, dict]:
        """轮询扫码状态：800 过期 / 801 等待 / 802 已扫 / 803 成功 /
        8821 风控要求验证码 SDK。803 时 cookie 里有 MUSIC_U。"""
        data = {"key": unikey, "type": 1}
        if transport == "eapi":
            return self._post_eapi("/api/login/qrcode/client/login", data)
        return self._post_weapi("/login/qrcode/client/login", data)

    # -- 短信验证码 ---------------------------------------------------

    def captcha_sent(self, phone: str, ctcode: str = "86") -> tuple[int, dict]:
        """发送短信验证码。会真实发短信，调用前必须确认手机号无误。"""
        return self._post_weapi(
            "/sms/captcha/sent", {"cellphone": phone, "ctcode": ctcode}
        )

    def captcha_verify(
        self, phone: str, captcha: str, ctcode: str = "86"
    ) -> tuple[int, dict]:
        return self._post_weapi(
            "/sms/captcha/verify",
            {"cellphone": phone, "ctcode": ctcode, "captcha": captcha},
        )

    def login_cellphone_captcha(
        self, phone: str, captcha: str, countrycode: str = "86"
    ) -> tuple[int, dict]:
        """手机号 + 短信验证码登录。成功时 cookie 里有 MUSIC_U。"""
        return self._post_weapi(
            "/login/cellphone",
            {
                "phone": phone,
                "captcha": captcha,
                "countrycode": countrycode,
                "rememberLogin": True,
            },
        )


def _json_or_empty(resp: requests.Response) -> dict:
    try:
        data = resp.json()
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {"data": data}
