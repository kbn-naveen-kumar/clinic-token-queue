# Clinic Token Queue (standalone hosted version)

Wait at home, come when your turn. Patient books token from home, sees live queue,
approx turn time and leave-home time based on distance (~3 mins/km) + tokens ahead
x average consultation time (default 7 mins, learned from completed visits).
Reception walk-ins/fees/absent-recall, doctor Next/Complete/Absent, WhatsApp manual
buttons, sound/voice/vibration alert on patient page. Demo queue separate; live starts empty.

**Doctor lock + QR fix + Hospital Home + Appointments + History (23 Dec 2026, local, not deployed):**
Doctor page first asks **🩺 Who are you? — I am Dr …**. Selecting a doctor locks
that hospital session to only that doctor: no other doctor chips/names/patients,
and Next / Complete only / Absent-Skip / patient History are server-enforced for
the locked doctor only (a crafted `doctor_id` for another doctor is refused).
Changing doctor needs **🔓 Change doctor / unlock** with the hospital password;
wrong password keeps the lock. URL `doctor_id` never switches doctor by itself,
and no Next is possible before selecting. While locked, Reception / Appointments /
History / hospital admin / poster show a locked notice (no all-doctor leak);
unlock to return to admin. Reception/hospital admin in an unlocked session still
see all doctors. Demo works the same with a clearly labelled DEMO sample queue,
unlocked with the logged-in hospital password. Hospital nav is
**🏥 Hospital Home / 🗓 Appointments / Reception / Doctor / 📅 History / Demo-Live**
(3×2 grid on phone); Hospital Home stays on the hospital hub, never the patient
page (patient Home is separate). **Appointments** (`/appointments`) lists today's
booked appointments — token, patient, doctor, booked time + approx turn, status,
mobile — with doctor/status filters, separate from the Reception queue; a patient
booking from home appears there immediately. **History** (`/history`) has
**Yesterday / Today / custom date** picker, total appointments that day plus
Done / Waiting / Serving / Cancelled / Absent counts, and lists all that day's
appointments (doctor, patient, token, status, mobile), own hospital only.
**QR fix:** segno `svg_inline` has no `viewBox`, so CSS sizing cropped the QR
(right/bottom finder patterns cut off — scanner could not read it). `qr_svg` now
adds `viewBox` + `preserveAspectRatio`, error correction **H**, black on white,
4-module quiet zone, large white padding (20px reception/hub at
`min(320px,78vw)`, 24px poster at `min(420px,82vw)`, 130mm print), crispEdges.
Patient link is always absolute `https://clinic-token-queue.onrender.com/h/<slug>`
(onrender host forces https; never relative). Decode-verified with zxing-cpp from
390px screenshots: reception and poster QR both decode to exactly that URL, and
`/h/<slug>` opens the patient page with that hospital auto-shown.

**Reports / Previous History + Cancel Token + Kannada/English (23 Dec 2026):**
patient page has a **📄 Reports** section (linked from Profile **My Reports**
and the Appointments/doctor-queue area; bottom navigation stays Home /
My Tokens / Appointments / Profile). **Patient side shows only report cards,
View / Download only - no upload fields at all.** Cards are grouped as
**Previous History: 📄 Reports / 💊 Prescriptions / 🗓 Previous Visits**
(token history for the same mobile, same hospital/mode only). Reports show
for the booked token mobile; if mobile is not known, a collapsed
**Show My Reports** asks mobile number only. **Hospital uploads reports:**
the hospital hub and Reception (hospital login protected) have an
**Upload Patient Report** form - patient name, 10-digit mobile, report type
select (**Blood Test / X-Ray / Scan / Prescription / Other**), report date
and photo/PDF file, max **5 MB**, JPG/PNG/WebP/PDF only (file signature
checked), stored on the server under a safe random filename (`uploads/`
folder, or `CLINIC_UPLOADS` env). Upload/delete without hospital login is
refused, and a hospital can only upload/delete for itself. Reception and
Doctor patient rows have a **History** button showing that mobile's
reports/prescriptions/previous visits in the same hospital only. Demo shows
sample reports/prescription/visit (SAMPLE badge) when the patient has none.
Sample Blood Test / X-Ray / Prescription cards are tappable (whole card, plus
visible View / Download buttons) and open a clearly marked SAMPLE dummy
preview: blood values table, dummy chest X-ray image with findings, and dummy
prescription medicines. View opens a generated sample PDF; Download saves it.
Real report cards are also whole-card tappable to open the uploaded file.
Note patient access is by mobile number, not OTP/login, so it suits
demo/small-clinic use, not sensitive records. On Render free tier uploaded
files reset on restart/redeploy like the database.
**Cancel Token:** booked patient can cancel from the token pass and from
**My Tokens** (confirm dialog, English + Kannada); returning patients can use
the manual Cancel Token form (doctor + token + same mobile). Cancelling a
waiting token removes it from the queue at once (waiting count/estimates
update, token number is not reused); cancelling the serving token calls the
next waiting patient. Done/absent/cancelled tokens cannot be cancelled, and a
wrong mobile number cannot cancel someone else's token.
**Language toggle - everything Kannada (23 Dec 2026):** **English | ಕನ್ನಡ**
buttons on the patient dashboard translate the **whole patient side, all
four tabs** - header/nav/Hospital Login, Now Serving/Live/Waiting/Next Token,
Select Doctor + specialties (General Physician = ಸಾಮಾನ್ಯ ವೈದ್ಯರು, Child/Skin/
Eye Specialist, Dental) + Available/Busy/On Leave, Quick Book labels,
placeholders and validation, Allow my location + exact-location card +
manual distance, book estimate/leave-home time, My Tokens token pass
(distance/travel/sound/vibration), Track/Cancel forms and doctor select
options, Doctor queue Now/Waiting pills, Profile Name/Mobile/Email/Hospital,
Not given / Book a token first, the no-login sentence, My Reports,
Previous History Reports/Prescriptions/Previous Visits, empty states,
sample/real report cards (View/Download/SAMPLE/PDF/Photo/KB, report types),
sample dummy report previews, statuses (waiting/serving/done/absent/
cancelled), server messages (booked/cancelled/mail sent/errors), AM/PM,
sound state and Kannada voice alert, and bottom navigation. Patient/doctor/
hospital names, numbers, email and custom specialty text entered by a
hospital stay as entered. Pressing **English** restores everything, and the
choice is remembered on the phone (`clinicLang` in localStorage), including
after booking/reload.

**Doctor Available / On Leave Today (23 Dec 2026):** Reception shows each
doctor with a green **🟢 Available** / red **🔴 On Leave Today** pill and a
one-tap toggle (**Mark On Leave Today** / **Mark Available**, hospital login
only, own hospital only). Leave is stored as today's date, so the doctor is
automatically Available again tomorrow. All doctors are Available by
default (demo included). Patient doctor cards show Available (green dot) /
On Leave (red dot, dimmed, radio disabled — cannot select or book; server
also rejects home and walk-in booking for a leave doctor with "…is on leave
today. Please select another doctor."). The default selected doctor skips
leave doctors, the Book button is disabled if a leave doctor is opened
directly, and the Doctor queue board + Now Serving line show each doctor's
status. Kannada: On Leave = ಇಂದು ರಜೆ.

**Black + Lime Modern theme + bottom navigation (23 Dec 2026):** full site
dark black/charcoal cards, lime accent, white text, lime Book button with black
text, soft 3D kept. Patient dashboard like Naveen's sample: lime logo, hospital
pill, **NOW SERVING LIVE** big Token card with circular token graphic, Waiting +
Next Token cards, **Select Doctor** horizontal cards with illustrated sample
doctor avatars (inline SVG male/female, no real photos; Dr. Priya/Sneha female,
others male) and Available/Busy dot, Quick Book name/mobile/email, Allow
location row. Bottom navigation **Home / My Tokens / Appointments / Profile**
(active lime) is a real tab bar — tapping a tab shows **only that section**
and hides the others, then scrolls to the top (not one long page with
everything): Home = dashboard + Select Doctor + Quick Book only, My Tokens =
booked token pass / last token saved on phone (localStorage) + Track token +
Cancel Token only, Appointments = doctor queue only, Profile = booking
details ("Book a token first" until booked) + Reports/Previous History only.
Booking or tracking a token opens My Tokens; `#reports` opens Profile. The Book Token button
is inside the Quick Book card (not fixed), so it never covers the fields;
only the bottom nav is fixed and the page reserves 92px + safe-area bottom
padding so the last card scrolls clear of it.
Landing/hospital/reception/doctor use the same theme.

**Compact premium interface (23 Dec 2026):** phone-first, max-width 520px, small
top bar with logo, one-line subtitle, pill Demo/Live toggle, two compact
horizontal role cards (~96px, icon in circle, 17px title, one-line description,
arrow), a 3-step strip (Book from home -> Wait at home -> Come when turn) and a
small feature list, so the landing fills a phone screen with no huge empty space.
Patient booking, hospital login/signup, reception and doctor pages use the same
compact cards, 44px tap-friendly buttons/inputs and smaller headings.

**Soft 3D animations (23 Dec 2026):** CSS-only (transform/opacity, phone-light)
floating gradient blobs behind the page, logo gentle float/tilt, cards fade-up
with stagger, role cards lift/tilt on hover with a shine sweep and press scale,
icon circles with soft 3D shadow/gradient float, 3-step numbers bounce lightly,
live green dot pulse, token number pop with pulse ring, doctor rows slide in,
button shine/press, and booking-success token card flip/pop. Small pointer-tilt
JS on role cards runs only for mouse/pen (hover + fine pointer); touch and
`prefers-reduced-motion` disable animations/tilt. Compact layout unchanged.

**Dashboard (23 Dec 2026):** landing has clear sections - **🚀 Start here**
(patient/hospital cards), **🪜 How it works** (3 steps), **✨ Why wait at
home?** (features). Patient dashboard: hospital line, **Live queue** stats
cards in one equal row (**Now Serving / Waiting / Next Token**, soft 3D
gradients), then prominent **⚡ Quick Book**, then **🩺 Doctor queue** (neat
rows: doctor + specialty left, Now/Waiting pills right), then Track token.
Equal spacing/alignment, compact phone-first.

**Quick Book (23 Dec 2026):** patient booking is one compact **⚡ Quick Book**
card under the live stats - doctor chips (name + specialty + waiting, tap to
select, no dropdown), then only Name + Mobile required and a visible
**Email for confirmation** field (confirmation mail sends automatically to
that email), and one big **Allow my location** button only for location
(live location shows the exact address + distance/travel automatically; there
are no 1-2/5/10/15 km distance chips - manual distance/travel is only a small
fallback under **Change distance** if location is denied/unavailable).
**See all** beside Select Doctor expands all doctors into a 2-column grid
(toggle **Show less**); every doctor stays selectable. Name/mobile/email
always start empty - nothing is remembered or prefilled (any old saved
details on the phone are cleared on load). Mobile is 10 digits only:
numeric keypad, maxlength 10, pattern `[6-9][0-9]{9}`, non-digits blocked/
stripped and a pasted +91 number is trimmed to 10 digits, with an
"Enter 10 digit mobile number" error otherwise; the server validates the
same rule. The **Book Token** button with the estimate (Next token ~N,
doctor, wait ~M mins, updates on chip tap) sits at the end of the Quick
Book card, never fixed over the fields. Hospital card is one line with expandable
Details and Track token is collapsed - much less scrolling to book.

**Exact location display (23 Dec 2026):** tapping **Allow my location** shows
"Finding your exact location...", then immediately - on GPS success, before
the address lookup finishes - a prominent **📍 Your exact location** card
directly under the button, first with coordinates, then the patient's
area/full address in big bold text (reverse geocoding in the browser via
OpenStreetMap Nominatim, no key; coordinates shown if the lookup fails),
latitude/longitude + GPS accuracy, distance to hospital, travel mins,
leave-home time, and an **Open in Maps** link to the exact coordinates. The
Book bar estimate also updates with leave-home time. Privacy: location
is requested only on that tap, coordinates go only to OpenStreetMap for the
address lookup and are never posted to/stored on this server - only distance +
travel are saved with the token.

**Easy role landing page:** `/` shows two compact cards - **Book Token as Patient
(No login)** and **Hospital Login**. Small Demo / Live clinic toggle on the landing
page; `?mode=live` is preserved through role links and nav toggles (default demo).

**Patient: no login/signup.** Patient card, hospital QR/link (`/h/<slug>`), demo
City Care Clinic, a single registered live hospital, or the select-hospital list
(when many) all go straight to Quick Book: doctor chips, name, mobile, visible email for
confirmation, patient location. Old `/patient/login` and `/patient/signup` URLs redirect
to booking; no patient password is shown or required (legacy patient account code
is unused). `/patient`, `/book` and `/track` work as guest.

**Patient location / distance:** booking has **Allow my location** - browser
geolocation is requested only on that tap, distance to the hospital is calculated
in the browser (haversine), and the page shows "You are X km from hospital, travel
approx Y mins" (~3 mins/km, travel mins still editable). If location is denied,
unavailable, or the hospital has no coordinates, the small **Change distance**
manual Distance km input opens as the only fallback (no distance chips).
Distance + travel are stored on the token and shown in the booked card and
confirmation email/WhatsApp with Hospital, Doctor and leave-home time.

**Hospital login only:** **New hospital? Sign up** with hospital name (required),
area/city, phone, email, password (required; phone or email is the login, both
can be given and either logs in), plus optional open time, close
time and Google Maps link. Open/Close time sit side by side in equal-width,
equal-height fields with aligned labels (no phone overflow, also in Edit
hospital details). There is no fee field and no full-address field.
Sign-up and Edit hospital details also have **Use hospital current location**
(`type="button"`, never submits the form): tap shows "Finding hospital
location... tap Allow", then on success the coordinates save into hidden
fields automatically for patient distance calculation, the exact area/address
shows (OpenStreetMap lookup), Area/city and Google Maps link auto-fill if
blank, and the button turns "Hospital location saved". Denied/timeout/
unavailable shows a clear red message (iPhone Settings > Privacy & Security >
Location Services > Safari Websites; open in Safari, not Instagram/WhatsApp)
and sign-up still works without location. No visible latitude/longitude
fields to type. Hospital Sign Up validates inline with a clear red error box
scrolled into view (hospital name, 10-digit phone starting 6-9 with +91
cleaned, correct email, phone-or-email login, password at least 6 characters),
accepts a Google Maps link pasted without `https://`, blocks double-tap
("Creating hospital account..."), duplicate phone/email says to login instead
of signing up again with typed values kept, and success always redirects to
the live hospital hub (`/hospital?mode=live`, own patient link + QR) even if
Sign Up was opened from the Demo toggle.
Coordinates migrate automatically (`latitude`/`longitude` columns) and demo
City Care Clinic has Indiranagar, Bengaluru coordinates. Hospital hub and
Reception show **Hospital details** with an **Edit hospital details** form
(name can change; the patient link slug + QR stays the same). Patient pages
show hospital name + area + timing (Open-Close) + Maps link + phone when set,
compact - no hospital address anywhere. Confirmation
email/WhatsApp Hospital line includes the area. `/hospital`, `/reception`,
`/doctor` and staff POSTs (walk-in, add/edit/remove doctor, queue actions, edit
hospital) need a hospital session - signed-out visits redirect to Hospital Login.
Passwords are stored only as salted PBKDF2-HMAC hashes; sessions are random tokens
(hashed in DB) in an HttpOnly, SameSite=Lax cookie (Secure on HTTPS), 30 days.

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

**Hospital own link + QR (isolation):** hospital sign-up creates a unique patient
link from the hospital name, e.g. `/h/sunrise-hospital` (same name again gets
`-2`, `-3`, ...). Hospital hub and Reception show **Your patient link + QR** with
sharing tools so patients know about the token system and book from home before
coming: **Share on WhatsApp** (opens WhatsApp share picker with hospital name,
"Book your token from home", wait-at-home text and the patient link prefilled),
**Copy patient link** (copies with "Link copied" feedback, for Google profile /
website / status), and **Print poster** (`/poster`, hospital login required -
clean one-page A4 poster with hospital name/area, big QR, "Book Token From
Home", wait-at-home text, patient link, and phone/timing when set; print button
hidden when printing). Card text says: share the link on WhatsApp/Google so
patients book from home; QR print is for reception walk-ins. Patient
scans/opens the link: that
hospital name (+ area) shows automatically on the guest booking page (no patient
login), and only that hospital's doctors
and queue show; booking/track with another hospital's doctor is rejected. Patient
without a link: demo mode auto-shows **City Care Clinic** (demo hospital), live mode
auto-shows the hospital when exactly one is registered, shows a simple **Select
hospital** list when many are registered, and "No hospital registered yet" when
none. Hospital login sees/acts only on its own doctors, patients, queue and fees
(add/edit/remove doctor, walk-in, Next/Complete/Absent, fee - cross-hospital ids are
rejected). A new hospital starts with the default editable doctor list and an empty
live queue. Confirmation email/WhatsApp includes bold-label **Hospital** and
**Doctor** lines. Migration: `hospital_id` on doctors/patients, `slug`/`area` on
hospital accounts; legacy demo rows go to City Care Clinic, legacy live rows go to
the earliest registered hospital (or are claimed by the first hospital to sign up).
QR codes are inline SVG generated server-side with **segno** (`requirements.txt`,
installed by Render/pip); if segno is missing the page still shows the shareable
link text. Set `PUBLIC_BASE_URL` only if the QR must use a fixed public domain
instead of the request host.

## Run locally
```bash
pip install -r requirements.txt   # segno, for QR codes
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
- Times are approximate. Distance is straight-line (haversine) from patient
  location to hospital coordinates, travel estimate ~3 mins/km; patient can
  choose distance manually or override travel mins. Location needs HTTPS and
  patient permission; denied permission falls back to manual distance.
