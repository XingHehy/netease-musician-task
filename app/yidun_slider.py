"""易盾滑块验证码的纯接口客户端（原型）。

背景：接口登录被风控返回 8821 时，服务端下发 captchaId，要求走
网易易盾验证码 SDK。本模块按 SDK 前端 JS（core 2.28.5）的真实
逻辑复现接口链路：getconf -> get（拉背景图/拼图）-> check
（提交轨迹拿 validate）。参数生成逻辑来自对 resources JS 的逆向，
2026-12-23 实测：

- ``cb`` 是关键参数：32 位随机串在固定位置塞入校验码后，再过
  SDK 自研的 aes 编码（本模块 ``yidun_aes`` 移植）。普通随机串
  会被服务端以 error 100（param check error）拒绝。
- ``fp``（window.gdxidpyhxde，watchman 采集）在拉图这步不校验，
  空值也能拉到图；但 check 阶段的环境一致性仍可能被风控评分。
- check 已能打通到服务端（error 0），但轨迹/环境参数与真实
  浏览器不一致时 result 为 false，validate 拿不到。也就是说
  “接口链路通了”不等于“能稳定过滑块”，浏览器方案仍是兜底。

validate 是登录凭据的一部分，不要写日志。
"""

from __future__ import annotations

import json
import random
import re
import string
import zlib
from dataclasses import dataclass, field

import requests

# --- SDK core 2.28.5 常量（resources JS 硬编码，版本升级需复核） ---
CORE_VERSION = "2.28.5"
LOAD_VERSION = "2.5.3"
_CB_CODE = "vfnv46"
_CB_POS = [1, 10, 12, 13, 26, 31]
_SBOX_HEX = (
    "a7be3f3933fa8c5fcf86c4b6908b569ba1e26c1a6d7cfbf60ae4b00e074a194d"
    "ac4b73e7f898541159a39d08183b76eedee3ed341e6685d2357440158394b1ff"
    "03a9004cbbb5ca7dcb7f41489a16e03dcc9c71eb3c9796685b1d01b4d56193a6"
    "e1f1a2470445c191ae49c5d82765dc82c350f263387a24a502fcbf442e2dddaa"
    "d0e936d9ea22b89275307b42518fbc3a626ba806d4ecd6d725f50cc8c72fefa4"
    "551ccd6fc9b2b7ab954f815c7264c6e51f4eaf99885a79892b1b60a0b3526e57"
    "ba5d178d370958847eb9fd28f9ce0bc023f4148a2adfe632126769057043d3bd"
    "8eda0df7872629f3809ef05310e83113216afe202c460fc23e789f77d1addb5e"
)
_SEED_KEY = "fd6a43ae25f74398b61c03c83be37449"
_ROUND_KEY = "037606da0296055c"
_B64_PRIVATE_ALPHABET = "MB.CfHUzEeJpsuGkgNwhqiSaI4Fd9L6jYKZAxn1/Vml0c5rbXRP+8tD3QTO2vWyo"
_B64_PRIVATE_PADDING = "7"
_B64_XOR_ALPHABET = "i/x1XgU0z7k8N+lCpOnPrv6\\qu2Gj9HRcwTYZ4bfSJBhaWstAeoMIEQ5mDdVFLKy"
_B64_XOR_PADDING = "3"

API_BASE = "https://c.dun.163.com"
_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
    ),
    "Referer": "https://music.163.com/",
}


# --- 字节工具（JS 里是有符号 byte，这里统一用 0-255，运算等价） ---


def _string_to_bytes(text: str) -> list[int]:
    return list(text.encode("utf-8"))


def _xors(data: list[int], key: list[int]) -> list[int]:
    return [b ^ key[i % len(key)] for i, b in enumerate(data)]


def _shifts(data: list[int], key: list[int]) -> list[int]:
    return [(b + key[i % len(key)]) & 0xFF for i, b in enumerate(data)]


def _b64_encode(data: list[int], alphabet: str, padding: str) -> str:
    out: list[str] = []
    for i in range(0, len(data), 3):
        chunk = data[i : i + 3]
        n = len(chunk)
        vals = [chunk[0] >> 2, ((chunk[0] << 4) | (chunk[1] >> 4 if n > 1 else 0)) & 0x3F]
        vals.append(((chunk[1] << 2) | (chunk[2] >> 6 if n > 2 else 0)) & 0x3F if n > 1 else -1)
        vals.append(chunk[2] & 0x3F if n > 2 else -1)
        out.extend(alphabet[v] if v >= 0 else padding for v in vals)
    return "".join(out)


def _b64_decode(text: str, alphabet: str, padding: str) -> list[int]:
    rev = {c: i for i, c in enumerate(alphabet)}
    out: list[int] = []
    buf = [c for c in text if c != padding]
    for i in range(0, len(buf), 4):
        vals = [rev[c] for c in buf[i : i + 4]]
        if len(vals) >= 2:
            out.append(((vals[0] << 2) | (vals[1] >> 4)) & 0xFF)
        if len(vals) >= 3:
            out.append((((vals[1] & 0xF) << 4) | (vals[2] >> 2)) & 0xFF)
        if len(vals) >= 4:
            out.append((((vals[2] & 0x3) << 6) | vals[3]) & 0xFF)
    return out


# --- SDK 自研 aes / xor 编码 ---


def _repeat_to_64(data: list[int]) -> list[int]:
    if not data:
        return [0] * 64
    if len(data) >= 64:
        return data[:64]
    return [data[i % len(data)] for i in range(64)]


def _sbox(data: list[int]) -> list[int]:
    table = bytes.fromhex(_SBOX_HEX)
    return [table[16 * (b >> 4 & 0xF) + (0xF & b)] for b in data]


def _round_transform(block: list[int]) -> list[int]:
    """ROUND_KEY 每 4 hex 一组：(op, arg)，op 索引下面的变换表。"""

    def identity(data, _arg):
        return data

    def xor_const(data, arg):
        return [b ^ arg for b in data]

    def shift_const(data, arg):
        return [(b + arg) & 0xFF for b in data]

    def xor_inc(data, arg):
        return [b ^ ((arg + i) & 0xFF) for i, b in enumerate(data)]

    def shift_inc(data, arg):
        return [(b + arg + i) & 0xFF for i, b in enumerate(data)]

    def xor_dec(data, arg):
        return [b ^ ((arg - i) & 0xFF) for i, b in enumerate(data)]

    def shift_dec(data, arg):
        return [(b + arg - i) & 0xFF for i, b in enumerate(data)]

    ops = [identity, xor_const, shift_const, xor_inc, shift_inc, xor_dec, shift_dec]
    for i in range(0, len(_ROUND_KEY), 4):
        op = int(_ROUND_KEY[i : i + 2], 16)
        arg = int(_ROUND_KEY[i + 2 : i + 4], 16)
        block = ops[op](block, arg & 0xFF)
    return block


def yidun_aes(text: str, rand4: list[int] | None = None) -> str:
    """SDK 的 aes 编码：随机 4 字节种子 + CRC32 + 64 字节分块变换。

    rand4 可注入便于测试；正常调用随机生成，与 JS 行为一致。
    """
    plain = _string_to_bytes(text)
    seed = rand4 if rand4 is not None else [random.randint(0, 255) for _ in range(4)]
    key = _repeat_to_64(_xors(_repeat_to_64(_string_to_bytes(_SEED_KEY)), _repeat_to_64(seed)))
    crc = zlib.crc32(bytes(plain)) & 0xFFFFFFFF
    crc_bytes = _string_to_bytes(f"{crc:08x}")
    payload = plain + crc_bytes
    pad = 64 - len(payload) % 64 - 4 if len(payload) % 64 <= 60 else 128 - len(payload) % 64 - 4
    padded = payload + [0] * pad + list(len(payload).to_bytes(4, "big"))
    out: list[int] = list(seed)
    prev = key
    for i in range(0, len(padded), 64):
        block = _xors(_round_transform(padded[i : i + 64]), key)
        block = _xors(_shifts(block, prev), prev)
        prev = _sbox(_sbox(block))
        out.extend(prev)
    return _b64_encode(out, _B64_PRIVATE_ALPHABET, _B64_PRIVATE_PADDING)


def xor_encode(key: str, text: str) -> str:
    """xorEncode(token, text)：逐字节异或后私有 base64。"""
    return _b64_encode(
        _xors(_string_to_bytes(text), _string_to_bytes(key)),
        _B64_XOR_ALPHABET,
        _B64_XOR_PADDING,
    )


def xor_decode(key: str, text: str) -> str:
    raw = _b64_decode(text, _B64_XOR_ALPHABET, _B64_XOR_PADDING)
    return bytes(_xors(raw, _string_to_bytes(key))).decode("utf-8", "replace")


def make_cb() -> str:
    """cb 参数：32 位随机串塞入校验码后 aes 编码。"""
    chars = list("".join(random.choice(string.ascii_letters + string.digits) for _ in range(32)))
    for pos, ch in zip(_CB_POS, _CB_CODE):
        chars[pos] = ch
    return yidun_aes("".join(chars))


# --- 轨迹 ---


def sample(points: list, num: int = 50) -> list:
    """SDK 的 sample：等距抽样到 num 个。"""
    if len(points) <= num:
        return points
    out, taken = [], 0
    for i, point in enumerate(points):
        if i >= taken * (len(points) - 1) / (num - 1):
            out.append(point)
            taken += 1
    return out


def unique_by_index(points: list[list], index: int = 2) -> list[list]:
    seen, out = set(), []
    for point in points:
        value = point[index]
        if value is None or value in seen:
            continue
        seen.add(value)
        out.append(point)
    return out


def build_trace(left: float, duration_ms: int = 950, steps: int = 45) -> list[list]:
    """生成一条人类式拖动轨迹：[dragX, dragY, elapsedMs, isTrusted]。

    这只是形状正确的轨迹；服务端还会结合环境指纹评分，
    轨迹像不像真人不是过校验的充分条件。
    """
    points: list[list] = []
    elapsed = 0
    for i in range(1, steps + 1):
        frac = i / steps
        x = left if i == steps else left * (1 - (1 - frac) ** 2.2)
        elapsed += max(8, int(duration_ms / steps + random.uniform(-6, 10)))
        points.append([round(x), round(random.uniform(-2, 2)), elapsed, 1])
    return points


def build_check_data(token: str, left: float, width: int, points: list[list],
                     mouse_down_counts: int = 1) -> str:
    """check 接口的 data 字段，与 SDK 组件 onMouseUp 的构造一致。"""
    trace = [xor_encode(token, ",".join(str(v) for v in point)) for point in points]
    atom = unique_by_index(points, 2)
    return json.dumps(
        {
            "d": yidun_aes(":".join(sample(trace, 50))),
            "m": "",
            "p": yidun_aes(xor_encode(token, _js_number(left / width * 100))),
            "f": yidun_aes(xor_encode(token, ",".join(",".join(str(v) for v in p) for p in atom))),
            "ext": yidun_aes(xor_encode(token, f"{mouse_down_counts},{len(trace)}")),
        },
        separators=(",", ":"),
    )


def _js_number(value: float) -> str:
    """JS Number 转字符串：整数不带小数点。"""
    if value == int(value):
        return str(int(value))
    return repr(value)


# --- 接口客户端 ---


@dataclass
class SliderChallenge:
    bg_urls: list[str]
    front_urls: list[str]
    token: str
    zone_id: str = "CN31"
    wait_time: int = 300
    raw: dict = field(default_factory=dict, repr=False)


@dataclass
class SliderResult:
    result: bool
    validate: str = ""
    error: int = 0
    raw: dict = field(default_factory=dict, repr=False)


class YidunSliderClient:
    """易盾滑块接口客户端。session 可注入便于测试。"""

    def __init__(self, captcha_id: str, session: requests.Session | None = None,
                 timeout: int = 15, width: int = 320):
        self.captcha_id = captcha_id
        self.session = session or requests.Session()
        self.timeout = timeout
        self.width = width
        self.zone_id = "CN31"

    def _get_jsonp(self, path: str, params: dict) -> dict:
        params = {**params, "callback": "__JSONP_x"}
        resp = self.session.get(f"{API_BASE}{path}", params=params,
                                headers=_HEADERS, timeout=self.timeout)
        match = re.match(r"__JSONP_x\((.*)\);?$", resp.text.strip(), re.DOTALL)
        if not match:
            raise ValueError(f"unexpected yidun response: {resp.status_code}")
        return json.loads(match.group(1))

    def _base_params(self) -> dict:
        return {
            "id": self.captcha_id,
            "version": CORE_VERSION,
            "cb": make_cb(),
            "runEnv": "10",
            "sdkVersion": "",
            "loadVersion": LOAD_VERSION,
            "iv": "4",
            "user": "",
            "referer": "https://music.163.com/",
            "zoneId": self.zone_id,
        }

    def getconf(self) -> dict:
        """拉 SDK 配置（dt/ac/ir/resources）。"""
        body = self._get_jsonp(
            "/api/v2/getconf",
            {
                "referer": "https://music.163.com/",
                "id": self.captcha_id,
                "ipv6": "false",
                "runEnv": "10",
                "iv": "4",
                "loadVersion": LOAD_VERSION,
                "zoneId": self.zone_id,
            },
        )
        data = body.get("data") or {}
        if data.get("zoneId"):
            self.zone_id = data["zoneId"]
        return data

    def fetch_challenge(self, fp: str = "") -> SliderChallenge:
        """拉滑块图。fp 拉图阶段不校验，默认空；有真实 fp 时传入。"""
        params = {
            **self._base_params(),
            "fp": fp,
            "https": "true",
            "type": "2",
            "width": str(self.width),
            "sizeType": "10",
            "dpr": "1",
            "dev": "1",
            "ipv6": "false",
            "group": "",
            "scene": "",
            "lang": "zh-CN",
        }
        body = self._get_jsonp("/api/v2/get", params)
        data = body.get("data") or {}
        if not data.get("token"):
            raise ValueError(f"yidun get failed: error={body.get('error')} msg={body.get('msg')}")
        return SliderChallenge(
            bg_urls=data.get("bg") or [],
            front_urls=data.get("front") or [],
            token=data["token"],
            zone_id=data.get("zoneId") or self.zone_id,
            wait_time=data.get("waitTime") or 300,
            raw=data,
        )

    def check(self, challenge: SliderChallenge, left: float,
              points: list[list] | None = None, bf: str = "2013") -> SliderResult:
        """提交轨迹校验。result=False 不代表位移错，也可能是环境评分。"""
        points = points if points is not None else build_trace(left)
        params = {
            **self._base_params(),
            "token": challenge.token,
            "data": build_check_data(challenge.token, left, self.width, points),
            "width": str(self.width),
            "type": "2",
            "extraData": "",
            "bf": bf,
        }
        body = self._get_jsonp("/api/v2/check", params)
        data = body.get("data") or {}
        return SliderResult(
            result=bool(data.get("result")),
            validate=data.get("validate") or "",
            error=body.get("error") or 0,
            raw=data,
        )
