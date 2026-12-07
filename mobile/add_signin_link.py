"""Adds the "stdcheck://signin" link to the Android manifest, so the phone's browser can hand a finished Google sign-in back to the app.

Run after `npx cap add android`:  python mobile/add_signin_link.py android/app/src/main/AndroidManifest.xml
Safe to run twice."""
import sys

FILTER = """
            <intent-filter>
                <action android:name="android.intent.action.VIEW" />
                <category android:name="android.intent.category.DEFAULT" />
                <category android:name="android.intent.category.BROWSABLE" />
                <data android:scheme="stdcheck" android:host="signin" />
            </intent-filter>
"""


def patch(xml):
    if 'android:scheme="stdcheck"' in xml:
        return xml
    i = xml.find("</activity>")
    if i < 0:
        raise SystemExit("no <activity> found in the manifest")
    return xml[:i].rstrip() + "\n" + FILTER + "        " + xml[i:]


if __name__ == "__main__":
    path = sys.argv[1]
    src = open(path, encoding="utf-8").read()
    open(path, "w", encoding="utf-8").write(patch(src))
    print("sign-in link added to", path)
