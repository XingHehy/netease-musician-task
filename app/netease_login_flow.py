"""接口登录流程状态机：二维码生成/刷新/过期、短信验证码、风控分类。

与传输层（netease_login.NeteaseLoginClient）解耦：这里只管流程，
client 可注入假对象做单元测试。真实扫码/收短信由调用方驱动。
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from enum import Enum


class QrState(Enum):
    WAITING = "waiting"  # 801 等待扫码
    SCANNED = "scanned"  # 802 已扫码待确认
    CONFIRMED = "confirmed"  # 803 登录成功
    EXPIRED = "expired"  # 800 二维码过期
    RISK_CAPTCHA = "risk_captcha"  # 8821 风控要求验证码 SDK
    FAILED = "failed"


def classify_qr_check(body: dict) -> QrState:
    code = body.get("code")
    return {
        800: QrState.EXPIRED,
        801: QrState.WAITING,
        802: QrState.SCANNED,
        803: QrState.CONFIRMED,
        8821: QrState.RISK_CAPTCHA,
    }.get(code, QrState.FAILED)


@dataclass
class QrLoginFlow:
    """二维码登录：生成 -> 轮询 -> 过期自动刷新（有上限）。

    实测（2026-12-23 凌晨，eapi 通道）：unikey 生成即返回 801；
    刷新生成新 key（实测旧 key 当时仍返回 801，未立即作废）；
    未扫码约 312 秒后返回 800 过期（2026-12-23 实测）。
    """

    client: object
    transport: str = "eapi"
    max_refresh: int = 5
    unikey: str = ""
    refresh_count: int = 0
    state: QrState = QrState.WAITING
    history: list = field(default_factory=list)

    @property
    def qr_url(self) -> str:
        return f"https://music.163.com/login?codekey={self.unikey}"

    def generate(self) -> str:
        """生成（或刷新）二维码，返回扫码链接。"""
        _, body = self.client.qr_unikey(self.transport)
        unikey = body.get("unikey") or (body.get("data") or {}).get("unikey")
        if not unikey:
            self.state = QrState.FAILED
            raise RuntimeError(f"未拿到 unikey，响应 code={body.get('code')}")
        if self.unikey:
            self.refresh_count += 1
        self.unikey = unikey
        self.state = QrState.WAITING
        self.history.append(("generate", self.refresh_count))
        return self.qr_url

    def poll_once(self) -> QrState:
        """轮询一次；过期且未超刷新上限时自动刷新并继续等待。"""
        if not self.unikey:
            self.generate()
        _, body = self.client.qr_check(self.unikey, self.transport)
        self.state = classify_qr_check(body)
        self.history.append(("poll", self.state.value))
        if self.state is QrState.EXPIRED and self.refresh_count < self.max_refresh:
            self.generate()
            self.state = QrState.WAITING
        return self.state


class SmsState(Enum):
    IDLE = "idle"
    SENT = "sent"
    VERIFIED = "verified"
    LOGGED_IN = "logged_in"
    RISK_CAPTCHA = "risk_captcha"
    FAILED = "failed"


@dataclass
class SmsLoginFlow:
    """短信验证码登录：发码（带冷却）-> 校验 -> 登录。

    发码会真实发短信；冷却内重复发码直接拒绝，避免骚扰和风控。
    登录被风控（8821 等）时返回 RISK_CAPTCHA，上层应降级到
    浏览器登录（已有易盾滑块处理）或二维码登录，不要硬重试。
    """

    client: object
    phone: str
    ctcode: str = "86"
    cooldown_seconds: int = 60
    state: SmsState = SmsState.IDLE
    last_sent_at: float = 0.0

    def send(self, now: float | None = None) -> SmsState:
        now = time.time() if now is None else now
        if now - self.last_sent_at < self.cooldown_seconds:
            raise RuntimeError("验证码发送冷却中，请稍后再试")
        _, body = self.client.captcha_sent(self.phone, self.ctcode)
        if body.get("code") == 200:
            self.last_sent_at = now
            self.state = SmsState.SENT
        elif body.get("code") == 8821:
            self.state = SmsState.RISK_CAPTCHA
        else:
            self.state = SmsState.FAILED
        return self.state

    def verify_and_login(self, captcha: str) -> SmsState:
        _, body = self.client.captcha_verify(self.phone, captcha, self.ctcode)
        if body.get("code") != 200:
            self.state = (
                SmsState.RISK_CAPTCHA
                if body.get("code") == 8821
                else SmsState.FAILED
            )
            return self.state
        self.state = SmsState.VERIFIED
        _, body = self.client.login_cellphone_captcha(
            self.phone, captcha, self.ctcode
        )
        if body.get("code") == 200:
            self.state = SmsState.LOGGED_IN
        elif body.get("code") == 8821:
            self.state = SmsState.RISK_CAPTCHA
        else:
            self.state = SmsState.FAILED
        return self.state
