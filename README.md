# Clinic Token Queue (standalone hosted version)

Wait at home, come when your turn. Patient books token from home, sees live queue,
approx turn time and leave-home time based on distance (~3 mins/km) + tokens ahead
x average consultation time (default 7 mins, learned from completed visits).
Reception walk-ins/fees/absent-recall, doctor Next/Complete/Absent, WhatsApp manual
buttons, sound/voice/vibration alert on patient page. Demo queue separate; live starts empty.
Stdlib-only Python (no packages to install), SQLite storage.

## Run locally
```bash
python3 app.py            # http://127.0.0.1:5000  (demo)
# live clinic: http://127.0.0.1:5000/?mode=live
python3 -m pytest tests -q
```

## Automatic confirmation email (Brevo) - Naveen setup steps
Automatic mail works only after these are set on the server. Never put the API key in code or chat.
Brevo is used first; Resend remains only as a fallback if Brevo env vars are not set.

1. Go to https://www.brevo.com and create a free account with your email.
2. Verify your sender email: in Brevo, **Settings -> Senders & IP -> Senders -> Add a sender**,
   enter name `Clinic Token Queue` and email `naveen200224@gmail.com`, then open the
   verification mail Brevo sends to that inbox and click the verify link. The sender must
   show as verified - after that, confirmation mail can go to any patient email.
3. Create API key: **Settings -> SMTP & API -> API Keys -> Generate a new API key**.
   Copy it once and keep it safe.
4. On Render (service -> Environment -> Edit -> Add variable), set:
   - `BREVO_API_KEY` = the key from step 3 (enter it there yourself, never in chat)
   - `MAIL_FROM_EMAIL` = `naveen200224@gmail.com` (the verified sender from step 2)
   - `MAIL_FROM_NAME` = `Clinic Token Queue` (optional; this is the default)
   - Optional `STAFF_PIN` = a PIN so live Reception/Doctor pages need `?mode=live&pin=YOUR_PIN`
   Then **Save, rebuild, and deploy**.
5. Book a token with a patient email and check that inbox. Page shows
   "Confirmation mail sent" only after Brevo accepts it (2xx); otherwise it shows the
   honest error with Brevo status and message.
6. Free plan limits apply (check Brevo pricing page). If Brevo vars are removed, the app
   falls back to Resend only if `RESEND_API_KEY` + `MAIL_FROM` are set.

## PythonAnywhere deploy steps
1. Create free account at pythonanywhere.com (username becomes your site name).
2. Files tab: upload `clinic-token-queue-python.zip`, unzip in a folder e.g. `~/clinic-token-queue-python`.
3. Web tab -> Add a new web app -> Manual configuration -> Python 3.12.
4. WSGI configuration file: replace contents with the `wsgi.py` from this project
   (adjust the project path if different), and set environment variables there or in Web tab:
   `BREVO_API_KEY`, `MAIL_FROM_EMAIL`, optional `MAIL_FROM_NAME`, optional `STAFF_PIN`, optional `CLINIC_DB`.
5. Reload. Open `https://YOURUSERNAME.pythonanywhere.com/?mode=live`.
6. Free sites need a monthly "Run until 1 month from today" click to stay live.
7. Keep `clinic.db` when updating code - it holds patient/token data. Back it up from Files tab.

## Honest limits
- WhatsApp is manual free button (staff taps Send). Automatic WhatsApp needs paid API.
- Vibration works on Android; iPhone uses sound + banner. Patient must tap Enable sound once
  and keep page open for voice alert "Your token is near. Please leave home now."
- Times are approximate. Distance travel estimate ~3 mins/km, patient can override travel mins.
