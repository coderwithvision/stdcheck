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

## Letting a tester in (no settings to edit)

* **You are an owner:** the addresses in `ALLOWED_EMAILS` on Render. They always work and cannot be removed from the app.
* **Add a tester:** sign in, press **Access** (top bar), type the tester's Google e-mail, press **Add**. They can sign in at once. **Remove** takes access away within about a minute.
  Only owners see the Access button. Testers are stored in Firestore (`stdcheck_access`, one small document each) and survive restarts.
* Each person has a project space of their own; testers never see your projects.
* The tester opens the same `onrender.com` address, or installs the same APK. The APK loads the on-device page (`/device`). The server shows it only to a signed-in, allowed person: an
  unsigned visitor is sent to the sign-in page and returned to `/device` after signing in. The data itself stays on the phone.
  Google does not allow its sign-in inside an app's web view, so in the APK **Sign in** opens the phone's own default browser; after you sign in
  there, press **Open the StdCheck app** (it also tries by itself) and the app continues signed in. Rebuild the APK once after this change
  (GitHub -> Actions -> Android APK -> Run workflow), because the app needs the return link and two small plugins.
* If a tester sees "Access blocked" from Google before reaching the app, the Google sign-in screen of the Firebase project is in *Testing* mode:
  Google Cloud console -> Google Auth platform -> Audience -> add the address under *Test users* (or publish the screen), once.

## Cost with more users

Nothing here costs money while you stay inside the free allowances: Render free instance (750 hours a month for the whole workspace,
512 MB memory, sleeps after 15 minutes), Firebase Spark plan (Google sign-in is free; Firestore 1 GiB, 50,000 reads and 20,000 writes a day),
and GitHub's free Actions minutes. What grows with testers is **memory** (a second person reading a large standard at the same time can
restart the 512 MB service), Firestore **storage** (each project is a few MB) and writes. Adding testers needs no payment method. The
access list adds one Firestore read a minute at most. Money starts only if you switch Render to a paid instance or Firebase to Blaze.


## Installing the APK once, and never again

The app opens the live pages, so every change to the screens, the engine or the server reaches the phone as soon as Render has redeployed:
**no new APK is needed.** A new APK is needed only when the phone's own wrapper changes (a new plugin, a permission, the icon or name).

For such a rare build to install *over* the old app, every build must be signed with the same key:

1. Make the key once (a ready one is given in the chat), and save it as a repository secret named `DEBUG_KEYSTORE_B64`
   (GitHub -> Settings -> Secrets and variables -> Actions -> New repository secret; value = the base64 text).
2. Uninstall the old app **once**, install the next build. After that each build installs as an update and keeps your sign-in and projects.

Keep the key safe: if it is lost, the next build must be installed after uninstalling the app (projects kept in the cloud come back).
Before the app goes public, replace this debug key with a proper release key.
