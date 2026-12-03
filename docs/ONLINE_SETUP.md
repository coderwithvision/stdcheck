# StdCheck online: one-time setup

StdCheck runs as a container on a free Hugging Face Space, signs you in with Google (Firebase, the same project as the Life
app), keeps every project in Firestore in small pieces, and is installed on Android as a home-screen app.
GitHub Actions tests every change and publishes it. Nothing needs your computer after this setup.

## 1. Firebase (Life app's project, about 5 minutes)

1. **Console → Authentication → Settings → Authorized domains → Add domain**: add the address of the Space (step 3), for example
   `yourname-stdcheck.hf.space`.
2. **Console → Project settings → Service accounts → Generate new private key.** A JSON file downloads. Keep it private;
   you paste it once into the Space (step 3) and then delete the download. It never goes into GitHub.
3. Nothing changes in Firestore rules. The server uses the service account, so the Life app's rules stay exactly as they are,
   and the browser cannot read StdCheck data directly. StdCheck data lives under its own `users/<your id>/projects/...` path,
   separate from the Life app's collections.

## 2. Hugging Face

1. Create a free account at huggingface.co.
2. **Settings → Access Tokens → New token → type "Write".** Copy it.
3. **New Space** → name `stdcheck`, SDK **Docker**, hardware **CPU basic (free)**, visibility **Private** (or Public; the sign-in
   protects the app either way, private also hides the page).

## 3. Space secrets (Space → Settings → Variables and secrets)

| Name | Type | Value |
|---|---|---|
| `FIREBASE_PROJECT_ID` | variable | `gen-lang-client-0779752437` |
| `ALLOWED_EMAILS` | variable | your Google e-mail address(es), comma separated |
| `SECRET_KEY` | **secret** | any long random text (for example 40 random characters) |
| `FIREBASE_SERVICE_ACCOUNT` | **secret** | the whole text of the JSON file from step 1.2 |

## 4. GitHub (repository → Settings → Secrets and variables → Actions)

* Secret `HF_TOKEN`: the token from step 2.2.
* Variable `HF_SPACE`: `your-hf-username/stdcheck`.

Then run **Actions → Tests → Run workflow** (or push any change). When the tests pass the app is published to the Space; the
first build takes a few minutes. Open `https://<your-hf-username>-stdcheck.hf.space`.

## 5. Check it

* Sign in with Google. The top bar shows your address and **Cloud save: on**.
* Open `/api/cloud?test=1` after signing in. It should say `"test": "ok"`. If not, the message says whether the key or the
  database name is wrong.
* Create a project, upload a PDF, wait a few seconds for "Cloud save" to say it is saved. Restart the Space
  (Settings → Factory reboot): the project is still there and opens normally (rebuilt from Firestore).

## Limits of the free setup

* The Space sleeps after about 48 hours without a visit; the first open then takes a minute to start. Projects are safe in Firestore.
* Free CPU makes OCR of a scanned standard slow (minutes per document). The page keeps working while it runs.
* Firestore free allowance: 1 GiB stored, 20,000 writes and 50,000 reads a day. A project of a few MB uses a few dozen writes
  per save; only changed files are written.
* Open the app at its own address (`*.hf.space`), not inside the huggingface.co frame, or the browser may block the sign-in cookie.
