"""Sign-in: Firebase ID tokens are checked, only allowed e-mail addresses get a session cookie, everything else is closed."""
import time

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa

from stdcheck import auth

PROJECT = "demo-project"
KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
OTHER = rsa.generate_private_key(public_exponent=65537, key_size=2048)


def token(email="me@example.com", verified=True, key=KEY, **over):
    now = int(time.time())
    claims = {"iss": f"https://securetoken.google.com/{PROJECT}", "aud": PROJECT, "sub": "uid-1", "iat": now, "exp": now + 3600,
              "email": email, "email_verified": verified}
    claims.update(over)
    return jwt.encode({k: v for k, v in claims.items() if v is not None}, key, algorithm="RS256", headers={"kid": "k1"})


@pytest.fixture
def on(monkeypatch):
    monkeypatch.setenv("FIREBASE_PROJECT_ID", PROJECT)
    monkeypatch.setenv("ALLOWED_EMAILS", "Me@Example.com, other@example.com")
    monkeypatch.setenv("SECRET_KEY", "test-secret")
    monkeypatch.setattr(auth, "_key_for", lambda kid: KEY.public_key())


def test_good_token(on):
    assert auth.verify_id_token(token()) == {"uid": "uid-1", "email": "me@example.com"}


@pytest.mark.parametrize("bad", [
    dict(email="stranger@example.com"),            # not on the allow-list
    dict(verified=False),                          # unverified e-mail
    dict(aud="another-project"),                   # token for another Firebase project
    dict(iss="https://securetoken.google.com/x"),  # wrong issuer
    dict(exp=int(time.time()) - 3600, iat=int(time.time()) - 7200),   # expired
    dict(key=OTHER),                               # signed with a different key
    dict(email=None),                              # no e-mail at all
])
def test_bad_tokens_are_refused(on, bad):
    with pytest.raises(auth.AuthError):
        auth.verify_id_token(token(**bad))


def test_garbage_and_unsigned_tokens(on):
    for t in ("", "abc", jwt.encode({"sub": "x"}, key=None, algorithm="none")):
        with pytest.raises(auth.AuthError):
            auth.verify_id_token(t)


def test_nobody_is_allowed_when_the_list_is_empty(on, monkeypatch):
    monkeypatch.setenv("ALLOWED_EMAILS", "")
    with pytest.raises(auth.AuthError):
        auth.verify_id_token(token())


def client():
    import app as appmod
    return appmod.app.test_client()


def test_api_is_closed_until_signed_in(on):
    c = client()
    r = c.get("/api/projects")
    assert r.status_code == 401 and r.get_json()["auth"] is True
    assert c.get("/").status_code == 200                       # the page itself loads (it shows the sign-in box)
    assert c.get("/api/version").status_code == 200
    cfg = c.get("/api/config").get_json()
    assert cfg["auth"] is True and cfg["firebase"]["projectId"]


def test_session_cookie_opens_the_api_and_signing_out_closes_it(on):
    c = client()
    assert c.post("/api/session", json={"token": "junk"}).status_code == 401
    assert c.post("/api/session", json={"token": token(email="stranger@example.com")}).status_code == 401
    r = c.post("/api/session", json={"token": token()}, headers={"X-Forwarded-Proto": "https"})
    assert r.status_code == 200
    cookie = r.headers["Set-Cookie"]
    assert "HttpOnly" in cookie and "Secure" in cookie and "SameSite=Lax" in cookie
    assert c.get("/api/projects").status_code == 200
    assert c.get("/api/session").get_json()["user"]["email"] == "me@example.com"
    c.delete("/api/session")
    assert c.get("/api/projects").status_code == 401


def test_forged_or_revoked_cookie_is_refused(on, monkeypatch):
    c = client()
    c.post("/api/session", json={"token": token()})
    monkeypatch.setenv("ALLOWED_EMAILS", "other@example.com")  # address removed from the allow-list
    assert c.get("/api/projects").status_code == 401
    c2 = client()
    c2.set_cookie(auth.COOKIE, "forged.value.here")
    assert c2.get("/api/projects").status_code == 401


def test_open_mode_for_local_use(monkeypatch):
    monkeypatch.delenv("FIREBASE_PROJECT_ID", raising=False)
    c = client()
    assert c.get("/api/config").get_json() == {"auth": False}
    assert c.get("/api/projects").status_code == 200


def test_on_device_page_and_engine_need_sign_in(on):
    c = client()
    r = c.get("/device")
    assert r.status_code == 302 and r.headers["Location"].endswith("/?next=device")
    assert c.get("/device/engine.zip").status_code == 401
    c.post("/api/session", json={"token": token()})
    assert c.get("/device").status_code == 200 and c.get("/device/engine.zip").status_code == 200


# ---- the installed app signs in through the phone's browser -------------------------------------------------------------
def test_app_handoff_code_works_once_with_the_right_verifier(on):
    b = client()
    b.post("/api/session", json={"token": token()})
    verifier = "v" * 43
    code = b.post("/api/app-code", json={"challenge": auth.challenge_of(verifier)}).get_json()["code"]
    app_c = client()                                           # the installed app: no cookie yet
    assert app_c.get("/api/projects").status_code == 401
    assert client().post("/api/app-exchange", json={"code": code, "verifier": "w" * 43}).status_code == 401      # another app with the code only
    r = app_c.post("/api/app-exchange", json={"code": code, "verifier": verifier}, headers={"X-Forwarded-Proto": "https"})
    assert r.status_code == 200 and "HttpOnly" in r.headers["Set-Cookie"]
    assert app_c.get("/api/projects").status_code == 200
    assert client().post("/api/app-exchange", json={"code": code, "verifier": verifier}).status_code == 401      # a code works once


def test_app_code_needs_a_signed_in_browser_and_expires(on, monkeypatch):
    assert client().post("/api/app-code", json={"challenge": "x" * 43}).status_code == 401
    b = client(); b.post("/api/session", json={"token": token()})
    assert b.post("/api/app-code", json={"challenge": "short"}).status_code == 400
    code = b.post("/api/app-code", json={"challenge": auth.challenge_of("v" * 43)}).get_json()["code"]
    monkeypatch.setattr(auth, "APP_CODE_SECONDS", -1)
    assert client().post("/api/app-exchange", json={"code": code, "verifier": "v" * 43}).status_code == 401


def test_a_removed_address_cannot_redeem_a_code(on, monkeypatch):
    b = client(); b.post("/api/session", json={"token": token()})
    code = b.post("/api/app-code", json={"challenge": auth.challenge_of("v" * 43)}).get_json()["code"]
    monkeypatch.setenv("ALLOWED_EMAILS", "other@example.com")
    assert client().post("/api/app-exchange", json={"code": code, "verifier": "v" * 43}).status_code == 401
