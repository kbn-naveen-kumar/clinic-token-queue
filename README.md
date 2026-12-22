# Clinic Token Queue (standalone hosted version)

Wait at home, come when your turn. Patient books token from home, sees live queue,
approx turn time and leave-home time based on distance (~3 mins/km) + tokens ahead
x average consultation time (default 7 mins, learned from completed visits).
Reception walk-ins/fees/absent-recall, doctor Next/Complete/Absent, WhatsApp manual
buttons, sound/voice/vibration alert on patient page. Demo queue separate; live starts empty.

**Role landing page:** `/` shows two big cards - **Login as Patient** and **Login as
Hospital**. Small Demo / Live clinic toggle on the landing page; `?mode=live` is
preserved through every role link, auth form and nav toggle (default demo).

**Accounts (signup before login):** Patient: **New patient? Sign up** with name,
mobile, optional email and password, then login with mobile + password. Booking page
prefills name/mobile/email and has Logout. Hospital: **New hospital? Sign up** with
hospital name, email-or-mobile and password, then login with that email/mobile +
password; hospital hub/Reception/Doctor show the hospital name and Logout.
`/patient`, `/track`, `/book` need a patient session; `/hospital`, `/reception`,
`/doctor` and staff POSTs (walk-in, add/edit/remove doctor, queue actions) need a
hospital session - signed-out visits redirect to the matching login page. Passwords
are stored only as salted PBKDF2-HMAC hashes; sessions are random tokens (hashed in
DB) in an HttpOnly, SameSite=Lax cookie (Secure on HTTPS), 30 days. Duplicate
mobile/email and wrong-password errors are shown clearly. Demo queue still works
after signup. Note: one browser holds one session at a time (patient or hospital).

**Multi-doctor:** patient selects doctor at booking (default list: Dr. Rao - General
Physician, Dr. Priya - Child Specialist, Dr. Kumar - Skin Specialist, Dr. Sneha - Eye
Specialist, Dr. Arjun - Dental). Each doctor has a separate queue, token numbering,
now-serving, ahead count, approx turn/leave-home and learned average. Track token is
by doctor + token. Reception list is grouped/filterable by doctor and can add a new
doctor (name + specialty) for the live clinic; live queue starts empty but the default
doctor list is present. Doctor screen selects a doctor and Next/Complete/Absent act
only on that queue. Confirmation email/WhatsApp includes a bold-label Doctor line.
Existing SQLite DBs migrate automatically (doctor_id column added, old patients go to
the first doctor).
Stdlib-only Python (no packages to install), SQLite storage.

## Run locally
```bash
python3 app.py            # http://127.0.0.1:5000  (demo)
# live clinic: http://127.0.0.1:5000/?mode=live
python3 -m pytest tests -q
```

## Automatic confirmation email (Gmail) - Naveen setup steps
Automatic mail works only after these are set on the server. Booking -> confirmation
mail goes automatically to whichever email the patient/client entered. Never put the
App Password in code or chat. Gmail SMTP is used first; Brevo/Resend remain only as
fallback if Gmail env vars are not set.

1. Turn on **2-Step Verification** for `naveen200224@gmail.com`:
   Google Account -> Security -> 2-Step Verification -> follow the steps.
2. Open https://myaccount.google.com/apppasswords (sign in as naveen200224@gmail.com).
3. Create an App Password named `Clinic Token Queue`. Google shows a 16-character
   password once - copy it and keep it safe. This is NOT your Gmail password.
4. On Render (service -> Environment -> Edit -> Add variable), set:
   - `GMAIL_USER` = `naveen200224@gmail.com`
   - `GMAIL_APP_PASSWORD` = the 16-character App Password from step 3
     (enter it there yourself, never in chat; spaces are OK, the app strips them)
   - `MAIL_FROM_NAME` = `Clinic Token Queue` (optional; this is the default)
   - Optional `STAFF_PIN` = a PIN so live Reception/Doctor pages need `?mode=live&pin=YOUR_PIN`
   Then **Save, rebuild, and deploy**.
5. Book a token with a patient email and check that inbox. Page shows
   "Confirmation mail sent" only after Gmail accepts it; otherwise it shows the
   honest Gmail SMTP error (password never shown).
6. Gmail sending limits apply (about 500 recipients/day for a normal Gmail account).
   If Gmail vars are removed, the app falls back to Brevo (`BREVO_API_KEY` +
   `MAIL_FROM_EMAIL`, verified sender) then Resend (`RESEND_API_KEY` + `MAIL_FROM`).

## PythonAnywhere deploy steps
1. Create free account at pythonanywhere.com (username becomes your site name).
2. Files tab: upload `clinic-token-queue-python.zip`, unzip in a folder e.g. `~/clinic-token-queue-python`.
3. Web tab -> Add a new web app -> Manual configuration -> Python 3.12.
4. WSGI configuration file: replace contents with the `wsgi.py` from this project
   (adjust the project path if different), and set environment variables there or in Web tab:
   `GMAIL_USER`, `GMAIL_APP_PASSWORD`, optional `MAIL_FROM_NAME`, optional `STAFF_PIN`, optional `CLINIC_DB`.
5. Reload. Open `https://YOURUSERNAME.pythonanywhere.com/?mode=live`.
6. Free sites need a monthly "Run until 1 month from today" click to stay live.
7. Keep `clinic.db` when updating code - it holds patient/token data. Back it up from Files tab.

## Honest limits
- WhatsApp is manual free button (staff taps Send). Automatic WhatsApp needs paid API.
- Vibration works on Android; iPhone uses sound + banner. Patient must tap Enable sound once
  and keep page open for voice alert "Your token is near. Please leave home now."
- Times are approximate. Distance travel estimate ~3 mins/km, patient can override travel mins.
