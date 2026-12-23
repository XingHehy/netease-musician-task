"""易盾滑块接口原型测试：编码向量来自 SDK JS 实测对照。"""

import json

from app.yidun_slider import (
    YidunSliderClient,
    build_check_data,
    build_trace,
    make_cb,
    sample,
    unique_by_index,
    xor_decode,
    xor_encode,
    yidun_aes,
)


def test_aes_matches_sdk_js_vector():
    # 固定随机种子时与 core 2.28.5 JS 输出逐字节一致（2026-12-23 对照）
    assert (
        yidun_aes("0123456789abcdef0123456789abcdef", rand4=[1, 2, 3, 4])
        == "MgECBEROGBMQw.k6rKNu9ulCPorhO4jl0WAdxeAAel63nkP4yfujNv5ragoZef9yH9N3PCFzov4rzul1zpiXzBX6W397"
    )


def test_xor_encode_matches_sdk_js_vector():
    assert xor_encode("tok123", "12,3,456,1") == "OvE0iwm0pv40ii33"
    assert xor_decode("tok123", "OvE0iwm0pv40ii33") == "12,3,456,1"


def test_cb_shape():
    cb = make_cb()
    assert len(cb) == 92


def test_sample_and_unique():
    assert sample(list(range(10)), 50) == list(range(10))
    sampled = sample(list(range(100)), 50)
    assert len(sampled) == 50 and sampled[0] == 0
    assert unique_by_index([[1, 2, 3], [4, 5, 3], [6, 7, 8]], 2) == [[1, 2, 3], [6, 7, 8]]


def test_build_trace_ends_at_left():
    points = build_trace(180)
    assert points[-1][0] == 180
    assert all(len(p) == 4 and p[3] == 1 for p in points)
    assert points[-1][2] > points[0][2]


def test_build_check_data_keys():
    data = json.loads(build_check_data("token123", 180, 320, build_trace(180)))
    assert set(data) == {"d", "m", "p", "f", "ext"}
    assert data["m"] == ""


class _FakeResponse:
    def __init__(self, payload):
        self.text = f"__JSONP_x({json.dumps(payload)});"
        self.status_code = 200


class _FakeSession:
    def __init__(self):
        self.calls = []

    def get(self, url, params=None, headers=None, timeout=None):
        self.calls.append((url, params))
        if url.endswith("/getconf"):
            return _FakeResponse({"error": 0, "data": {"zoneId": "CN31", "dt": "x"}})
        if url.endswith("/get"):
            return _FakeResponse(
                {
                    "error": 0,
                    "data": {
                        "bg": ["https://example.com/bg.jpg"],
                        "front": ["https://example.com/front.png"],
                        "token": "tok",
                        "zoneId": "CN31",
                        "waitTime": 300,
                    },
                }
            )
        if url.endswith("/check"):
            return _FakeResponse(
                {"error": 0, "data": {"result": True, "validate": "v", "zoneId": "CN31"}}
            )
        raise AssertionError(url)


def test_client_flow_with_fake_session():
    session = _FakeSession()
    client = YidunSliderClient("captcha-id", session=session)
    assert client.getconf()["zoneId"] == "CN31"
    challenge = client.fetch_challenge()
    assert challenge.token == "tok"
    # 拉图请求必须带 cb（缺了服务端 error 100）
    get_params = session.calls[1][1]
    assert get_params["cb"] and get_params["type"] == "2"
    result = client.check(challenge, 180)
    assert result.result is True and result.validate == "v"
    check_params = session.calls[2][1]
    assert check_params["token"] == "tok" and check_params["data"]
