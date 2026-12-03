# StdCheck online: one-time setup

StdCheck runs as a container on **Render's free web service** (Docker, no card by Render's own documentation), signs you in with
Google (Firebase, the same project as the Life app), keeps every project in Firestore in small pieces, and installs on Android
from Chrome. GitHub Actions test every change; Render publishes it after the tests pass.

Hugging Face was the first choice but its Docker Spaces now need the paid PRO plan (checked December 2026).

## 1. Firebase (the Life app's project)

1. **Console -> Project settings -> Service accounts -> Generate new private key.** A JSON file downloads. Keep it private;
   paste it once into Render (step 3), then delete the download. It never goes into GitHub.
2. **Authentication -> Settings -> Authorized domains -> Add domain:** your Render address without `https://`, for example
   `stdcheck.onrender.com` (known after step 2, so do this last).
3. Nothing changes in Firestore rules. The server uses the service account, so the Life app's rules stay as they are, and the
   browser cannot read StdCheck data directly. StdCheck data lives under its own `users/<your id>/projects/...` path.

## 2. Render

1. Sign up at render.com with your GitHub account (no card should be asked for; if it is, stop and tell me).
2. **New + -> Web Service -> Build and deploy from a Git repository.** Allow Render to see the private repo `stdcheck`.
3. Settings: **Language: Docker**, **Branch: main**, **Instance type: Free**, **Auto-Deploy: After CI Checks Pass**.
4. Environment variables (Environment tab):

| Name | Value |
|---|---|
| `FIREBASE_PROJECT_ID` | `gen-lang-client-0779752437` |
| `ALLOWED_EMAILS` | your Google e-mail address(es), comma separated |
| `SECRET_KEY` | any long random text (for example 40 random characters) |
| `FIREBASE_SERVICE_ACCOUNT` | the whole text of the JSON file from step 1.1 |

5. **Create Web Service.** The first build takes several minutes. Open the `https://<name>.onrender.com` address when it says Live,
   then add that address in Firebase (step 1.2).

## 3. Check it

* Sign in with Google. The top bar shows your address and **Cloud save: on**.
* Open `/api/cloud?test=1` after signing in. It should say `"test": "ok"`. If not, the message says whether the key or the
  database name is wrong.
* Create a project, upload a small PDF, wait a few seconds until "Cloud save" is on again. Then in Render use
  **Manual Deploy -> Restart**: the project is still there (rebuilt from Firestore).

## Limits of the free setup (please read)

* **Memory is the real limit: 512 MB RAM and a fraction of a CPU.** Reading a text PDF of a standard used 230 to 450 MB at peak in
  my measurements (on a fast computer), so small and medium standards should work, but a long or scanned one may run out of
  memory and the service restarts. OCR of scans is slowest and heaviest; it runs one page at a time here
  (`STDCHECK_OCR_THREADS=1`). If a document keeps failing, process that one on your own computer, or move up to a paid
  instance (Standard, 2 GB, about $25 a month).
* The service sleeps after 15 minutes without a visit; the first open then takes about a minute. Projects are safe in Firestore.
* Firestore free allowance: 1 GiB stored, 20,000 writes and 50,000 reads a day. Only changed files are written.
* Open the app at its own `onrender.com` address so the sign-in cookie works.
