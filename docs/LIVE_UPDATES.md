# StdCheck as an app: no server, updates without a new APK

This is the same structure as the Life app.

* **The app is the files.** The APK contains the screens and the Python engine (`mobile/build_www.py` makes them). Everything runs on the phone:
  the engine in Pyodide, scanned pages read by Tesseract.js, projects kept in the phone's own storage. No Render service is involved.
* **Updates need no APK.** Every push to `main` runs the tests; if they pass, the workflow publishes the new files to GitHub Pages
  (`update/version.json` is the feed, `update/<version>/` holds the files and `files.json`, their checksums) and to a jsDelivr mirror.
  The installed app (`static/live/live.js`) finds the new build, downloads it into its private folder, checks every checksum and shows
  **Update ready - Restart now**.
* **A bad update cannot lock you out.** The new version runs "on trial" and is made permanent only after a few seconds. If it fails to start
  three times in a row the app forgets it and opens the version built into the APK.
* **A new APK is needed only when the native part changes** (a new Capacitor plugin, permissions, the icon, `capacitor.config.json`). The feed
  carries a fingerprint (`mobile/native_id.py`); when it differs the app says "A new version needs a fresh install" instead of installing
  something that would not work.

## One-time setup
1. The repository must be **public** (free GitHub Pages and jsDelivr need that). No secrets are in the code; keys stay in Actions secrets.
2. GitHub repo -> Settings -> Pages -> Source: **GitHub Actions**.
3. Run the **Android APK** workflow (or push) and install the new APK once. After that, updates arrive by themselves.

## Where to look
* In the app, tap the **Build NN** pill in the header: shows what is running, what happened at the last start and the last check; "Check for updates" asks now.
* The feed in a browser: `https://<owner>.github.io/stdcheck/update/version.json`.
* Tests: `node tests/live_plan.test.js` (decisions), `python -m pytest tests/test_live_bundle.py` (bundle and a full walk-through on a fake phone).
