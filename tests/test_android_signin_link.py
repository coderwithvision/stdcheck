import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "mobile"))
import add_signin_link as m

MANIFEST = '''<manifest><application><activity android:name=".MainActivity">
            <intent-filter><action android:name="android.intent.action.MAIN" /></intent-filter>
        </activity></application></manifest>'''


def test_link_is_added_inside_the_activity_once():
    once = m.patch(MANIFEST)
    assert 'android:scheme="stdcheck"' in once and once.index('android:scheme="stdcheck"') < once.index("</activity>")
    assert m.patch(once) == once


def test_page_hands_back_to_the_app_and_app_listens():
    here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    html = open(os.path.join(here, "templates", "index.html"), encoding="utf-8").read()
    assert "stdcheck://signin" in html and "appUrlOpen" in html and "/api/app-exchange" in html and "/api/app-code" in html
    pk = open(os.path.join(here, "package.json")).read()
    assert "@capacitor/browser" in pk and "@capacitor/app" in pk


def test_page_uses_an_existing_session_cookie_before_asking_for_google():
    here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    html = open(os.path.join(here, "templates", "index.html"), encoding="utf-8").read()
    boot = html[html.index("async function boot()"):]
    assert boot.index('fetch("/api/session")') < boot.index("firebaseAuth(cfg)") < boot.index("onAuthStateChanged")
