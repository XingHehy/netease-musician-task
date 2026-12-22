from app import web_auth


def test_hash_verify_roundtrip():
    encoded = web_auth._hash_password("correct horse")
    assert encoded.startswith("pbkdf2_sha256$")
    assert web_auth._verify_hash("correct horse", encoded)
    assert not web_auth._verify_hash("wrong", encoded)


def test_verify_rejects_malformed():
    assert not web_auth._verify_hash("x", "")
    assert not web_auth._verify_hash("x", "not-a-hash")
    assert not web_auth._verify_hash("x", "md5$1$zz$yy")


def test_hash_uses_random_salt():
    assert web_auth._hash_password("same") != web_auth._hash_password("same")


def test_session_lifecycle():
    token = web_auth.create_session(must_change_password=False)
    session = web_auth.get_session(token)
    assert session is not None
    assert session.must_change_password is False
    web_auth.delete_session(token)
    assert web_auth.get_session(token) is None
    assert web_auth.get_session("no-such-token") is None
    assert web_auth.get_session(None) is None
