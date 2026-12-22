from app.scheduler import _parse_hhmm


def test_parse_valid():
    assert _parse_hhmm("09:30") == (9, 30)
    assert _parse_hhmm("23:05") == (23, 5)


def test_parse_invalid_falls_back_to_default():
    assert _parse_hhmm("") == (9, 30)
    assert _parse_hhmm("not-a-time") == (9, 30)
    assert _parse_hhmm(None, "08:15") == (8, 15)
