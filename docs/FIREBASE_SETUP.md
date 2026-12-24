# Firebase setup for StdCheck (sign-in and cloud copy of projects)

StdCheck has its **own** Firebase project, so its rules and its free daily allowance are not shared with any other app.

1. https://console.firebase.google.com -> Add project (Spark plan, Analytics off).
2. **Firestore Database** -> Create database (production mode; a region near you, e.g. asia-south1).
3. **Authentication** -> Sign-in method -> enable **Google**.
4. **Project settings -> Your apps -> Web app**: copy the `firebaseConfig` values into `firebase-app-config.json` (`firebase`), list the
   owners' e-mail addresses in `owners`, set `"enabled": true`, and (if Firestore's database is not "(default)") `firestoreDatabaseId`.
5. **Project settings -> Your apps -> Android app**, package `com.stdcheck.app`. Download `google-services.json` and store its base64 as the GitHub
   secret `GOOGLE_SERVICES_JSON_B64` (PowerShell: `[Convert]::ToBase64String([IO.File]::ReadAllBytes("google-services.json"))`).
6. **Project settings -> Service accounts -> Generate new private key**; paste the whole file as the GitHub secret `FIREBASE_SERVICE_ACCOUNT`.
7. Push. The workflow "Publish Firestore rules" publishes `firestore.rules`; "Android APK" builds the app. Open the finished APK run: its summary shows
   the signing SHA-1. Add it under the Android app (Project settings -> Your apps -> Add fingerprint), download `google-services.json` again, update
   the secret and run "Android APK" once more. Keep the same `DEBUG_KEYSTORE_B64` secret so the SHA-1 never changes.

Who may use the app: owners (listed in `firebase-app-config.json`) and testers (added in the app on the **Access** page).
