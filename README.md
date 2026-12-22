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

## Automatic confirmation email (Resend) - Naveen setup steps
Automatic mail works only after these are set on the server. Never put the API key in code or chat.

1. Go to https://resend.com and create a free account with your email.
2. In Resend dashboard: **API Keys -> Create API Key** (sending access). Copy it once.
3. Testing sender: Resend gives `onboarding@resend.dev` - it can send **only to your own
   Resend account email** until you verify a domain. Good for first test.
4. For sending to all patients: **Domains -> Add Domain** (your own domain), add the DNS
   records Resend shows at your domain provider, wait for Verified. Then sender can be
   e.g. `Clinic Token <tokens@yourdomain.com>`. Free plan limits apply (check Resend pricing page).
5. On hosting (PythonAnywhere: Web tab -> Environment variables, or WSGI file os.environ):
   - `RESEND_API_KEY` = the key from step 2 (enter it there yourself, never in chat)
   - `MAIL_FROM` = `Clinic Token <onboarding@resend.dev>` for test, later your verified domain sender
   - Optional `STAFF_PIN` = a PIN so live Reception/Doctor pages need `?mode=live&pin=YOUR_PIN`
6. Reload the web app, book a token with your email, check inbox. Page shows
   "Confirmation mail sent" only after Resend accepts it; otherwise it shows the honest error.

## PythonAnywhere deploy steps
1. Create free account at pythonanywhere.com (username becomes your site name).
2. Files tab: upload `clinic-token-queue-python.zip`, unzip in a folder e.g. `~/clinic-token-queue-python`.
3. Web tab -> Add a new web app -> Manual configuration -> Python 3.12.
4. WSGI configuration file: replace contents with the `wsgi.py` from this project
   (adjust the project path if different), and set environment variables there or in Web tab:
   `RESEND_API_KEY`, `MAIL_FROM`, optional `STAFF_PIN`, optional `CLINIC_DB`.
5. Reload. Open `https://YOURUSERNAME.pythonanywhere.com/?mode=live`.
6. Free sites need a monthly "Run until 1 month from today" click to stay live.
7. Keep `clinic.db` when updating code - it holds patient/token data. Back it up from Files tab.

## Honest limits
- WhatsApp is manual free button (staff taps Send). Automatic WhatsApp needs paid API.
- Vibration works on Android; iPhone uses sound + banner. Patient must tap Enable sound once
  and keep page open for voice alert "Your token is near. Please leave home now."
- Times are approximate. Distance travel estimate ~3 mins/km, patient can override travel mins.
