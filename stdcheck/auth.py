"""Sign-in for the online version (Firebase Authentication, same pattern as the "Life" app).

The page signs the user in with Google through Firebase and sends the Firebase ID token to ``POST /api/session``.
The server checks the token (signature, audience, issuer, expiry, verified e-mail, allow-list) and answers with a signed
HttpOnly cookie.  The cookie then covers every request, including downloads and images, which cannot carry headers.

Switched on by setting ``FIREBASE_PROJECT_ID``.  Without it the app runs open, exactly as on your own computer.

Environment
  FIREBASE_PROJECT_ID   Firebase project id; turns sign-in on
  ALLOWED_EMAILS        comma separated e-mail addresses of the OWNERS: always allowed, and the only people who can add testers
                        (required when sign-in is on).  Testers are added inside the app (Access page), see stdcheck/access.py
  SECRET_KEY            long random text that signs the cookie (set it, or everybody is signed out on every restart)
  FIREBASE_WEB_CONFIG   JSON of the Firebase *web* config (public identifiers); default: firebase-web-config.json
  SESSION_HOURS         how long a sign-in lasts (default 12)
"""
import base64
import hashlib
import json
import os
import secrets
import threading
import time

import jwt
from cryptography import x509
from itsdangerous import BadSignature, URLSafeTimedSerializer

from stdcheck import access

CERT_URL = "https://www.googleapis.com/robot/v1/metadata/x509/securetoken@system.gserviceaccount.com"
COOKIE = "stdcheck_session"
HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

_keys = {"at": 0.0, "ttl": 0, "by_kid": {}}
_lock = threading.Lock()
_fallback_secret = secrets.token_hex(32)


class AuthError(Exception):
    pass


def project_id():
    return os.environ.get("FIREBASE_PROJECT_ID", "").strip()


def enabled():
    return bool(project_id())


def allowed_emails():
    return {e.strip().lower() for e in os.environ.get("ALLOWED_EMAILS", "").split(",") if e.strip()}


def session_seconds():
    try:
        return int(float(os.environ.get("SESSION_HOURS", "12")) * 3600)
    except ValueError:
        return 12 * 3600


def web_config():
    """Public Firebase web config the page needs to start sign-in."""
    raw = os.environ.get("FIREBASE_WEB_CONFIG", "").strip()
    if raw:
        return json.loads(raw)
    p = os.path.join(HERE, "firebase-web-config.json")
    if os.path.exists(p):
        with open(p, encoding="utf-8") as f:
            return json.load(f)
    return {}


# ---- Google's signing keys ------------------------------------------------------------------------------------------
def _download_keys():
    import requests
    r = requests.get(CERT_URL, timeout=10)
    r.raise_for_status()
    ttl = 3600
    for part in r.headers.get("Cache-Control", "").split(","):
        part = part.strip()
        if part.startswith("max-age="):
            try:
                ttl = int(part[8:])
            except ValueError:
                pass
    keys = {kid: x509.load_pem_x509_certificate(pem.encode()).public_key() for kid, pem in r.json().items()}
    return keys, ttl


def _key_for(kid):
    """Public key for a token's key id (cached; refreshed when a new id shows up or the cache is old)."""
    with _lock:
        fresh = time.time() - _keys["at"] < _keys["ttl"]
        if kid in _keys["by_kid"] and fresh:
            return _keys["by_kid"][kid]
        if not fresh or kid not in _keys["by_kid"]:
            if time.time() - _keys["at"] > 30:            # do not hammer Google for ids that do not exist
                _keys["by_kid"], _keys["ttl"] = _download_keys()
                _keys["at"] = time.time()
        if kid not in _keys["by_kid"]:
            raise AuthError("The sign-in key is unknown. Sign in again.")
        return _keys["by_kid"][kid]


# ---- checking an ID token -------------------------------------------------------------------------------------------
def verify_id_token(token):
    """Return {"uid", "email"} for a valid Firebase ID token of an allowed user; raise AuthError otherwise."""
    pid = project_id()
    if not pid:
        raise AuthError("Sign-in is not configured on this server.")
    try:
        header = jwt.get_unverified_header(token)
        if header.get("alg") != "RS256" or not header.get("kid"):
            raise AuthError("This sign-in token is not valid.")
        claims = jwt.decode(token, _key_for(header["kid"]), algorithms=["RS256"], audience=pid,
                            issuer=f"https://securetoken.google.com/{pid}",
                            options={"require": ["exp", "iat", "aud", "iss", "sub"]}, leeway=10)
    except AuthError:
        raise
    except jwt.ExpiredSignatureError:
        raise AuthError("The sign-in has expired. Sign in again.")
    except jwt.PyJWTError:
        raise AuthError("This sign-in token is not valid.")
    except Exception as e:                       # network trouble while fetching Google's keys
        raise AuthError(f"Could not check the sign-in ({e.__class__.__name__}). Try again.")
    uid, email = claims.get("sub", ""), (claims.get("email") or "").lower()
    if not uid or not email or claims.get("email_verified") is not True:
        raise AuthError("Sign in with a Google account whose e-mail address is verified.")
    if not access.is_allowed(email):
        raise AuthError("This Google account is not allowed to use this app. Ask the owner to add your e-mail address.")
    return {"uid": uid, "email": email}


# ---- the cookie -----------------------------------------------------------------------------------------------------
def _serializer():
    return URLSafeTimedSerializer(os.environ.get("SECRET_KEY") or _fallback_secret, salt="stdcheck-session")


def make_cookie(user):
    return _serializer().dumps({"uid": user["uid"], "email": user["email"]})


def read_cookie(value):
    """User dict from a cookie value, or None.  The allow-list is checked again so removing an address takes effect."""
    if not value:
        return None
    try:
        d = _serializer().loads(value, max_age=session_seconds())
    except BadSignature:
        return None
    if not access.is_allowed(d.get("email", "")):
        return None
    return {"uid": d["uid"], "email": d["email"]}


# ---- hand-off from the phone's browser to the installed app --------------------------------------------------------------
# Google refuses to show its sign-in inside an app's web view, so the app opens the sign-in page in the phone's own browser.
# After signing in there, the browser gets a short-lived one-time code and returns to the app with it.  The app made a random
# secret ("verifier") before leaving and sends it back with the code, so a code picked up by another app is useless.
APP_CODE_SECONDS = 120
_used_codes = {}


def _code_serializer():
    return URLSafeTimedSerializer(os.environ.get("SECRET_KEY") or _fallback_secret, salt="stdcheck-app-code")


def challenge_of(verifier):
    return base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")


def make_app_code(user, challenge):
    if not isinstance(challenge, str) or not 20 <= len(challenge) <= 64:
        raise AuthError("The app did not send a valid sign-in request. Start again from the app.")
    return _code_serializer().dumps({"uid": user["uid"], "email": user["email"], "c": challenge})


def redeem_app_code(code, verifier):
    """The user a one-time code was made for, if the app's verifier matches; each code works once, for two minutes."""
    try:
        d = _code_serializer().loads(code or "", max_age=APP_CODE_SECONDS)
    except BadSignature:
        raise AuthError("This sign-in link has expired. Start again from the app.")
    now = time.time()
    for k in [k for k, t in _used_codes.items() if now - t > 2 * APP_CODE_SECONDS]:
        _used_codes.pop(k, None)
    if code in _used_codes:
        raise AuthError("This sign-in link was already used. Start again from the app.")
    if not isinstance(verifier, str) or not secrets.compare_digest(challenge_of(verifier), d.get("c", "")):
        raise AuthError("This sign-in link was not made for this app. Start again from the app.")
    if not access.is_allowed(d.get("email", "")):
        raise AuthError("This Google account is not allowed to use this app. Ask the owner to add your e-mail address.")
    _used_codes[code] = now
    return {"uid": d["uid"], "email": d["email"]}
