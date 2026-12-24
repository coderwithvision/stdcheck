"""A short fingerprint of everything that lives in the native part of the app (Capacitor plugins, its settings, the icon).

A live update (new screens and engine only) may be installed on an app only if the fingerprints match; if they differ, one new APK has
to be installed first. Modelled on the Life app's scripts/native-id.mjs.
"""
import hashlib
import json
import os

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FILES = ("capacitor.config.json", "mobile/make_icons.py", "mobile/patch_native.py")


def native_id(root=ROOT):
    h = hashlib.sha1()
    pkg = json.load(open(os.path.join(root, "package.json"), encoding="utf-8"))
    deps = {**pkg.get("dependencies", {}), **pkg.get("devDependencies", {})}
    # Only the plugin names matter: a patch update of a plugin does not change what the shell can do.
    h.update(",".join(sorted(n for n in deps if n.startswith("@capacitor") or n.startswith("@capgo"))).encode())
    for f in FILES:
        p = os.path.join(root, f)
        if os.path.exists(p):
            h.update(open(p, "rb").read())
    return h.hexdigest()[:10]


if __name__ == "__main__":
    print(native_id())
