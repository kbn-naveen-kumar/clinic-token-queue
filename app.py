"""Clinic Token Queue - standalone hosted version (stdlib + segno for QR codes).

Automatic confirmation email via Gmail SMTP when GMAIL_USER + GMAIL_APP_PASSWORD
env set (Brevo/Resend fallback if Gmail vars absent).
Never hardcode passwords/API keys. Run: python3 app.py  (PORT env, default 5000)
"""
import hashlib, hmac, html, json, math, os, re, secrets, smtplib, sqlite3, urllib.request, urllib.error
from email.message import EmailMessage
from email.utils import formataddr
from datetime import datetime, timedelta, timezone
from urllib.parse import parse_qs, quote, urlparse
from wsgiref.simple_server import make_server

IST = timezone(timedelta(hours=5, minutes=30))
DB_PATH = os.environ.get("CLINIC_DB", os.path.join(os.path.dirname(__file__), "clinic.db"))
UPLOAD_DIR = os.environ.get("CLINIC_UPLOADS", os.path.join(os.path.dirname(__file__), "uploads"))
MAX_REPORT_BYTES = 5 * 1024 * 1024
REPORT_TYPES = {".pdf": "application/pdf", ".jpg": "image/jpeg", ".jpeg": "image/jpeg",
                ".png": "image/png", ".webp": "image/webp"}
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")

def now():
    return datetime.now(IST)

def today_str():
    return now().strftime("%Y-%m-%d")

def fmt_time(dt):
    return dt.strftime("%I:%M %p").lstrip("0")

DEFAULT_DOCTORS = [
    ("Dr. Rao", "General Physician"),
    ("Dr. Priya", "Child Specialist"),
    ("Dr. Kumar", "Skin Specialist"),
    ("Dr. Sneha", "Eye Specialist"),
    ("Dr. Arjun", "Dental"),
]

def doctor_label(d):
    if not d:
        return "Doctor"
    name = d.get("doctor_name") or d.get("name") or "Doctor"
    spec = d.get("doctor_specialty") or d.get("specialty") or ""
    return f"{name} - {spec}" if spec else name

# Kannada patient side: known specialty/status/report words translate when
# ಕನ್ನಡ is pressed; patient/doctor/hospital names, numbers and custom
# specialty text entered by a hospital stay as entered.
KN_SPECIALTY = {
    "General Physician": "ಸಾಮಾನ್ಯ ವೈದ್ಯರು",
    "Child Specialist": "ಮಕ್ಕಳ ತಜ್ಞರು",
    "Skin Specialist": "ಚರ್ಮ ತಜ್ಞರು",
    "Eye Specialist": "ಕಣ್ಣಿನ ತಜ್ಞರು",
    "Dental": "ದಂತ ವೈದ್ಯರು",
    "Doctor": "ವೈದ್ಯರು",
}
KN_STATUS = {
    "Available": "ಲಭ್ಯವಿದೆ", "Busy": "ಬ್ಯುಸಿ", "On Leave": "ಇಂದು ರಜೆ",
    "waiting": "ಕಾಯುತ್ತಿದ್ದಾರೆ", "serving": "ಈಗ ನೋಡುತ್ತಿದ್ದಾರೆ",
    "done": "ಮುಗಿದಿದೆ", "absent": "ಗೈರುಹಾಜರು", "cancelled": "ರದ್ದಾಗಿದೆ",
}
KN_REPORT_TITLE = {
    "Blood Test": "ರಕ್ತ ಪರೀಕ್ಷೆ", "Blood Test Report": "ರಕ್ತ ಪರೀಕ್ಷೆ ವರದಿ",
    "X-Ray": "ಎಕ್ಸ್-ರೇ", "X-Ray Report": "ಎಕ್ಸ್-ರೇ ವರದಿ",
    "Scan": "ಸ್ಕ್ಯಾನ್", "Prescription": "ಔಷಧಿ ಚೀಟಿ", "Other": "ಇತರೆ",
}

def _kn_attr(kn):
    return f" data-kn-text='{html.escape(kn, quote=True)}'" if kn else ""

def specialty_html(spec):
    spec = (spec or "").strip()
    if not spec:
        return ""
    return f"<span{_kn_attr(KN_SPECIALTY.get(spec, ''))}>{html.escape(spec)}</span>"

def doctor_label_html(d):
    if not d:
        return "<span data-kn-text='ವೈದ್ಯರು'>Doctor</span>"
    name = d.get("doctor_name") or d.get("name") or "Doctor"
    spec = d.get("doctor_specialty") or d.get("specialty") or ""
    name_html = (f"<span data-kn-text='ವೈದ್ಯರು'>Doctor</span>" if name == "Doctor"
                 else html.escape(name))
    return f"{name_html} - {specialty_html(spec)}" if spec else name_html

def status_html(status):
    status = str(status or "")
    return f"<span{_kn_attr(KN_STATUS.get(status, ''))}>{html.escape(status)}</span>"

def report_title_html(title):
    title = str(title or "")
    return f"<span{_kn_attr(KN_REPORT_TITLE.get(title, ''))}>{html.escape(title)}</span>"

def time_html(text):
    text = str(text or "")
    kn = text.replace(" AM", " ಪೂರ್ವಾಹ್ನ").replace(" PM", " ಅಪರಾಹ್ನ")
    return f"<span{_kn_attr(kn if kn != text else '')}>{html.escape(text)}</span>"

def timing_kn(timing):
    return (timing.replace("Open ", "ತೆರೆದಿದೆ ").replace("Opens ", "ತೆರೆಯುತ್ತದೆ ")
            .replace("Closes ", "ಮುಚ್ಚುತ್ತದೆ ")
            .replace(" AM", " ಪೂರ್ವಾಹ್ನ").replace(" PM", " ಅಪರಾಹ್ನ"))

DEMO_HOSPITAL_NAME = "City Care Clinic"
DEMO_HOSPITAL_SLUG = "city-care-clinic"
DEMO_HOSPITAL_AREA = "Indiranagar, Bengaluru"
DEMO_HOSPITAL_PROFILE = {
    "phone": "9876501234", "email": "demo@clinic.local",
    "open_time": "09:00", "close_time": "21:00",
    "maps_url": "https://www.google.com/maps/search/?api=1&query=City+Care+Clinic+Bengaluru",
    "latitude": 12.9784, "longitude": 77.6408,  # Indiranagar, Bengaluru (approx)
}

def fmt_clock(value):
    """Stored HH:MM -> 9:00 AM display; empty/invalid -> ''."""
    m = re.match(r"^([01]\d|2[0-3]):([0-5]\d)$", (value or "").strip())
    if not m:
        return ""
    hour, minute = int(m.group(1)), m.group(2)
    suffix = "AM" if hour < 12 else "PM"
    return f"{hour % 12 or 12}:{minute} {suffix}"

def hospital_timing(hospital):
    hospital = hospital or {}
    open_t, close_t = fmt_clock(hospital.get("open_time")), fmt_clock(hospital.get("close_time"))
    if open_t and close_t:
        return f"Open {open_t} - {close_t}"
    if open_t:
        return f"Opens {open_t}"
    if close_t:
        return f"Closes {close_t}"
    return ""

def hospital_label(hospital, fallback="Clinic"):
    """Hospital name with area, e.g. 'Sunrise Hospital, HSR Layout'."""
    hospital = hospital or {}
    name = hospital.get("hospital_name") or fallback
    area = (hospital.get("area") or "").strip()
    return f"{name}, {area}" if area else name

def haversine_km(lat1, lon1, lat2, lon2):
    """Great-circle distance in km between two lat/lng points."""
    lat1, lon1, lat2, lon2 = map(math.radians, (float(lat1), float(lon1), float(lat2), float(lon2)))
    dlat, dlon = lat2 - lat1, lon2 - lon1
    a = math.sin(dlat / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin(dlon / 2) ** 2
    return 6371.0 * 2 * math.asin(min(1.0, math.sqrt(a)))

def slugify(name):
    slug = re.sub(r"[^a-z0-9]+", "-", (name or "").strip().lower()).strip("-")
    return slug[:60].strip("-") or "hospital"

def _unique_slug(conn, name, exclude_id=None):
    base = slugify(name); slug = base; n = 2
    while True:
        row = conn.execute("SELECT id FROM hospital_accounts WHERE slug=?", (slug,)).fetchone()
        if not row or (exclude_id is not None and row[0] == exclude_id):
            return slug
        slug = f"{base}-{n}"; n += 1

def hospital_by_slug(conn, slug):
    if not slug:
        return None
    row = conn.execute("SELECT * FROM hospital_accounts WHERE slug=?", (slug,)).fetchone()
    return dict(row) if row else None

def demo_hospital(conn):
    return hospital_by_slug(conn, DEMO_HOSPITAL_SLUG)

def list_live_hospitals(conn):
    return [dict(r) for r in conn.execute(
        "SELECT * FROM hospital_accounts WHERE COALESCE(is_demo,0)=0 ORDER BY id")]

def resolve_hospital_context(conn, mode, slug=None):
    """Patient hospital context: slug wins; demo auto; one live auto; many -> select."""
    if slug:
        hosp = hospital_by_slug(conn, slug)
        if hosp:
            return {"hospital": hosp, "hospitals": [hosp], "needs_select": False,
                    "mode": "demo" if hosp.get("is_demo") else "live"}
        return {"hospital": None, "hospitals": [], "needs_select": False, "mode": mode,
                "not_found": True}
    if mode == "demo":
        hosp = demo_hospital(conn)
        return {"hospital": hosp, "hospitals": [hosp] if hosp else [],
                "needs_select": False, "mode": "demo"}
    hospitals = list_live_hospitals(conn)
    if len(hospitals) == 1:
        return {"hospital": hospitals[0], "hospitals": hospitals,
                "needs_select": False, "mode": "live"}
    return {"hospital": None, "hospitals": hospitals,
            "needs_select": len(hospitals) > 1, "mode": "live"}

def list_doctors(conn, mode, hospital_id=None):
    if hospital_id not in (None, ""):
        return [dict(r) for r in conn.execute(
            "SELECT * FROM doctors WHERE mode=? AND hospital_id=? ORDER BY id",
            (mode, int(hospital_id)))]
    return [dict(r) for r in conn.execute(
        "SELECT * FROM doctors WHERE mode=? ORDER BY id", (mode,))]

def ensure_doctors(conn, mode, hospital_id=None):
    docs = list_doctors(conn, mode, hospital_id)
    if not docs:
        conn.executemany(
            "INSERT OR IGNORE INTO doctors(mode,name,specialty,hospital_id) VALUES(?,?,?,?)",
            [(mode, n, s, int(hospital_id) if hospital_id not in (None, "") else None)
             for n, s in DEFAULT_DOCTORS])
        conn.commit()
        docs = list_doctors(conn, mode, hospital_id)
    return docs

def get_doctor(conn, mode, doctor_id=None, hospital_id=None):
    if doctor_id not in (None, ""):
        row = conn.execute("SELECT * FROM doctors WHERE mode=? AND id=?",
                           (mode, doctor_id)).fetchone()
        if not row:
            raise ValueError("Doctor not found for this hospital")
        doc = dict(row)
        if hospital_id not in (None, "") and doc.get("hospital_id") != int(hospital_id):
            raise ValueError("Doctor not found for this hospital")
        return doc
    docs = ensure_doctors(conn, mode, hospital_id)
    return docs[0] if docs else None

def add_doctor(conn, mode, name, specialty, hospital_id=None):
    name = (name or "").strip(); specialty = (specialty or "").strip()
    if not name:
        raise ValueError("Doctor name is required")
    if not specialty:
        raise ValueError("Doctor specialty is required")
    if not name.lower().startswith("dr"):
        name = "Dr. " + name
    ensure_doctors(conn, mode, hospital_id)
    hid = int(hospital_id) if hospital_id not in (None, "") else None
    if hid is None:
        existing = conn.execute("SELECT * FROM doctors WHERE mode=? AND name=? AND specialty=? "
                                "AND hospital_id IS NULL", (mode, name, specialty)).fetchone()
    else:
        existing = conn.execute("SELECT * FROM doctors WHERE mode=? AND name=? AND specialty=? "
                                "AND hospital_id=?", (mode, name, specialty, hid)).fetchone()
    if existing:
        return dict(existing)
    cur = conn.execute(
        "INSERT OR IGNORE INTO doctors(mode,name,specialty,hospital_id) VALUES(?,?,?,?)",
        (mode, name, specialty, hid))
    conn.commit()
    if cur.rowcount:
        return dict(conn.execute("SELECT * FROM doctors WHERE id=?", (cur.lastrowid,)).fetchone())
    if hid is None:
        row = conn.execute("SELECT * FROM doctors WHERE mode=? AND name=? AND specialty=? "
                           "AND hospital_id IS NULL", (mode, name, specialty)).fetchone()
    else:
        row = conn.execute("SELECT * FROM doctors WHERE mode=? AND name=? AND specialty=? "
                           "AND hospital_id=?", (mode, name, specialty, hid)).fetchone()
    return dict(row)

def edit_doctor(conn, mode, doctor_id, name, specialty, hospital_id=None):
    name = (name or "").strip(); specialty = (specialty or "").strip()
    if not name:
        raise ValueError("Doctor name is required")
    if not specialty:
        raise ValueError("Doctor specialty is required")
    if not name.lower().startswith("dr"):
        name = "Dr. " + name
    get_doctor(conn, mode, doctor_id, hospital_id)  # ownership check
    cur = conn.execute("UPDATE doctors SET name=?, specialty=? WHERE mode=? AND id=?",
                       (name, specialty, mode, doctor_id))
    conn.commit()
    if not cur.rowcount:
        raise ValueError("Doctor not found for this hospital")
    return dict(conn.execute("SELECT * FROM doctors WHERE id=?", (doctor_id,)).fetchone())

def delete_doctor(conn, mode, doctor_id, hospital_id=None):
    get_doctor(conn, mode, doctor_id, hospital_id)  # ownership check
    docs = ensure_doctors(conn, mode, hospital_id)
    if len(docs) <= 1:
        raise ValueError("Keep at least one doctor")
    if conn.execute("SELECT COUNT(*) FROM patients WHERE mode=? AND doctor_id=?",
                    (mode, doctor_id)).fetchone()[0]:
        raise ValueError("This doctor has patients, so cannot remove. Edit the name instead.")
    cur = conn.execute("DELETE FROM doctors WHERE mode=? AND id=?", (mode, doctor_id))
    conn.commit()
    if not cur.rowcount:
        raise ValueError("Doctor not found for this hospital")

def doctor_on_leave(d, day=None):
    """On Leave Today only: leave_date == today (auto Available tomorrow)."""
    return bool(d) and (d.get("leave_date") or "") == (day or today_str())

def doctor_status(d, day=None):
    return "On Leave" if doctor_on_leave(d, day) else "Available"

def set_doctor_availability(conn, mode, doctor_id, status, hospital_id=None):
    status = (status or "").strip().lower()
    if status not in ("available", "leave", "on_leave", "on leave"):
        raise ValueError("Select Available or On Leave")
    doc = get_doctor(conn, mode, doctor_id, hospital_id)  # ownership check
    leave_date = today_str() if status != "available" else None
    conn.execute("UPDATE doctors SET leave_date=? WHERE mode=? AND id=?",
                 (leave_date, mode, doc["id"]))
    conn.commit()
    return dict(conn.execute("SELECT * FROM doctors WHERE id=?", (doc["id"],)).fetchone())

def _add_column(conn, table, col, decl):
    cols=[r[1] for r in conn.execute(f"PRAGMA table_info({table})")]
    if col not in cols:
        conn.execute(f"ALTER TABLE {table} ADD COLUMN {col} {decl}")

def db():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("""CREATE TABLE IF NOT EXISTS doctors(
        id INTEGER PRIMARY KEY, mode TEXT, name TEXT, specialty TEXT,
        hospital_id INTEGER, leave_date TEXT)""")
    conn.execute("""CREATE TABLE IF NOT EXISTS patient_accounts(
        id INTEGER PRIMARY KEY, name TEXT, phone TEXT UNIQUE, email TEXT DEFAULT '',
        password_hash TEXT, created TEXT)""")
    conn.execute("""CREATE TABLE IF NOT EXISTS hospital_accounts(
        id INTEGER PRIMARY KEY, hospital_name TEXT, login_id TEXT UNIQUE,
        password_hash TEXT, created TEXT, area TEXT DEFAULT '', slug TEXT,
        is_demo INTEGER DEFAULT 0, phone TEXT DEFAULT '', email TEXT DEFAULT '',
        address TEXT DEFAULT '', open_time TEXT DEFAULT '',
        close_time TEXT DEFAULT '', maps_url TEXT DEFAULT '', latitude REAL, longitude REAL)""")
    conn.execute("""CREATE TABLE IF NOT EXISTS sessions(
        token_hash TEXT PRIMARY KEY, role TEXT, account_id INTEGER,
        created TEXT, expires TEXT, doctor_lock_mode TEXT,
        doctor_lock_hospital_id INTEGER, doctor_lock_doctor_id INTEGER)""")
    conn.execute("""CREATE TABLE IF NOT EXISTS reports(
        id INTEGER PRIMARY KEY, mode TEXT, hospital_id INTEGER, name TEXT,
        phone TEXT, title TEXT, report_date TEXT, stored_name TEXT,
        original_name TEXT, content_type TEXT, size INTEGER, created TEXT)""")
    conn.execute("""CREATE TABLE IF NOT EXISTS patients(
        id INTEGER PRIMARY KEY, token INTEGER, day TEXT, mode TEXT, name TEXT,
        phone TEXT, email TEXT, distance_km REAL, travel_mins INTEGER,
        source TEXT, status TEXT DEFAULT 'waiting', fee TEXT DEFAULT 'pending',
        created TEXT, served_start TEXT, completed TEXT, mail_status TEXT DEFAULT '',
        doctor_id INTEGER, hospital_id INTEGER)""")
    # Migrations for existing SQLite DBs (multi-doctor, then multi-hospital).
    _add_column(conn, "patients", "doctor_id", "INTEGER")
    _add_column(conn, "patients", "hospital_id", "INTEGER")
    _add_column(conn, "doctors", "hospital_id", "INTEGER")
    _add_column(conn, "hospital_accounts", "area", "TEXT DEFAULT ''")
    _add_column(conn, "hospital_accounts", "slug", "TEXT")
    _add_column(conn, "hospital_accounts", "is_demo", "INTEGER DEFAULT 0")
    for _col in ("phone", "email", "address", "open_time", "close_time", "maps_url"):
        _add_column(conn, "hospital_accounts", _col, "TEXT DEFAULT ''")
    conn.execute("UPDATE hospital_accounts SET address='' WHERE COALESCE(address,'')<>''")
    _add_column(conn, "hospital_accounts", "latitude", "REAL")
    _add_column(conn, "hospital_accounts", "longitude", "REAL")
    # Old doctors table had UNIQUE(mode,name,specialty): that blocks two hospitals
    # having the same default doctor names, so rebuild without it (ids preserved).
    sql = conn.execute("SELECT sql FROM sqlite_master WHERE type='table' AND name='doctors'").fetchone()
    if sql and "UNIQUE(mode" in (sql[0] or "").replace(" ", ""):
        conn.execute("""CREATE TABLE doctors_new(
            id INTEGER PRIMARY KEY, mode TEXT, name TEXT, specialty TEXT, hospital_id INTEGER)""")
        conn.execute("INSERT INTO doctors_new(id,mode,name,specialty,hospital_id) "
                     "SELECT id,mode,name,specialty,hospital_id FROM doctors")
        conn.execute("DROP TABLE doctors")
        conn.execute("ALTER TABLE doctors_new RENAME TO doctors")
    _add_column(conn, "doctors", "leave_date", "TEXT")  # On Leave Today (date)
    # Doctor lock: one hospital session can be locked to one doctor only.
    _add_column(conn, "sessions", "doctor_lock_mode", "TEXT")
    _add_column(conn, "sessions", "doctor_lock_hospital_id", "INTEGER")
    _add_column(conn, "sessions", "doctor_lock_doctor_id", "INTEGER")
    conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_doctors_scoped "
                 "ON doctors(mode,hospital_id,name,specialty) WHERE hospital_id IS NOT NULL")
    conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_hospital_slug "
                 "ON hospital_accounts(slug) WHERE slug IS NOT NULL AND slug<>''")
    conn.commit()
    # Demo hospital always exists so demo patients auto-see City Care Clinic.
    if not hospital_by_slug(conn, DEMO_HOSPITAL_SLUG):
        conn.execute("INSERT OR IGNORE INTO hospital_accounts"
                     "(hospital_name,login_id,password_hash,created,area,slug,is_demo,"
                     "phone,email,address,open_time,close_time,maps_url,latitude,longitude) "
                     "VALUES(?,?,?,?,?,?,1,?,?,?,?,?,?,?,?)",
                     (DEMO_HOSPITAL_NAME, "demo@clinic.local",
                      hash_password(secrets.token_urlsafe(24)), now().isoformat(),
                      DEMO_HOSPITAL_AREA, DEMO_HOSPITAL_SLUG,
                      DEMO_HOSPITAL_PROFILE["phone"], DEMO_HOSPITAL_PROFILE["email"],
                      "", DEMO_HOSPITAL_PROFILE["open_time"],
                      DEMO_HOSPITAL_PROFILE["close_time"], DEMO_HOSPITAL_PROFILE["maps_url"],
                      DEMO_HOSPITAL_PROFILE["latitude"], DEMO_HOSPITAL_PROFILE["longitude"]))
        conn.commit()
    demo = demo_hospital(conn)
    if demo:  # backfill sample profile on demo rows created before profile fields
        conn.execute("UPDATE hospital_accounts SET area=?, phone=?, email=?, address='', "
                     "open_time=?, close_time=?, maps_url=?, latitude=?, longitude=? WHERE id=? AND "
                     "(COALESCE(open_time,'')='' OR latitude IS NULL)",
                     (DEMO_HOSPITAL_AREA, DEMO_HOSPITAL_PROFILE["phone"],
                      DEMO_HOSPITAL_PROFILE["email"],
                      DEMO_HOSPITAL_PROFILE["open_time"], DEMO_HOSPITAL_PROFILE["close_time"],
                      DEMO_HOSPITAL_PROFILE["maps_url"], DEMO_HOSPITAL_PROFILE["latitude"], DEMO_HOSPITAL_PROFILE["longitude"], demo["id"]))
        conn.commit()
        demo = demo_hospital(conn)
    # Backfill slugs for hospitals created before own-link support.
    for row in conn.execute("SELECT * FROM hospital_accounts WHERE slug IS NULL OR slug=''").fetchall():
        conn.execute("UPDATE hospital_accounts SET slug=? WHERE id=?",
                     (_unique_slug(conn, row["hospital_name"], row["id"]), row["id"]))
    conn.commit()
    # Legacy rows: demo rows -> demo hospital; live rows -> earliest real hospital
    # (or stay unassigned until the first hospital signs up and claims them).
    if demo:
        conn.execute("UPDATE doctors SET hospital_id=? WHERE mode='demo' AND hospital_id IS NULL", (demo["id"],))
        conn.execute("UPDATE patients SET hospital_id=? WHERE mode='demo' AND hospital_id IS NULL", (demo["id"],))
    live_hospitals = list_live_hospitals(conn)
    if live_hospitals:
        first = live_hospitals[0]["id"]
        conn.execute("UPDATE doctors SET hospital_id=? WHERE mode='live' AND hospital_id IS NULL", (first,))
        conn.execute("UPDATE patients SET hospital_id=? WHERE mode='live' AND hospital_id IS NULL", (first,))
    conn.commit()
    # Default editable doctors per hospital (demo hospital in demo, real ones live).
    if demo:
        ensure_doctors(conn, "demo", demo["id"])
    for hosp in list_live_hospitals(conn):
        ensure_doctors(conn, "live", hosp["id"])
    if not list_live_hospitals(conn):
        ensure_doctors(conn, "live")  # legacy placeholder until first hospital claims it
    # Old patients without a doctor go to their hospital's first doctor.
    for row in conn.execute("SELECT id,mode,hospital_id FROM patients WHERE doctor_id IS NULL").fetchall():
        docs = list_doctors(conn, row["mode"], row["hospital_id"]) or list_doctors(conn, row["mode"])
        if docs:
            conn.execute("UPDATE patients SET doctor_id=? WHERE id=?", (docs[0]["id"], row["id"]))
            if row["hospital_id"] is None and docs[0].get("hospital_id"):
                conn.execute("UPDATE patients SET hospital_id=? WHERE id=?",
                             (docs[0]["hospital_id"], row["id"]))
    conn.commit()
    return conn

# ---------- Accounts / sessions ----------
SESSION_COOKIE = "clinic_session"
SESSION_DAYS = 30

def hash_password(password):
    salt = secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), salt, 200000)
    return f"pbkdf2$200000${salt.hex()}${digest.hex()}"

def verify_password(password, stored):
    try:
        algo, iters, salt_hex, hash_hex = stored.split("$")
        if algo != "pbkdf2":
            return False
        digest = hashlib.pbkdf2_hmac("sha256", password.encode(),
                                      bytes.fromhex(salt_hex), int(iters))
        return hmac.compare_digest(digest.hex(), hash_hex)
    except Exception:
        return False

def _clean_phone(phone):
    """Strip +91 / 0 prefix and non-digits; return the 10-digit mobile."""
    digits = re.sub(r"\D", "", phone or "")
    if len(digits) == 12 and digits.startswith("91"):
        digits = digits[2:]
    elif len(digits) == 11 and digits.startswith("0"):
        digits = digits[1:]
    return digits

MOBILE_RE = re.compile(r"^[6-9][0-9]{9}$")

def _valid_mobile(phone):
    return bool(MOBILE_RE.match(_clean_phone(phone)))

# ---------- Patient reports ----------
DEMO_SAMPLE_REPORTS = [
    {"slug": "blood-test-report", "title": "Blood Test Report",
     "report_date": "2026-12-20", "kind": "PDF",
     "subtitle": "Complete Blood Count (CBC) - dummy values",
     "columns": ("Test", "Result", "Reference"),
     "rows": [("Hemoglobin", "13.8 g/dL", "13.0 - 17.0"),
              ("WBC Count", "7,200 /uL", "4,000 - 11,000"),
              ("Platelets", "2.45 lakh/uL", "1.5 - 4.5 lakh"),
              ("RBC Count", "4.9 million/uL", "4.5 - 5.5 million"),
              ("Fasting Sugar", "94 mg/dL", "70 - 99"),
              ("Cholesterol", "168 mg/dL", "Below 200")],
     "notes": ["Impression: All dummy values are within the sample range.",
               "This is sample data only, not a real medical report."]},
    {"slug": "x-ray-report", "title": "X-Ray Report",
     "report_date": "2026-12-15", "kind": "Photo",
     "subtitle": "Chest X-Ray PA View - dummy image and findings",
     "columns": ("Finding", "Sample result", ""),
     "rows": [("Lungs", "Clear (sample)", ""),
              ("Heart size", "Normal (sample)", ""),
              ("Bones", "No fracture seen (sample)", ""),
              ("Impression", "Normal chest X-ray (sample)", "")],
     "notes": ["Dummy X-ray image for demo only.",
               "This is sample data only, not a real medical report."]},
    {"slug": "prescription", "title": "Prescription",
     "report_date": "2026-12-10", "kind": "Photo",
     "subtitle": "Dummy medicines - do not use",
     "columns": ("Medicine (sample)", "How to take", "Days"),
     "rows": [("Tab. Paracetamol 500 mg", "1 tablet, morning + night, after food", "3 days"),
              ("Tab. Cetirizine 10 mg", "1 tablet at night", "5 days"),
              ("ORS Sachet", "1 sachet in 1 litre water, sip slowly", "2 days"),
              ("Vitamin C 500 mg", "1 tablet in the morning", "7 days")],
     "notes": ["Advice (sample): Drink more water and take rest.",
               "Dummy prescription for demo only. Do not take these medicines."]},
]

def sample_report(slug):
    return next((r for r in DEMO_SAMPLE_REPORTS if r["slug"] == slug), None)

def sample_report_pdf(report):
    """Small valid one-page PDF with the dummy sample content."""
    lines = ["SAMPLE REPORT - DUMMY DATA ONLY", report["title"],
             f"Date: {report['report_date']}", report["subtitle"], "",
             " | ".join(c for c in report["columns"] if c)]
    lines += [" | ".join(c for c in row if c) for row in report["rows"]]
    lines += [""] + report["notes"]
    def esc(t):
        return t.replace("\\", "/").replace("(", "[").replace(")", "]")
    stream = ["BT /F1 20 Tf 48 780 Td (%s) Tj" % esc(lines[0]),
              "/F1 16 Tf 0 -30 Td (%s) Tj" % esc(lines[1]), "/F1 11 Tf"]
    for line in lines[2:]:
        stream.append("0 -20 Td (%s) Tj" % esc(line))
    stream.append("ET")
    content = "\n".join(stream).encode("latin-1", "replace")
    objs = [b"<< /Type /Catalog /Pages 2 0 R >>",
            b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
            b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] "
            b"/Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>",
            b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
            b"<< /Length %d >>\nstream\n%s\nendstream" % (len(content), content)]
    out = bytearray(b"%PDF-1.4\n"); offsets = []
    for i, obj in enumerate(objs, 1):
        offsets.append(len(out)); out += b"%d 0 obj\n%s\nendobj\n" % (i, obj)
    xref = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objs) + 1)
    for off in offsets:
        out += b"%010d 00000 n \n" % off
    out += (b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF"
            % (len(objs) + 1, xref))
    return bytes(out)

def _report_kind(data, ext):
    """Check file signature so renamed files cannot slip through."""
    if ext == ".pdf" and data.startswith(b"%PDF"):
        return True
    if ext in (".jpg", ".jpeg") and data.startswith(b"\xff\xd8\xff"):
        return True
    if ext == ".png" and data.startswith(b"\x89PNG\r\n\x1a\n"):
        return True
    if ext == ".webp" and len(data) > 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return True
    return False

REPORT_CATEGORIES = ["Blood Test", "X-Ray", "Scan", "Prescription", "Other"]

def save_report(conn, mode, hospital_id, name, phone, title, report_date,
                filename, data):
    """Hospital uploads a report for a patient (name + mobile + type + date)."""
    name = (name or "").strip(); title = (title or "").strip()
    phone = _clean_phone(phone)
    if not name:
        raise ValueError("Patient name is required")
    if not _valid_mobile(phone):
        raise ValueError("Enter 10 digit mobile number")
    if title not in REPORT_CATEGORIES:
        raise ValueError("Select report type")
    report_date = (report_date or today_str()).strip()
    try:
        parsed = datetime.strptime(report_date, "%Y-%m-%d").date()
    except ValueError:
        raise ValueError("Select report date")
    if parsed > now().date():
        raise ValueError("Report date cannot be in future")
    if not data:
        raise ValueError("Choose report photo or PDF")
    if len(data) > MAX_REPORT_BYTES:
        raise ValueError("Report file must be 5 MB or smaller")
    original = os.path.basename(filename or "")
    ext = os.path.splitext(original)[1].lower()
    if ext not in REPORT_TYPES or not _report_kind(data, ext):
        raise ValueError("Only report photo (JPG/PNG/WebP) or PDF allowed")
    os.makedirs(UPLOAD_DIR, exist_ok=True)
    stored = f"report-{secrets.token_hex(16)}{ext}"
    path = os.path.join(UPLOAD_DIR, stored)
    with open(path, "wb") as fh:
        fh.write(data)
    try:
        cur = conn.execute(
            "INSERT INTO reports(mode,hospital_id,name,phone,title,report_date,"
            "stored_name,original_name,content_type,size,created) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
            (mode, int(hospital_id), name, phone, title, report_date, stored,
             original[:160], REPORT_TYPES[ext], len(data), now().isoformat()))
        conn.commit()
    except Exception:
        try: os.remove(path)
        except OSError: pass
        raise
    return dict(conn.execute("SELECT * FROM reports WHERE id=?", (cur.lastrowid,)).fetchone())

def list_reports(conn, mode, hospital_id, phone):
    phone = _clean_phone(phone)
    if not _valid_mobile(phone):
        return []
    return [dict(r) for r in conn.execute(
        "SELECT * FROM reports WHERE mode=? AND hospital_id=? AND phone=? "
        "ORDER BY report_date DESC, id DESC", (mode, int(hospital_id), phone))]

def list_previous_visits(conn, mode, hospital_id, phone, limit=20, doctor_id=None):
    """Token history for same mobile, same hospital + mode only.

    doctor_id (doctor page) additionally restricts visits to that doctor, so a
    locked doctor never sees another doctor's visit history.
    """
    phone = _clean_phone(phone)
    if not _valid_mobile(phone):
        return []
    q = ("SELECT p.*, d.name AS doctor_name, d.specialty AS doctor_specialty "
         "FROM patients p LEFT JOIN doctors d ON d.id=p.doctor_id "
         "WHERE p.mode=? AND p.hospital_id=? AND p.phone=?")
    args = [mode, int(hospital_id), phone]
    if doctor_id not in (None, ""):
        q += " AND p.doctor_id=?"; args.append(int(doctor_id))
    q += " ORDER BY p.day DESC, p.id DESC LIMIT ?"; args.append(int(limit))
    return [dict(r) for r in conn.execute(q, args)]

def patient_history(conn, mode, hospital_id, phone, doctor_id=None):
    """Previous History grouped: reports / prescriptions / previous visits.

    Reports are patient-level (hospital uploaded); previous visits can be
    restricted to one doctor for the locked doctor page.
    """
    all_reports = list_reports(conn, mode, hospital_id, phone)
    return {
        "reports": [r for r in all_reports if r["title"] != "Prescription"],
        "prescriptions": [r for r in all_reports if r["title"] == "Prescription"],
        "visits": list_previous_visits(conn, mode, hospital_id, phone,
                                      doctor_id=doctor_id),
    }

def get_report(conn, report_id, mode, hospital_id, phone):
    phone = _clean_phone(phone)
    if not _valid_mobile(phone):
        return None
    row = conn.execute(
        "SELECT * FROM reports WHERE id=? AND mode=? AND hospital_id=? AND phone=?",
        (report_id, mode, int(hospital_id), phone)).fetchone()
    return dict(row) if row else None

def delete_report(conn, report_id, mode, hospital_id, phone):
    report = get_report(conn, report_id, mode, hospital_id, phone)
    if not report:
        raise ValueError("Report not found for this mobile number")
    conn.execute("DELETE FROM reports WHERE id=?", (report["id"],))
    conn.commit()
    try:
        os.remove(os.path.join(UPLOAD_DIR, os.path.basename(report["stored_name"])))
    except OSError:
        pass
    return report

def parse_multipart(content_type, body):
    """Small multipart/form-data parser (fields + one file), stdlib only."""
    m = re.search(r"boundary=([^;]+)", content_type or "")
    if not m:
        raise ValueError("Upload form not received")
    boundary = m.group(1).strip().strip('"').encode()
    fields, files = {}, {}
    for part in body.split(b"--" + boundary):
        if part in (b"", b"--", b"--\r\n", b"\r\n"):
            continue
        if part.startswith(b"\r\n"):
            part = part[2:]
        if part.endswith(b"\r\n"):
            part = part[:-2]
        if part.endswith(b"--"):
            part = part[:-2].rstrip(b"\r\n")
        head, sep, data = part.partition(b"\r\n\r\n")
        if not sep:
            continue
        head_text = head.decode("utf-8", "replace")
        name_m = re.search(r'name="([^"]+)"', head_text)
        if not name_m:
            continue
        name = name_m.group(1)
        file_m = re.search(r'filename="([^"]*)"', head_text)
        if file_m is not None:
            type_m = re.search(r"Content-Type:\s*([^\r\n]+)", head_text, re.I)
            files[name] = (file_m.group(1),
                           type_m.group(1).strip() if type_m else "", data)
        else:
            fields[name] = data.decode("utf-8", "replace")
    return fields, files

def _check_password(password):
    if not password or len(password) < 6:
        raise ValueError("Password must be at least 6 characters. Type a longer password and tap Sign Up again.")

def create_patient_account(conn, name, phone, email, password):
    name = (name or "").strip(); phone = _clean_phone(phone)
    email = (email or "").strip().lower()
    if not name:
        raise ValueError("Name is required")
    if not MOBILE_RE.match(phone):
        raise ValueError("Enter 10 digit mobile number")
    if email and not EMAIL_RE.match(email):
        raise ValueError("Enter correct email")
    _check_password(password)
    if conn.execute("SELECT 1 FROM patient_accounts WHERE phone=?", (phone,)).fetchone():
        raise ValueError("This mobile is already registered. Please login.")
    if email and conn.execute("SELECT 1 FROM patient_accounts WHERE email=?", (email,)).fetchone():
        raise ValueError("This email is already registered. Please login.")
    cur = conn.execute("INSERT INTO patient_accounts(name,phone,email,password_hash,created) VALUES(?,?,?,?,?)",
                       (name, phone, email, hash_password(password), now().isoformat()))
    conn.commit()
    return dict(conn.execute("SELECT * FROM patient_accounts WHERE id=?", (cur.lastrowid,)).fetchone())

def login_patient_account(conn, phone, password):
    phone = _clean_phone(phone)
    row = conn.execute("SELECT * FROM patient_accounts WHERE phone=?", (phone,)).fetchone()
    if not row or not verify_password(password or "", row["password_hash"]):
        raise ValueError("Wrong mobile or password. Please try again.")
    return dict(row)

def _hospital_login_id(identifier):
    ident = (identifier or "").strip().lower()
    if "@" in ident:
        if not EMAIL_RE.match(ident):
            raise ValueError("Enter correct email or 10 digit mobile number")
        return ident
    phone = _clean_phone(ident)
    if not MOBILE_RE.match(phone):
        raise ValueError("Enter correct email or 10 digit mobile number")
    return phone

def _clean_time(value, label):
    """Accept HH:MM (time input) or h:mm AM/PM; store HH:MM, '' if blank."""
    text = (value or "").strip().upper()
    if not text:
        return ""
    m = re.match(r"^(\d{1,2}):([0-5]\d)\s*(AM|PM)?$", text)
    if not m:
        raise ValueError(f"Enter correct {label} time")
    hour, minute, suffix = int(m.group(1)), m.group(2), m.group(3)
    if suffix:
        if not 1 <= hour <= 12:
            raise ValueError(f"Enter correct {label} time")
        hour = hour % 12 + (12 if suffix == "PM" else 0)
    elif hour > 23:
        raise ValueError(f"Enter correct {label} time")
    return f"{hour:02d}:{minute}"

def _clean_maps_url(value):
    url = (value or "").strip()
    if not url:
        return ""
    if " " in url:
        raise ValueError("Enter correct Google Maps link, or leave it blank")
    if "://" not in url:  # pasted maps.app.goo.gl/... without https://
        url = "https://" + url
    parsed = urlparse(url)
    if parsed.scheme not in ("https", "http") or not parsed.netloc or "." not in parsed.netloc:
        raise ValueError("Enter correct Google Maps link, or leave it blank")
    return url

def _clean_coord(value, label, low, high):
    if value in (None, ""):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        raise ValueError(f"Enter correct hospital {label}")
    if not (low <= number <= high):
        raise ValueError(f"Enter correct hospital {label}")
    return round(number, 7)

def _clean_hospital_profile(hospital_name, area="", phone="", email="", address="",
                            open_time="", close_time="", maps_url="",
                            latitude=None, longitude=None):
    hospital_name = (hospital_name or "").strip()
    if not hospital_name:
        raise ValueError("Hospital name is required")
    phone = _clean_phone(phone) if (phone or "").strip() else ""
    if phone and not MOBILE_RE.match(phone):
        raise ValueError("Enter 10 digit hospital phone number")
    email = (email or "").strip().lower()
    if email and not EMAIL_RE.match(email):
        raise ValueError("Enter correct hospital email")
    return {"hospital_name": hospital_name, "area": (area or "").strip(),
            "phone": phone, "email": email, "address": "",  # full-address field removed
            "open_time": _clean_time(open_time, "open"),
            "close_time": _clean_time(close_time, "close"),
            "maps_url": _clean_maps_url(maps_url),
            "latitude": _clean_coord(latitude, "latitude", -90, 90),
            "longitude": _clean_coord(longitude, "longitude", -180, 180)}

def _hospital_duplicate(conn, login_id, phone, email, exclude_id=None):
    rows = conn.execute("SELECT id, login_id, phone, email FROM hospital_accounts "
                        "WHERE COALESCE(is_demo,0)=0").fetchall()
    for r in rows:
        if exclude_id is not None and r["id"] == exclude_id:
            continue
        if login_id and login_id in (r["login_id"], r["phone"], r["email"]):
            return True
        if phone and phone in (r["login_id"], r["phone"]):
            return True
        if email and email in (r["login_id"], r["email"]):
            return True
    return False

def create_hospital_account(conn, hospital_name, identifier, password, area="",
                            phone="", email="", address="", open_time="",
                            close_time="", maps_url="", latitude=None, longitude=None):
    # identifier kept for old callers/forms; new form sends phone + email fields.
    if identifier and not (phone or "").strip() and not (email or "").strip():
        if "@" in str(identifier):
            email = identifier
        else:
            phone = identifier
    profile = _clean_hospital_profile(hospital_name, area, phone, email, address,
                                      open_time, close_time, maps_url, latitude, longitude)
    if not profile["phone"] and not profile["email"]:
        raise ValueError("Enter hospital phone or email for login")
    login_id = profile["email"] or profile["phone"]
    _check_password(password)
    if _hospital_duplicate(conn, login_id, profile["phone"], profile["email"]):
        raise ValueError("This phone/email is already registered. Tap Hospital Login below and login with the same phone/email - do not sign up again.")
    first_hospital = not list_live_hospitals(conn)
    slug = _unique_slug(conn, profile["hospital_name"])
    cur = conn.execute("INSERT INTO hospital_accounts"
                       "(hospital_name,login_id,password_hash,created,area,slug,is_demo,"
                       "phone,email,address,open_time,close_time,maps_url,latitude,longitude) "
                       "VALUES(?,?,?,?,?,?,0,?,?,?,?,?,?,?,?)",
                       (profile["hospital_name"], login_id, hash_password(password),
                        now().isoformat(), profile["area"], slug, profile["phone"],
                        profile["email"], profile["address"], profile["open_time"],
                        profile["close_time"], profile["maps_url"],
                        profile["latitude"], profile["longitude"]))
    hosp_id = cur.lastrowid
    if first_hospital:
        # Claim legacy/unassigned live doctors+patients so existing data is not lost.
        conn.execute("UPDATE doctors SET hospital_id=? WHERE mode='live' AND hospital_id IS NULL", (hosp_id,))
        conn.execute("UPDATE patients SET hospital_id=? WHERE mode='live' AND hospital_id IS NULL", (hosp_id,))
    conn.commit()
    ensure_doctors(conn, "live", hosp_id)  # default editable doctors, queue starts empty
    return dict(conn.execute("SELECT * FROM hospital_accounts WHERE id=?", (hosp_id,)).fetchone())

def update_hospital_profile(conn, hospital_id, hospital_name, area="", phone="",
                            email="", address="", open_time="", close_time="",
                            maps_url="", latitude=None, longitude=None):
    """Edit profile; slug (patient link/QR) stays the same even if name changes."""
    # Blank coordinate fields on an old form keep the saved hospital location.
    if latitude in (None, "") or longitude in (None, ""):
        row = conn.execute("SELECT latitude, longitude FROM hospital_accounts WHERE id=?",
                           (int(hospital_id),)).fetchone()
        if row:
            latitude = row["latitude"] if latitude in (None, "") else latitude
            longitude = row["longitude"] if longitude in (None, "") else longitude
    profile = _clean_hospital_profile(hospital_name, area, phone, email, address,
                                      open_time, close_time, maps_url, latitude, longitude)
    if not profile["phone"] and not profile["email"]:
        raise ValueError("Enter hospital phone or email for login")
    login_id = profile["email"] or profile["phone"]
    if _hospital_duplicate(conn, login_id, profile["phone"], profile["email"],
                           exclude_id=int(hospital_id)):
        raise ValueError("This phone/email is already registered. Tap Hospital Login below and login with the same phone/email - do not sign up again.")
    cur = conn.execute("UPDATE hospital_accounts SET hospital_name=?, login_id=?, area=?, "
                       "phone=?, email=?, address=?, open_time=?, close_time=?, maps_url=?, "
                       "latitude=?, longitude=? WHERE id=?",
                       (profile["hospital_name"], login_id, profile["area"], profile["phone"],
                        profile["email"], profile["address"], profile["open_time"],
                        profile["close_time"], profile["maps_url"], profile["latitude"],
                        profile["longitude"], int(hospital_id)))
    conn.commit()
    if not cur.rowcount:
        raise ValueError("Hospital not found")
    return dict(conn.execute("SELECT * FROM hospital_accounts WHERE id=?",
                             (int(hospital_id),)).fetchone())

def login_hospital_account(conn, identifier, password):
    try:
        login_id = _hospital_login_id(identifier)
    except ValueError:
        raise ValueError("Wrong email/mobile or password. Please try again.")
    row = conn.execute("SELECT * FROM hospital_accounts WHERE login_id=? OR phone=? OR email=?",
                       (login_id, login_id, login_id)).fetchone()
    if not row or not verify_password(password or "", row["password_hash"]):
        raise ValueError("Wrong email/mobile or password. Please try again.")
    return dict(row)

def create_session(conn, role, account_id):
    token = secrets.token_urlsafe(32)
    token_hash = hashlib.sha256(token.encode()).hexdigest()
    conn.execute("INSERT INTO sessions(token_hash,role,account_id,created,expires) VALUES(?,?,?,?,?)",
                 (token_hash, role, account_id, now().isoformat(),
                  (now() + timedelta(days=SESSION_DAYS)).isoformat()))
    conn.commit()
    return token

def _cookie_token(environ):
    for part in (environ.get("HTTP_COOKIE") or "").split(";"):
        if "=" in part:
            k, v = part.strip().split("=", 1)
            if k == SESSION_COOKIE:
                return v
    return ""

def _session_row(conn, environ, role):
    token = _cookie_token(environ)
    if not token:
        return None
    token_hash = hashlib.sha256(token.encode()).hexdigest()
    row = conn.execute("SELECT * FROM sessions WHERE token_hash=? AND role=?",
                       (token_hash, role)).fetchone()
    if not row:
        return None
    try:
        if datetime.fromisoformat(row["expires"]) < now():
            conn.execute("DELETE FROM sessions WHERE token_hash=?", (token_hash,)); conn.commit()
            return None
    except Exception:
        return None
    return dict(row)

def session_account(conn, environ, role):
    row = _session_row(conn, environ, role)
    if not row:
        return None
    table = "patient_accounts" if role == "patient" else "hospital_accounts"
    acct = conn.execute(f"SELECT * FROM {table} WHERE id=?", (row["account_id"],)).fetchone()
    return dict(acct) if acct else None

def doctor_context_hospital(conn, mode, hospital_acct):
    """Hospital whose doctors/queue the doctor page uses.

    Live = logged-in hospital. Demo = demo hospital sample queue (still needs
    hospital login; unlock uses the logged-in hospital password).
    """
    return demo_hospital(conn) if mode == "demo" else hospital_acct

def doctor_lock_info(conn, environ, hospital_acct):
    """Current doctor lock for this hospital session, or None.

    Returns {mode, hospital_id, doctor_id, doctor}. A stale lock (doctor
    removed by reception) is cleared so the doctor can select again.
    """
    if not hospital_acct:
        return None
    row = _session_row(conn, environ, "hospital")
    if not row or row.get("account_id") != hospital_acct["id"]:
        return None
    mode = row.get("doctor_lock_mode")
    hospital_id = row.get("doctor_lock_hospital_id")
    doctor_id = row.get("doctor_lock_doctor_id")
    if mode not in ("demo", "live") or hospital_id in (None, "") or doctor_id in (None, ""):
        return None
    try:
        doctor = get_doctor(conn, mode, doctor_id, hospital_id)
    except (ValueError, TypeError):
        conn.execute("UPDATE sessions SET doctor_lock_mode=NULL, "
                     "doctor_lock_hospital_id=NULL, doctor_lock_doctor_id=NULL "
                     "WHERE token_hash=?", (row["token_hash"],))
        conn.commit()
        return None
    return {"mode": mode, "hospital_id": int(hospital_id),
            "doctor_id": int(doctor_id), "doctor": doctor}

def set_doctor_lock(conn, environ, hospital_acct, mode, context_hospital, doctor_id):
    """First select 'I am Dr X': lock this session to that doctor only."""
    if not hospital_acct or not context_hospital:
        raise ValueError("Hospital login needed")
    existing = doctor_lock_info(conn, environ, hospital_acct)
    doctor = get_doctor(conn, mode, doctor_id, context_hospital["id"])
    if existing:
        if (existing["mode"] == mode
                and existing["hospital_id"] == int(context_hospital["id"])
                and existing["doctor_id"] == doctor["id"]):
            return existing
        raise ValueError(
            f"This screen is locked to {existing['doctor']['name']}. "
            "Enter hospital password to unlock before changing doctor.")
    row = _session_row(conn, environ, "hospital")
    if not row:
        raise ValueError("Hospital login needed")
    conn.execute("UPDATE sessions SET doctor_lock_mode=?, "
                 "doctor_lock_hospital_id=?, doctor_lock_doctor_id=? "
                 "WHERE token_hash=?",
                 (mode, int(context_hospital["id"]), doctor["id"], row["token_hash"]))
    conn.commit()
    return {"mode": mode, "hospital_id": int(context_hospital["id"]),
            "doctor_id": doctor["id"], "doctor": doctor}

def clear_doctor_lock(conn, environ, hospital_acct, password):
    """Changing doctor / returning to admin needs the hospital password."""
    if not hospital_acct:
        raise ValueError("Hospital login needed")
    if not verify_password(password or "", hospital_acct["password_hash"]):
        raise ValueError("Wrong hospital password. Doctor lock is still on.")
    row = _session_row(conn, environ, "hospital")
    if row:
        conn.execute("UPDATE sessions SET doctor_lock_mode=NULL, "
                     "doctor_lock_hospital_id=NULL, doctor_lock_doctor_id=NULL "
                     "WHERE token_hash=?", (row["token_hash"],))
        conn.commit()

def delete_session(conn, environ):
    token = _cookie_token(environ)
    if token:
        conn.execute("DELETE FROM sessions WHERE token_hash=?",
                     (hashlib.sha256(token.encode()).hexdigest(),))
        conn.commit()

def session_cookie_header(environ, token):
    secure = "; Secure" if (environ.get("HTTPS") == "on" or
              environ.get("HTTP_X_FORWARDED_PROTO") == "https") else ""
    return (f"{SESSION_COOKIE}={token}; Path=/; HttpOnly; SameSite=Lax; "
            f"Max-Age={SESSION_DAYS * 86400}{secure}")

def clear_cookie_header(environ):
    secure = "; Secure" if (environ.get("HTTPS") == "on" or
              environ.get("HTTP_X_FORWARDED_PROTO") == "https") else ""
    return f"{SESSION_COOKIE}=; Path=/; HttpOnly; SameSite=Lax; Max-Age=0{secure}"

def travel_from_distance(km):
    return max(1, round(float(km) * 3))  # approx 3 min/km city traffic

def avg_consult_mins(conn, mode, day, doctor_id=None, hospital_id=None):
    q = ("SELECT served_start, completed FROM patients WHERE mode=? AND day=? "
         "AND status='done' AND served_start IS NOT NULL AND completed IS NOT NULL")
    args = [mode, day]
    if doctor_id not in (None, ""):
        q += " AND doctor_id=?"; args.append(int(doctor_id))
    if hospital_id not in (None, ""):
        q += " AND hospital_id=?"; args.append(int(hospital_id))
    rows = conn.execute(q, args).fetchall()
    durations = []
    for r in rows:
        try:
            d = (datetime.fromisoformat(r["completed"]) - datetime.fromisoformat(r["served_start"])).total_seconds() / 60
            if 1 <= d <= 60:
                durations.append(d)
        except Exception:
            pass
    return round(sum(durations) / len(durations), 1) if durations else 7

def queue_state(conn, mode, day=None, doctor_id=None, hospital_id=None):
    """Scoped queue: doctor_id and/or hospital_id restrict doctors+patients."""
    day = day or today_str()
    doctor = None
    if doctor_id not in (None, ""):
        doctor = get_doctor(conn, mode, doctor_id, hospital_id)  # raises cross-hospital
        hospital_id = doctor.get("hospital_id", hospital_id)
    docs = ensure_doctors(conn, mode, hospital_id) if hospital_id not in (None, "") \
        else list_doctors(conn, mode)
    q = ("""SELECT p.*, d.name AS doctor_name, d.specialty AS doctor_specialty,
            h.hospital_name AS hospital_name, h.slug AS hospital_slug, h.area AS hospital_area
            FROM patients p LEFT JOIN doctors d ON d.id=p.doctor_id
            LEFT JOIN hospital_accounts h ON h.id=p.hospital_id
            WHERE p.mode=? AND p.day=?""")
    args = [mode, day]
    if hospital_id not in (None, ""):
        q += " AND p.hospital_id=?"; args.append(int(hospital_id))
    if doctor:
        q += " AND p.doctor_id=?"; args.append(doctor["id"])
    q += " ORDER BY p.doctor_id, p.token"
    rows = [dict(r) for r in conn.execute(q, args)]
    serving = next((r for r in rows if r["status"] == "serving"), None)
    waiting = [r for r in rows if r["status"] == "waiting"]
    hospital = None
    if hospital_id not in (None, ""):
        row = conn.execute("SELECT * FROM hospital_accounts WHERE id=?", (int(hospital_id),)).fetchone()
        hospital = dict(row) if row else None
    return {"rows": rows, "serving": serving, "waiting": waiting,
            "doctor": doctor, "doctors": docs, "hospital": hospital,
            "avg": avg_consult_mins(conn, mode, day, doctor["id"] if doctor else None, hospital_id),
            "today_total": len(rows),
            "fees_pending": sum(1 for r in rows if r["fee"] == "pending" and r["status"] not in ("absent", "cancelled"))}

def calc_for(patient, state, at=None):
    at = at or now()
    ahead = sum(1 for r in state["waiting"] if r["token"] < patient["token"])
    if state["serving"] and state["serving"]["token"] != patient["token"]:
        ahead += 1
    if patient["status"] == "serving":
        ahead = 0
    wait = round(ahead * state["avg"])
    turn = at + timedelta(minutes=wait)
    travel = patient["travel_mins"] or 0
    leave = turn - timedelta(minutes=travel)
    return {"ahead": ahead, "wait_mins": wait, "turn": turn, "leave": leave,
            "come_now": patient["source"] == "home" and patient["status"] == "waiting" and (at >= leave or ahead <= 2)}

def confirmation_text(p, c, state):
    serving = state["serving"]["token"] if state["serving"] else "not started yet"
    lines = [
        f"Hello {p['name']},",
        "Your clinic token is confirmed.",
        "Your waiting room is now your home.",
        f"Token number: {p['token']}",
        f"Hospital: {hospital_label({'hospital_name': p.get('hospital_name'), 'area': p.get('hospital_area')}) if p.get('hospital_name') else hospital_label(state.get('hospital'))}",
        f"Doctor: {doctor_label(p) if p.get('doctor_name') else doctor_label(state.get('doctor'))}",
        f"Now serving: token {serving}" if state["serving"] else "Now serving: not started yet",
        f"Patients ahead of you: {c['ahead']}",
        f"Approx your turn: {fmt_time(c['turn'])}",
        f"Your distance from clinic: {p['distance_km']:g} km",
        f"Travel time approx: {p['travel_mins']} mins",
        f"Please leave home by: {fmt_time(c['leave'])}",
        "Live queue tracking: keep the Clinic Token Queue page open on your phone - it shows the now-serving token, your approx turn time and leave-home time, and refreshes itself.",
        f"Track your token number {p['token']} there.",
        "Times are approximate and can change if the doctor takes longer.",
        "Wait at home, come when your turn.",
        "Thank you!",
    ]
    return "\n".join(lines)

def confirmation_html(p, c, state):
    text_lines = confirmation_text(p, c, state).split("\n")
    rows = ""
    for line in text_lines[3:12]:  # token, hospital, doctor, now serving ... leave home; labels bold
        label, _, value = line.partition(":")
        rows += f"<tr><td style='padding:6px 10px;color:#0f766e'><b>{html.escape(label)}:</b></td><td style='padding:6px 10px'>{html.escape(value.strip())}</td></tr>"
    return f"""<div style="font-family:Arial,sans-serif;max-width:480px;margin:auto;border:2px solid #14b8a6;border-radius:16px;overflow:hidden">
<div style="background:linear-gradient(135deg,#0f766e,#2dd4bf);color:#fff;padding:18px;text-align:center">
<div style="font-size:15px">Hello {html.escape(p['name'])}, your clinic token is confirmed</div>
<div style="font-size:13px;opacity:.9">Your waiting room is now your home</div>
<div style="background:#fff;color:#0f766e;width:84px;height:84px;border-radius:50%;margin:14px auto 4px;font-size:34px;font-weight:bold;line-height:84px">{p['token']}</div>
<div>Token number</div></div>
<div style="background:#ccfbf1;padding:12px;text-align:center;font-size:18px">Please leave home by: <b>{fmt_time(c['leave'])}</b></div>
<div style="padding:10px;text-align:center;color:#115e59">Booked &rarr; Leave home &rarr; Your turn ({fmt_time(c['turn'])})</div>
<table style="width:100%;border-collapse:collapse">{rows}</table>
<p style="padding:12px;color:#334155">Live queue tracking: keep the Clinic Token Queue page open on your phone. Track token {p['token']} there.<br>
Times are approximate and can change if the doctor takes longer.<br><b>Wait at home, come when your turn.</b><br>Thank you!</p></div>"""

def whatsapp_text(p, c, state):
    """Confirmation for WhatsApp with left-side labels bold (*label:*)."""
    if p["source"] != "home":
        hosp = (hospital_label({"hospital_name": p.get("hospital_name"),
                                "area": p.get("hospital_area")})
                if p.get("hospital_name") else hospital_label(state.get("hospital")))
        return (f"Hello {p['name']}, your clinic token is confirmed.\n"
                f"*Token number:* {p['token']}\n*Hospital:* {hosp}\n*Doctor:* {doctor_label(p)}\n"
                "You are at clinic. Please wait for your turn.")
    out = []
    for line in confirmation_text(p, c, state).split("\n"):
        label, sep, value = line.partition(":")
        if sep and len(label) <= 32 and not label.startswith("Hello"):
            out.append(f"*{label}:*{value}")
        else:
            out.append(line)
    return "\n".join(out)

def _safe_provider_error(body, key=""):
    """Short provider error text for display; never include the API key."""
    text = ""
    if body:
        try:
            data = json.loads(body)
            if isinstance(data, dict):
                text = str(data.get("message") or data.get("error") or data.get("code") or "")
            if not text:
                text = str(body)
        except Exception:
            text = str(body)
    text = " ".join(text.split())[:200]
    if key:
        text = text.replace(key, "[key hidden]")
    return text

def _post_email(provider, url, payload, headers, key, email, opener=None):
    req = urllib.request.Request(url, data=json.dumps(payload).encode(),
        headers={**headers, "Content-Type": "application/json", "Accept": "application/json",
                 "User-Agent": "ClinicTokenQueue/1.0 (+https://clinic-token-queue.onrender.com)"}, method="POST")
    try:
        open_fn = opener or urllib.request.urlopen
        with open_fn(req, timeout=15) as resp:
            status = getattr(resp, "status", 200)
            body = resp.read().decode(errors="replace") if hasattr(resp, "read") else ""
        if 200 <= status < 300:
            return True, f"Confirmation mail sent to {email}"
        detail = _safe_provider_error(body, key)
        return False, f"Mail failed ({provider} status {status})" + (f": {detail}" if detail else "")
    except urllib.error.HTTPError as e:
        try:
            body = e.read().decode(errors="replace") if e.fp else ""
        except Exception:
            body = ""
        detail = _safe_provider_error(body, key)
        return False, f"Mail failed ({provider} status {e.code})" + (f": {detail}" if detail else ". Check API key / verified sender.")
    except Exception as e:
        return False, f"Mail failed: {_safe_provider_error(str(e), key)}"

def _send_gmail(p, subject, text_body, html_body, gmail_user, app_password, from_name, smtp_factory=None):
    msg = EmailMessage()
    msg["From"] = formataddr((from_name, gmail_user))
    msg["To"] = formataddr((p["name"], p["email"]))
    msg["Subject"] = subject
    msg.set_content(text_body)
    msg.add_alternative(html_body, subtype="html")
    factory = smtp_factory or smtplib.SMTP_SSL
    try:
        with factory("smtp.gmail.com", 465, timeout=20) as server:
            server.login(gmail_user, app_password)
            server.send_message(msg)
        return True, f"Confirmation mail sent to {p['email']}"
    except Exception as e:
        detail = _safe_provider_error(str(e), app_password)
        if app_password:
            detail = detail.replace(app_password, "[password hidden]")
        hint = " Check GMAIL_USER / App Password (2-Step Verification on, App Password not Gmail password)." if isinstance(e, smtplib.SMTPAuthenticationError) else ""
        return False, f"Mail failed (Gmail SMTP): {detail}{hint}" if detail else f"Mail failed (Gmail SMTP).{hint}"

def send_confirmation_email(p, c, state, opener=None, smtp_factory=None):
    """Return (ok, message). Gmail SMTP first, Brevo/Resend fallback. Only ok after send."""
    if not p.get("email"):
        return False, "No email given"
    subject = f"Token {p['token']} confirmed - leave home by {fmt_time(c['leave'])}"
    html_body = confirmation_html(p, c, state)
    text_body = confirmation_text(p, c, state)
    from_name = os.environ.get("MAIL_FROM_NAME", "").strip() or "Clinic Token Queue"

    gmail_user = os.environ.get("GMAIL_USER", "").strip()
    gmail_pw = os.environ.get("GMAIL_APP_PASSWORD", "").replace(" ", "").strip()
    if gmail_user and gmail_pw:
        return _send_gmail(p, subject, text_body, html_body, gmail_user, gmail_pw, from_name, smtp_factory)

    brevo_key = os.environ.get("BREVO_API_KEY", "").strip()
    from_email = os.environ.get("MAIL_FROM_EMAIL", "").strip()
    if brevo_key and from_email:
        payload = {
            "sender": {"name": from_name, "email": from_email},
            "to": [{"email": p["email"], "name": p["name"]}],
            "subject": subject, "htmlContent": html_body, "textContent": text_body,
        }
        return _post_email("Brevo", "https://api.brevo.com/v3/smtp/email", payload,
                           {"api-key": brevo_key}, brevo_key, p["email"], opener)

    resend_key = os.environ.get("RESEND_API_KEY", "").strip()
    mail_from = os.environ.get("MAIL_FROM", "").strip()
    if resend_key and mail_from:
        payload = {"from": mail_from, "to": [p["email"]], "subject": subject,
                   "html": html_body, "text": text_body}
        return _post_email("Resend", "https://api.resend.com/emails", payload,
                           {"Authorization": f"Bearer {resend_key}"}, resend_key, p["email"], opener)

    return False, "Automatic mail not connected yet (GMAIL_USER / GMAIL_APP_PASSWORD not set on server)"

def book_patient(conn, mode, name, phone, email="", distance_km=5, travel_mins=None, source="home", doctor_id=None, hospital_id=None):
    name = (name or "").strip(); phone = _clean_phone(phone)
    email = (email or "").strip()
    if not name:
        raise ValueError("Name is required")
    if not MOBILE_RE.match(phone):
        raise ValueError("Enter 10 digit mobile number")
    if email and not EMAIL_RE.match(email):
        raise ValueError("Enter correct email")
    try:
        distance_km = float(distance_km or 0)
    except (TypeError, ValueError):
        raise ValueError("Enter correct distance km")
    if distance_km < 0 or distance_km > 500:
        raise ValueError("Enter correct distance km")
    if source == "walkin":
        distance_km, travel_mins = 0, 0
    elif travel_mins in (None, ""):
        travel_mins = travel_from_distance(distance_km)
    day = today_str()
    if hospital_id in (None, "") and mode == "demo":
        demo = demo_hospital(conn)
        hospital_id = demo["id"] if demo else None
    doctor = get_doctor(conn, mode, doctor_id, hospital_id)  # raises cross-hospital
    if doctor_on_leave(doctor):
        raise ValueError(f"{doctor['name']} is on leave today. Please select another doctor.")
    hospital_id = doctor.get("hospital_id", hospital_id)
    token = (conn.execute("SELECT COALESCE(MAX(token),0) FROM patients WHERE mode=? AND day=? AND doctor_id=?",
                          (mode, day, doctor["id"])).fetchone()[0] or 0) + 1
    cur = conn.execute("INSERT INTO patients(token,day,mode,name,phone,email,distance_km,travel_mins,source,created,doctor_id,hospital_id) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
        (token, day, mode, name, phone, email, distance_km, int(travel_mins), source, now().isoformat(), doctor["id"], hospital_id))
    conn.commit()
    p = dict(conn.execute("""SELECT p.*, d.name AS doctor_name, d.specialty AS doctor_specialty,
                             h.hospital_name AS hospital_name, h.slug AS hospital_slug, h.area AS hospital_area
                             FROM patients p LEFT JOIN doctors d ON d.id=p.doctor_id
                             LEFT JOIN hospital_accounts h ON h.id=p.hospital_id WHERE p.id=?""",
                          (cur.lastrowid,)).fetchone())
    state = queue_state(conn, mode, day, doctor["id"], hospital_id)
    c = calc_for(p, state)
    mail_msg = ""
    if email and source == "home":
        ok, mail_msg = send_confirmation_email(p, c, state)
        conn.execute("UPDATE patients SET mail_status=? WHERE id=?", (("sent: " if ok else "failed: ") + mail_msg, p["id"]))
        conn.commit(); p["mail_status"] = mail_msg
    return p, c, state, mail_msg

def seed_demo(conn):
    day = today_str()
    demo = demo_hospital(conn)
    if demo and conn.execute("SELECT COUNT(*) FROM patients WHERE mode='demo' AND day=? AND hospital_id=?",
                             (day, demo["id"])).fetchone()[0]:
        return
    demo = demo_hospital(conn)
    docs = ensure_doctors(conn, "demo", demo["id"] if demo else None)
    # Sample patients spread across doctors; each doctor has own token numbers.
    # Dr. Rao: tokens 1-6 (5 serving), others start at token 1.
    sample = [
        (0, "Ravi", "done"), (0, "Sunita", "done"), (0, "Imran", "done"),
        (0, "Divya", "done"), (0, "Kiran", "serving"), (0, "Anita", "waiting"),
        (1, "Manoj", "serving"), (1, "Latha", "waiting"),
        (2, "Arun", "waiting"), (3, "Vijay", "waiting"), (4, "Meera", "waiting"),
    ]
    counters = {}
    for idx, (di, n, status) in enumerate(sample, 1):
        doc = docs[min(di, len(docs) - 1)]
        counters[doc["id"]] = counters.get(doc["id"], 0) + 1
        conn.execute("INSERT INTO patients(token,day,mode,name,phone,email,distance_km,travel_mins,source,status,fee,created,served_start,doctor_id,hospital_id) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (counters[doc["id"]], day, "demo", n, f"90000000{idx:02d}", "", 5, 15, "home", status,
             "paid" if idx % 2 else "pending", now().isoformat(),
             now().isoformat() if status == "serving" else None, doc["id"],
             demo["id"] if demo else doc.get("hospital_id")))
    conn.commit()

def do_action(conn, mode, action, token=None, doctor_id=None, hospital_id=None):
    day = today_str(); ts = now().isoformat()
    if action == "reset_demo":
        demo = demo_hospital(conn)
        if hospital_id not in (None, "") and demo and int(hospital_id) != demo["id"]:
            raise ValueError("Only the demo hospital can reset the demo queue")
        if demo:
            conn.execute("DELETE FROM patients WHERE mode='demo' AND day=? AND hospital_id=?",
                         (day, demo["id"]))
        conn.commit(); seed_demo(conn); return
    doctor = get_doctor(conn, mode, doctor_id, hospital_id)  # raises cross-hospital
    if action in ("next", "complete_next", "absent_next"):
        serving = conn.execute("SELECT * FROM patients WHERE mode=? AND day=? AND doctor_id=? AND status='serving'",
                               (mode, day, doctor["id"])).fetchone()
        if serving:
            new = "absent" if action == "absent_next" else "done"
            conn.execute("UPDATE patients SET status=?, completed=? WHERE id=?", (new, ts, serving["id"]))
        if action != "complete_next":
            nxt = conn.execute("SELECT * FROM patients WHERE mode=? AND day=? AND doctor_id=? AND status='waiting' ORDER BY token LIMIT 1",
                               (mode, day, doctor["id"])).fetchone()
            if nxt:
                conn.execute("UPDATE patients SET status='serving', served_start=? WHERE id=?", (ts, nxt["id"]))
        # complete_next only clears the room; doctor taps Next to call
        conn.commit(); return
    if token:
        row = conn.execute("SELECT * FROM patients WHERE mode=? AND day=? AND doctor_id=? AND token=?",
                           (mode, day, doctor["id"], int(token))).fetchone()
        if not row: return
        if action == "toggle_fee":
            conn.execute("UPDATE patients SET fee=? WHERE id=?", ("paid" if row["fee"] == "pending" else "pending", row["id"]))
        elif action == "absent":
            conn.execute("UPDATE patients SET status='absent' WHERE id=?", (row["id"],))
        elif action == "recall":
            conn.execute("UPDATE patients SET status='waiting' WHERE id=?", (row["id"],))
        conn.commit()

def cancel_patient_token(conn, mode, hospital_id, doctor_id, token, phone):
    """Patient cancels own token (mobile must match). Queue updates at once:
    waiting count drops; cancelling the serving token calls the next patient."""
    phone = _clean_phone(phone)
    if not _valid_mobile(phone):
        raise ValueError("Enter 10 digit mobile number")
    doctor = get_doctor(conn, mode, doctor_id, hospital_id)
    try:
        token_no = int(token)
    except (TypeError, ValueError):
        raise ValueError("Token not found for this mobile number")
    row = conn.execute(
        "SELECT * FROM patients WHERE mode=? AND day=? AND hospital_id=? "
        "AND doctor_id=? AND token=? AND phone=?",
        (mode, today_str(), int(hospital_id), doctor["id"], token_no, phone)).fetchone()
    if not row:
        raise ValueError("Token not found for this mobile number")
    if row["status"] not in ("waiting", "serving"):
        raise ValueError(f"Token {token_no} is {row['status']}, cannot cancel now")
    was_serving = row["status"] == "serving"
    conn.execute("UPDATE patients SET status='cancelled', completed=? WHERE id=?",
                 (now().isoformat(), row["id"]))
    if was_serving:
        nxt = conn.execute(
            "SELECT * FROM patients WHERE mode=? AND day=? AND hospital_id=? "
            "AND doctor_id=? AND status='waiting' ORDER BY token LIMIT 1",
            (mode, today_str(), int(hospital_id), doctor["id"])).fetchone()
        if nxt:
            conn.execute("UPDATE patients SET status='serving', served_start=? WHERE id=?",
                         (now().isoformat(), nxt["id"]))
    conn.commit()
    return dict(conn.execute("SELECT * FROM patients WHERE id=?", (row["id"],)).fetchone())

CSS = """*{box-sizing:border-box}html{-webkit-text-size-adjust:100%}
body{font-family:system-ui,-apple-system,'Segoe UI',Arial;margin:0;color:#0f2e2b;
background:linear-gradient(180deg,#e6fff8 0,#f4fffc 220px,#eefaf7 100%);min-height:100vh}
.wrap{max-width:520px;margin:auto;padding:10px 12px 22px}
header{display:flex;align-items:center;gap:10px;padding:4px 2px 2px}
.logo{width:38px;height:38px;flex:0 0 38px;border-radius:12px;display:grid;place-items:center;
background:linear-gradient(140deg,#0f766e,#14b8a6);color:#fff;font-size:20px;font-weight:800;
box-shadow:0 6px 16px rgba(15,118,110,.28)}
h1{font-size:18px;line-height:1.15;margin:0;letter-spacing:-.2px}
.subtitle{font-size:12.5px;color:#3f6f6a;margin-top:2px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.card{background:#fff;border:1px solid #d7f2ec;border-radius:16px;padding:12px;margin:8px 0;
box-shadow:0 4px 18px rgba(15,80,75,.06)}
label{font-size:12.5px;font-weight:650;color:#28554f}
input,select{box-sizing:border-box;width:100%;min-width:0;max-width:100%;min-height:44px;padding:10px 11px;border:1px solid #bfe8df;border-radius:11px;
margin:3px 0 8px;font-size:16px;background:#fbfffe;color:#0f2e2b}
input:focus,select:focus{outline:2px solid #5eead4;outline-offset:1px;border-color:#14b8a6}
.grid{display:grid;grid-template-columns:minmax(0,1fr) minmax(0,1fr);gap:8px}
.timegrid{align-items:start}
.timefield{min-width:0}
.timefield label{display:flex;align-items:center;min-height:18px;line-height:1.25;white-space:nowrap}
.timefield input[type=time]{-webkit-appearance:none;appearance:none;display:block;width:100%;min-width:0;max-width:100%;
height:48px;min-height:48px;margin:3px 0 8px;padding:10px;text-align:left}
button,.btn{background:linear-gradient(140deg,#0f766e,#0d9488);color:#fff;border:0;min-height:44px;
padding:10px 14px;border-radius:12px;font-weight:700;font-size:14px;cursor:pointer;
text-decoration:none;display:inline-flex;align-items:center;justify-content:center;text-align:center;
box-shadow:0 4px 12px rgba(15,118,110,.18)}
button:active,.btn:active{transform:scale(.985)}
.btn2{background:#e0f7f2;color:#0b5f57;box-shadow:none}
.big{font-size:27px;font-weight:800;letter-spacing:-.4px;margin:2px 0}
.alert{background:#fef3c7;border-color:#f59e0b}
nav{display:flex;gap:6px;margin:8px 0}nav a{flex:1;min-height:40px;padding:8px 6px;font-size:13px}
nav.hospnav{display:grid;grid-template-columns:repeat(3,1fr)}nav.hospnav a{min-width:0;font-size:12px;line-height:1.25;overflow-wrap:anywhere;text-align:center;display:flex;align-items:center;justify-content:center}
.histcounts{display:grid;grid-template-columns:repeat(3,1fr);gap:7px;margin:10px 0}.histcounts .hc{background:#151a0d;border:1px solid #2b331c;border-radius:14px;padding:9px 4px;text-align:center}.histcounts .hc b{display:block;font-size:20px;color:#b8f135}.histcounts .hc span{font-size:11px;color:#c9d4ae}
.row{display:flex;justify-content:space-between;gap:8px;align-items:center;padding:7px 0;border-bottom:1px solid #e2f3ef}
.small{font-size:12.5px;color:#3f6f6a;line-height:1.4}.ok{color:#15803d;font-weight:700}.err{color:#b91c1c;font-weight:700}
.chips{display:flex;flex-wrap:wrap;gap:6px;margin:6px 0}.chips a,.chips button{padding:8px 11px;font-size:13px;min-height:40px}
h3{margin:2px 0 8px;font-size:15.5px}.docline{padding:5px 0;border-bottom:1px solid #e2f3ef;font-size:13.5px}
.rolegrid{display:grid;grid-template-columns:1fr;gap:9px;margin:8px 0}
.rolecard{display:flex;align-items:center;gap:12px;min-height:96px;padding:14px 14px;border-radius:18px;
color:#fff;text-decoration:none;text-align:left;box-shadow:0 10px 24px rgba(10,70,90,.18)}
.rolecard .icon{width:48px;height:48px;flex:0 0 48px;border-radius:50%;display:grid;place-items:center;
background:rgba(255,255,255,.22);font-size:24px;line-height:1}
.rolecard .txt{flex:1;min-width:0}.rolecard b{display:block;font-size:17px;line-height:1.2}
.rolecard span.desc{display:block;font-size:13px;opacity:.94;margin-top:3px;
white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.rolecard .arrow{font-size:26px;font-weight:300;opacity:.9}
.patientcard{background:linear-gradient(135deg,#0f766e,#14b8a6)}
.hospitalcard{background:linear-gradient(135deg,#1d4ed8,#0ea5e9)}
.receptioncard{background:linear-gradient(135deg,#7c3aed,#a855f7)}
.doctorcard{background:linear-gradient(135deg,#be185d,#f43f5e)}
.steps{display:grid;grid-template-columns:1fr auto 1fr auto 1fr;align-items:stretch;gap:5px;margin:10px 0 4px}
.step{background:#fff;border:1px solid #d7f2ec;border-radius:13px;padding:9px 5px;text-align:center;
font-size:12px;font-weight:650;color:#14532d;box-shadow:0 3px 12px rgba(15,80,75,.05)}
.step .n{display:grid;place-items:center;width:22px;height:22px;margin:0 auto 4px;border-radius:50%;
background:#ccfbf1;color:#0f766e;font-size:12px;font-weight:800}
.steparrow{align-self:center;color:#14b8a6;font-weight:800}
.modetoggle{display:inline-flex;gap:3px;margin:8px 0 2px;background:#d9f4ee;padding:3px;border-radius:999px}
.modetoggle a{min-height:34px;padding:7px 16px;font-size:13px;border-radius:999px;box-shadow:none}
.togglewrap{text-align:center}
.qr{text-align:center}.qr svg{width:320px;height:320px;max-width:82vw}
.hospitallink{word-break:break-all;font-weight:700;font-size:13.5px}.hospname{font-size:16px;font-weight:800}
.sharebtns{display:flex;flex-wrap:wrap;gap:6px;margin:8px 0}
.sharebtns a,.sharebtns button{flex:1 1 30%;padding:9px 6px;font-size:13px}
#copy-link-status{min-height:17px;margin:2px 0 0}
.feat{display:flex;gap:10px;align-items:center;padding:8px 0;border-bottom:1px solid #e2f3ef}
.feat:last-child{border-bottom:0}.feat .fi{width:34px;height:34px;flex:0 0 34px;border-radius:10px;
display:grid;place-items:center;background:#e0f7f2;font-size:17px}
.feat b{display:block;font-size:13.5px}.feat span{font-size:12px;color:#3f6f6a}
details summary{cursor:pointer;padding:6px 0;font-weight:650}
/* soft 3D animations: CSS only, transform/opacity, phone-light */
body{overflow-x:hidden}
.blobs{position:fixed;inset:0;overflow:hidden;pointer-events:none;z-index:0}
.blob{position:absolute;border-radius:46% 54% 58% 42%/52% 44% 56% 48%;opacity:.45;
will-change:transform;animation:blobfloat 10s ease-in-out infinite alternate}
.blob.b1{width:170px;height:170px;left:-70px;top:-50px;
background:radial-gradient(circle at 32% 28%,#99f6e4,#14b8a6 72%)}
.blob.b2{width:130px;height:130px;right:-55px;top:150px;animation-duration:12s;animation-delay:-4s;
background:radial-gradient(circle at 32% 28%,#bae6fd,#38bdf8 74%)}
.blob.b3{width:100px;height:100px;left:-40px;bottom:60px;animation-duration:11s;animation-delay:-7s;
background:radial-gradient(circle at 32% 28%,#fbcfe8,#f472b6 76%);opacity:.32}
@keyframes blobfloat{from{transform:translate3d(0,0,0) rotate(0deg) scale(1)}
to{transform:translate3d(16px,22px,0) rotate(14deg) scale(1.07)}}
.wrap{position:relative;z-index:1}
.logo{animation:logofloat 3.4s ease-in-out infinite;
box-shadow:0 8px 18px rgba(15,118,110,.32),inset 0 2px 3px rgba(255,255,255,.55),inset 0 -4px 7px rgba(0,0,0,.16)}
@keyframes logofloat{0%,100%{transform:perspective(300px) rotateX(6deg) rotateY(-8deg) translateY(0)}
50%{transform:perspective(300px) rotateX(-5deg) rotateY(8deg) translateY(-3px)}}
@keyframes fadeup{from{opacity:0;transform:translateY(14px)}to{opacity:1;transform:translateY(0)}}
.card{animation:fadeup .45s ease both}
.wrap>.card:nth-of-type(3){animation-delay:.05s}.wrap>.card:nth-of-type(4){animation-delay:.11s}
.wrap>.card:nth-of-type(5){animation-delay:.17s}.wrap>.card:nth-of-type(6){animation-delay:.23s}
.rolegrid{perspective:700px}
.rolecard{position:relative;overflow:hidden;transform-style:preserve-3d;
transition:transform .18s ease,box-shadow .18s ease;animation:fadeup .5s ease both;
box-shadow:0 14px 28px rgba(10,70,90,.22),inset 0 2px 3px rgba(255,255,255,.45),inset 0 -8px 14px rgba(0,0,0,.14)}
.rolecard:nth-child(2){animation-delay:.09s}
.rolecard::after,button::after,.btn::after{content:"";position:absolute;top:0;left:-70%;width:45%;height:100%;
background:linear-gradient(100deg,transparent,rgba(255,255,255,.38),transparent);
transform:skewX(-18deg);transition:left .55s ease;pointer-events:none}
@media(hover:hover){.rolecard:hover{transform:translateY(-3px) rotateX(2.5deg);
box-shadow:0 20px 34px rgba(10,70,90,.26),inset 0 2px 3px rgba(255,255,255,.5),inset 0 -8px 14px rgba(0,0,0,.14)}
.rolecard:hover::after,button:hover::after,.btn:hover::after{left:125%}}
.rolecard:active{transform:scale(.98)}
.rolecard .icon{background:radial-gradient(circle at 32% 26%,rgba(255,255,255,.65),rgba(255,255,255,.18) 68%);
box-shadow:0 8px 16px rgba(0,0,0,.18),inset 0 2px 4px rgba(255,255,255,.7),inset 0 -5px 8px rgba(0,0,0,.14);
animation:iconfloat 3s ease-in-out infinite;transform:translateZ(22px)}
.rolecard:nth-child(2) .icon{animation-delay:-1.5s}
@keyframes iconfloat{0%,100%{transform:translateZ(22px) translateY(0) rotate(-2deg)}
50%{transform:translateZ(22px) translateY(-4px) rotate(3deg)}}
.rolecard .arrow{transition:transform .18s ease}.rolecard:active .arrow{transform:translateX(3px)}
button,.btn{position:relative;overflow:hidden;transition:transform .14s ease,box-shadow .14s ease}
button:active,.btn:active{transform:scale(.96)}
.step .n{box-shadow:0 5px 10px rgba(20,184,166,.28),inset 0 2px 3px #fff;
animation:stepbounce 2.4s ease-in-out infinite}
.step:nth-of-type(3) .n{animation-delay:.35s}.step:nth-of-type(5) .n{animation-delay:.7s}
@keyframes stepbounce{0%,100%{transform:translateY(0)}50%{transform:translateY(-4px)}}
.feat .fi{background:radial-gradient(circle at 32% 26%,#fff,#ccfbf1 72%);
box-shadow:0 6px 12px rgba(15,118,110,.16),inset 0 -4px 6px rgba(15,118,110,.12)}
.livedot{display:inline-block;width:8px;height:8px;border-radius:50%;background:#22c55e;
margin-right:5px;vertical-align:1px;animation:livepulse 1.6s ease-out infinite}
@keyframes livepulse{0%{box-shadow:0 0 0 0 rgba(34,197,94,.45)}100%{box-shadow:0 0 0 8px rgba(34,197,94,0)}}
.tokennum{display:inline-block;padding:2px 14px;border-radius:999px;color:#0b5f57;
background:radial-gradient(circle at 32% 24%,#fff,#99f6e4 78%);
box-shadow:0 8px 18px rgba(20,184,166,.3),inset 0 2px 3px #fff,inset 0 -5px 8px rgba(15,118,110,.18);
animation:tokenpop .65s cubic-bezier(.2,1.6,.4,1) both,pulsering 2s ease-out .7s infinite}
@keyframes tokenpop{0%{opacity:0;transform:scale(.55) rotateX(55deg)}100%{opacity:1;transform:scale(1) rotateX(0)}}
@keyframes pulsering{0%{box-shadow:0 8px 18px rgba(20,184,166,.3),0 0 0 0 rgba(20,184,166,.35)}
100%{box-shadow:0 8px 18px rgba(20,184,166,.3),0 0 0 12px rgba(20,184,166,0)}}
@keyframes slidein{from{opacity:0;transform:translateX(-12px)}to{opacity:1;transform:translateX(0)}}
.docline{animation:slidein .4s ease both}
.docline:nth-of-type(4){animation-delay:.06s}.docline:nth-of-type(5){animation-delay:.12s}
.docline:nth-of-type(6){animation-delay:.18s}.docline:nth-of-type(7){animation-delay:.24s}
.docline:nth-of-type(8){animation-delay:.3s}
#tokenpass{transform-origin:50% 0;animation:tokenflip .7s cubic-bezier(.2,1.35,.4,1) both;
border-color:#5eead4;box-shadow:0 16px 32px rgba(15,118,110,.18),inset 0 2px 3px #fff}
@keyframes tokenflip{0%{opacity:0;transform:perspective(700px) rotateX(-38deg) translateY(16px) scale(.96)}
100%{opacity:1;transform:perspective(700px) rotateX(0) translateY(0) scale(1)}}

/* Dashboard: clear sections, equal stats, neat queue */
.sectiontitle{display:flex;align-items:center;gap:7px;margin:14px 2px 6px;font-size:14px;font-weight:900;color:#0b5f57;white-space:nowrap}
.sectiontitle .small{margin-left:auto;font-weight:600;min-width:0;overflow:hidden;text-overflow:ellipsis}
.stats{display:grid;grid-template-columns:1fr 1fr 1fr;gap:8px;margin:8px 0}
.stat{border-radius:16px;padding:10px 6px;text-align:center;color:#fff;min-height:78px;box-sizing:border-box;
display:flex;flex-direction:column;justify-content:center;gap:2px;animation:fadeup .5s ease both;
box-shadow:0 12px 24px rgba(10,70,90,.20),inset 0 2px 3px rgba(255,255,255,.5),inset 0 -8px 14px rgba(0,0,0,.14)}
.stat:nth-child(2){animation-delay:.07s}.stat:nth-child(3){animation-delay:.14s}
.stat .slabel{font-size:10.5px;font-weight:800;letter-spacing:.4px;text-transform:uppercase;opacity:.92}
.stat .svalue{font-size:26px;font-weight:900;line-height:1.05}
.stat .ssub{font-size:10.5px;opacity:.92;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.stat.now{background:linear-gradient(145deg,#0f766e,#14b8a6)}
.stat.wait{background:linear-gradient(145deg,#1d4ed8,#0ea5e9)}
.stat.next{background:linear-gradient(145deg,#be185d,#f43f5e)}
.queuecard{padding:6px 12px 10px}
.docline{display:flex;align-items:center;gap:8px;padding:8px 0}
.docline .dinfo{flex:1;min-width:0}.docline .dinfo b{display:block;font-size:13.5px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.docline .dinfo span{display:block;font-size:11.5px;color:#3f6f6a;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.qpill{flex:0 0 auto;font-size:11.5px;font-weight:800;color:#0b5f57;background:#ccfbf1;
border-radius:999px;padding:5px 9px;box-shadow:inset 0 1px 2px #fff,0 4px 9px rgba(15,118,110,.14)}
.qpill.waitpill{color:#1e40af;background:#dbeafe}
.quickbook{border:2px solid #5eead4;box-shadow:0 16px 34px rgba(15,118,110,.18),inset 0 2px 3px #fff}
/* Quick Book: fewer taps, less scrolling */
.hospcompact{padding:9px 12px}.hospcompact summary{list-style:none;display:flex;justify-content:space-between;gap:8px;align-items:center;padding:0}
.hospcompact summary::-webkit-details-marker{display:none}
.hospcompact .hospname{font-size:14.5px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.hospcompact .more{font-size:12px;color:#0f766e;font-weight:700;flex:0 0 auto}
.hospcompact .hospdetails{margin-top:6px}
.nowcompact{padding:9px 12px}.nowrow{display:flex;align-items:center;gap:8px;flex-wrap:wrap}
.nowrow .big{font-size:20px}.nowcompact details{margin-top:2px}
.nowcompact summary{font-size:12.5px;color:#0f766e;padding:4px 0}
.quickbook{padding:12px}.quickhead{display:flex;justify-content:space-between;align-items:baseline;gap:8px}
.quickhead h3{font-size:18px;margin:0}.quickhead .small{white-space:nowrap}
.docchips{display:grid;grid-template-columns:1fr 1fr;gap:6px;margin:5px 0 8px}
.docchips>*,.grid>*{min-width:0}
.docchip{position:relative;display:block;cursor:pointer}
.docchip input{position:absolute;opacity:0;pointer-events:none;width:1px;height:1px;min-height:0;margin:0}
.docchip .chipbody{display:block;height:100%;box-sizing:border-box;padding:6px 9px;overflow:hidden;border:1.5px solid #bfe8df;
border-radius:13px;background:#fbfffe;transition:transform .14s ease,border-color .14s ease,background .14s ease}
.docchip b{display:block;font-size:13px;color:#0f2e2b;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.docchip span{display:block;font-size:11px;color:#3f6f6a;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.docchip.selected .chipbody,.docchip:has(input:checked) .chipbody{border-color:#0f766e;background:#ccfbf1;
box-shadow:0 6px 14px rgba(15,118,110,.16);transform:translateY(-1px)}
.docchip:active .chipbody{transform:scale(.98)}
.quickbook .grid input{margin-bottom:5px}.quickbook input{min-height:42px;padding:8px 10px;margin-bottom:6px}.quickbook button{min-height:42px}
.optdetails{margin:2px 0 6px}.optdetails summary{font-size:13px;color:#0f766e;padding:6px 0}
.locbtn{width:100%;min-height:52px!important;font-size:16px;font-weight:800;border-radius:14px}
#location-status{margin:5px 0 2px}
.exactloc{display:none;margin:8px 0;padding:12px;border:2px solid #14b8a6;border-radius:16px;
background:linear-gradient(145deg,#f0fdfa,#ecfeff);box-shadow:0 10px 22px rgba(15,118,110,.18),inset 0 2px 3px #fff}
.exactloc.show{display:block;animation:tokenpop .45s cubic-bezier(.2,1.5,.4,1) both}
.exactloc[hidden]{display:none!important}
.exactloc .loctitle{font-size:15px;font-weight:900;color:#0b5f57}
.exactloc .addr{font-size:16px;font-weight:800;line-height:1.35;color:#0f2e2b;margin:4px 0 2px;overflow-wrap:anywhere}
.exactloc .area{font-size:13px;font-weight:700;color:#0f766e;margin:0 0 3px}
.exactloc .coords{font-size:11.5px;color:#3f6f6a;overflow-wrap:anywhere}
.exactloc .locmeta{display:flex;justify-content:space-between;gap:8px;flex-wrap:wrap;margin-top:6px;font-size:13px;font-weight:700}
.exactloc a{color:#0f766e;font-weight:900}
/* Fixed Book bar sits outside card flow; page reserves its full height +
   bottom margin + safe-area below the last content, so nothing hides behind it */
/* Book Token button lives inside the Quick Book card (never fixed),
   so it can never cover the fields; only the bottom nav is fixed. */
.bookbar{display:flex;align-items:center;gap:10px;margin-top:10px}
.bookbar .estimate{flex:1;min-width:0;font-size:12.5px;line-height:1.3}
.bookbar .estimate b{display:block;font-size:13.5px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.bookbar button{flex:0 0 auto;min-height:50px;padding:10px 18px;font-size:15px}
@media(max-width:360px){.bookbar button{padding:10px 13px}}
@media(prefers-reduced-motion:reduce){*,*::before,*::after{animation:none!important;transition:none!important}}

p{margin:7px 0}

/* Black + Lime Modern theme (Naveen sample) */
:root{--lime:#b8f135;--lime2:#d4ff4f;--ink:#050505;--card:#141414;--card2:#1b1b1b;--line:#2a2a2a;--mut:#a8a8a8}
body{background:radial-gradient(600px 300px at 85% -60px,rgba(184,241,53,.16),transparent 60%),linear-gradient(180deg,#0a0a0a,#050505 240px,#070707);color:#fff}
.blob{opacity:.16}.blob.b1{background:radial-gradient(circle at 32% 28%,#d4ff4f,#65a30d 72%)}
.blob.b2{background:radial-gradient(circle at 32% 28%,#3f6212,#1a2e05 74%)}
.blob.b3{background:radial-gradient(circle at 32% 28%,#365314,#111827 76%)}
.logo{background:linear-gradient(140deg,var(--lime2),var(--lime));color:#0a0f00;border-radius:11px;box-shadow:0 8px 20px rgba(184,241,53,.35),inset 0 2px 3px rgba(255,255,255,.7),inset 0 -4px 7px rgba(0,0,0,.25)}
.subtitle,.small{color:var(--mut)}a{color:var(--lime)}
.card{background:linear-gradient(160deg,var(--card2),var(--card));border:1px solid var(--line);color:#fff;box-shadow:0 14px 30px rgba(0,0,0,.5),inset 0 1px 0 rgba(255,255,255,.06)}
label{color:#d6d6d6}
input,select{background:#0d0d0d;border:1px solid #333;color:#fff}
input::placeholder{color:#777}
input:focus,select:focus{outline:2px solid var(--lime);border-color:var(--lime)}
button,.btn{background:linear-gradient(140deg,var(--lime2),var(--lime));color:#0a0f00;box-shadow:0 8px 20px rgba(184,241,53,.28)}
.btn2{background:#1c1c1c;color:var(--lime);border:1px solid #3a4a12;box-shadow:none}
nav a.btn2{color:#e5e5e5;border-color:var(--line)}
.modetoggle{background:#1c1c1c;border:1px solid var(--line)}
.row,.feat,.docline{border-bottom:1px solid #262626}
.ok{color:var(--lime)}.err{color:#fda4af}.alert{background:#2a2103;border-color:#a16207;color:#fde68a}
.rolecard{background:linear-gradient(145deg,#1e1e1e,#101010)!important;border:1px solid #3a4a12;color:#fff;box-shadow:0 16px 32px rgba(0,0,0,.55),inset 0 1px 0 rgba(255,255,255,.07)}
.rolecard.patientcard{border-color:var(--lime)}
.rolecard .icon{background:radial-gradient(circle at 32% 26%,#eaffb0,var(--lime) 70%);color:#0a0f00}
.rolecard .arrow{color:var(--lime)}
.step{background:#161616;border:1px solid var(--line);color:#fff}
.step .n{background:var(--lime);color:#0a0f00;box-shadow:0 5px 12px rgba(184,241,53,.35)}
.steparrow{color:var(--lime)}
.feat .fi{background:#1e2a08;color:var(--lime);box-shadow:inset 0 1px 0 rgba(255,255,255,.12)}
.feat span{color:var(--mut)}
.sectiontitle{color:#fff}.sectiontitle .small{color:var(--lime)}
.hospcompact{border-radius:999px;padding:9px 14px}
.hospcompact .more{color:var(--lime)}.hospname{color:#fff}
.livedot{background:var(--lime);animation:livepulse 1.6s ease-out infinite}
@keyframes livepulse{0%{box-shadow:0 0 0 0 rgba(184,241,53,.5)}100%{box-shadow:0 0 0 8px rgba(184,241,53,0)}}
.tokennum{background:radial-gradient(circle at 32% 24%,#eaffb0,var(--lime) 78%);color:#0a0f00;box-shadow:0 8px 20px rgba(184,241,53,.35),inset 0 2px 3px #fff}
#tokenpass{border-color:var(--lime);box-shadow:0 16px 34px rgba(184,241,53,.16)}
/* Now Serving hero like sample */
.nowcard{position:relative;overflow:hidden;border:1px solid #4a6210;border-radius:20px;padding:14px;margin:8px 0;text-align:left;min-height:0;
background:radial-gradient(340px 180px at 92% 0,rgba(184,241,53,.32),transparent 62%),linear-gradient(145deg,#1c1c1c,#0c0f05);color:#fff;
box-shadow:0 18px 36px rgba(0,0,0,.55),inset 0 1px 0 rgba(255,255,255,.08);animation:fadeup .5s ease both}
.nowlabel{flex-wrap:nowrap;white-space:nowrap;font-size:11px;font-weight:900;letter-spacing:1.2px;color:var(--lime);display:flex;align-items:center;gap:8px}
.livepill{display:inline-flex;align-items:center;gap:5px;background:#223304;border:1px solid #4a6210;color:var(--lime2);border-radius:999px;padding:2px 9px;letter-spacing:.6px}
.nowmain{display:flex;align-items:center;justify-content:space-between;gap:10px;margin-top:4px}
.nowtoken{font-size:38px;font-weight:900;letter-spacing:-.5px;line-height:1.05;color:#9a9a9a}
.nowtoken .tokennum{animation:tokenpop .65s cubic-bezier(.2,1.6,.4,1) both;font-size:40px;padding:0 8px;background:none;box-shadow:none;color:var(--lime)}
.timepill{display:inline-block;margin-top:7px;background:#223304;color:var(--lime2);border-radius:999px;padding:3px 10px;font-size:12px;font-weight:800}
.tokencircle{flex:0 0 92px;width:92px;height:92px;border-radius:50%;display:flex;flex-direction:column;align-items:center;justify-content:center;
border:5px solid #2c3d08;border-top-color:var(--lime);border-right-color:var(--lime);background:radial-gradient(circle at 35% 30%,#2a2a2a,#0d0d0d 72%);
box-shadow:0 14px 28px rgba(0,0,0,.6),inset 0 2px 4px rgba(255,255,255,.15);animation:iconfloat 3.4s ease-in-out infinite}
.tokencircle b{font-size:34px;line-height:1;color:var(--lime)}
.tokencircle span{font-size:15px}
.stats.duo{grid-template-columns:1fr 1fr}
.stat{background:linear-gradient(160deg,#1d1d1d,#121212)!important;border:1px solid var(--line);color:#fff;text-align:left;align-items:flex-start;padding:11px 13px;min-height:74px}
.stat .slabel{color:#cfcfcf}.stat .svalue{color:#fff}.stat .ssub{color:var(--mut)}
.stat .sicon{color:var(--lime);font-size:17px;line-height:1}
/* Select Doctor horizontal cards with illustrated avatars */
.docchips{display:flex;overflow-x:auto;gap:9px;padding:4px 2px 10px;margin:5px 0 4px;scroll-snap-type:x mandatory;-webkit-overflow-scrolling:touch}
.docchip{flex:0 0 132px;scroll-snap-align:start}
.docchip .chipbody{background:linear-gradient(160deg,#1d1d1d,#111);border:1.5px solid var(--line);border-radius:16px;padding:10px;min-height:118px}
.docchip b{color:#fff;font-size:13.5px;white-space:normal;line-height:1.25}
.docchip span{color:var(--mut)}
.docchip.selected .chipbody,.docchip:has(input:checked) .chipbody{border-color:var(--lime);background:linear-gradient(160deg,#232b0d,#141a06);box-shadow:0 10px 22px rgba(184,241,53,.18)}
.docavatar{width:46px;height:46px;border-radius:50%;overflow:hidden;margin-bottom:6px;border:2px solid #3a4a12;background:#222;box-shadow:0 8px 16px rgba(0,0,0,.5)}
.docavatar svg{display:block;width:100%;height:100%}
.avail{display:flex!important;align-items:center;gap:5px;margin-top:6px;font-size:11.5px!important;font-weight:700;color:#e5e5e5!important}
.avail i{width:8px;height:8px;border-radius:50%;background:var(--lime);box-shadow:0 0 0 3px rgba(184,241,53,.18)}
.avail.busy i{background:#f59e0b;box-shadow:0 0 0 3px rgba(245,158,11,.18)}
.avail.leave{color:#fda4af!important}.avail.leave i{background:#ef4444;box-shadow:0 0 0 3px rgba(239,68,68,.2)}
.docchip.onleave{opacity:.55}.docchip.onleave .chipbody{border-color:#7f1d1d}
.qpill.leavepill{color:#fff;background:#dc2626}.qpill.availpill{color:#052e05;background:#4ade80}
.docstatus{display:inline-flex;align-items:center;gap:5px;border-radius:999px;padding:3px 10px;font-size:11.5px;font-weight:900}
.docstatus.available{color:#052e05;background:#4ade80}.docstatus.leave{color:#fff;background:#dc2626}
.leavebtn{background:#1c1c1c!important;color:#fda4af!important;border:1.5px solid #dc2626!important;box-shadow:none!important}
.availbtn{background:var(--lime)!important;color:#0a0f00!important;box-shadow:none!important}
.availtoggle{margin:8px 0}.availtoggle button{width:100%}
.quickbook{border:1px solid var(--line);box-shadow:0 16px 34px rgba(0,0,0,.5)}
.locbtn{background:#1c1c1c!important;color:#fff!important;border:1px solid #3a4a12!important;box-shadow:none!important;text-align:left;justify-content:flex-start}
.locstatus{display:block;margin:7px 0;padding:10px 12px;border:1px solid #3a4a12;border-radius:12px;background:#141a06;color:#e5e5e5!important;font-size:13.5px;line-height:1.45}
.locstatus.waiting{border-color:var(--lime);color:var(--lime2)!important;font-weight:700}
.locstatus.ok{border-color:var(--lime);color:#fff!important;font-weight:700}
.locstatus.err{border-color:#dc2626;background:#2a0a0a;color:#fecaca!important;font-weight:700}
.form-error{display:none;margin:10px 0;padding:12px;border:1.5px solid #dc2626;border-radius:12px;background:#2a0a0a;color:#fecaca;font-weight:800;line-height:1.45}
.form-error.show{display:block}
.hospital-location-btn{min-height:52px;font-size:16px;font-weight:800}
.hospital-location-btn:disabled{opacity:.75}
.exactloc{background:linear-gradient(145deg,#1d2608,#101408);border-color:var(--lime)}
.exactloc .loctitle,.exactloc .area,.exactloc a{color:var(--lime)}
.exactloc .addr{color:#fff}.exactloc .coords{color:var(--mut)}
.qpill{color:#0a0f00;background:var(--lime);box-shadow:none}
.qpill.waitpill{color:var(--lime);background:#223304}
.docline .dinfo span{color:var(--mut)}
.optdetails summary,.nowcompact summary{color:var(--lime)}
.qr{display:flex;justify-content:center;margin:12px 0}.qr .qrbox{background:#fff;padding:20px;border-radius:18px;line-height:0;box-shadow:0 10px 28px rgba(0,0,0,.5)}.qr svg{display:block;background:#fff;width:min(320px,78vw);height:auto;shape-rendering:crispEdges}
/* See all doctors: expands the horizontal row into a full grid */
.seeall{background:none!important;border:0;box-shadow:none!important;color:var(--lime);
font-size:13px;font-weight:800;padding:8px 2px;min-height:44px;cursor:pointer;white-space:nowrap}
.docchips.expanded{display:grid;grid-template-columns:1fr 1fr;overflow:visible}
.docchips.expanded .docchip{flex:none}
.docchips.expanded .chipbody{min-height:0;height:100%}
/* In-card Book bar (black/lime) + fixed bottom nav clearance only */
html{scroll-padding-bottom:calc(92px + env(safe-area-inset-bottom))}
body:has(.bottomnav) .wrap{padding-bottom:calc(92px + env(safe-area-inset-bottom))}
.bookbar{background:#161616;border:1px solid #3a4a12;border-radius:16px;padding:8px;
box-shadow:0 12px 26px rgba(0,0,0,.55)}
.bookbar .estimate{color:var(--mut)}.bookbar .estimate b{color:#fff}
.bookbar button{border-radius:999px;padding:10px 20px}
.bottomnav{position:fixed;left:50%;transform:translateX(-50%);bottom:0;width:min(520px,100%);z-index:61;
display:flex;background:rgba(10,10,10,.97);border-top:1px solid #2a2a2a;padding:6px 8px calc(6px + env(safe-area-inset-bottom))}
.bottomnav a{flex:1;display:flex;flex-direction:column;align-items:center;gap:2px;padding:5px 2px;border-radius:12px;
color:#9a9a9a;text-decoration:none;font-size:11px;font-weight:700}
.bottomnav a .ni{font-size:19px;line-height:1;filter:grayscale(1);opacity:.85}
.nowlabel .small{margin-left:auto;font-size:10px;letter-spacing:0;overflow:hidden;text-overflow:ellipsis}
.sr{position:absolute;width:1px;height:1px;overflow:hidden;clip:rect(0 0 0 0)}
.bottomnav a.active{color:var(--lime)}
.bottomnav a.active .ni{filter:drop-shadow(0 4px 8px rgba(184,241,53,.45));transform:translateY(-1px)}
/* Bottom-nav tabs: only the selected panel shows, others hidden */
.tabpanel{display:none}
.tabpanel.active{display:block}
.tabpanel[hidden]{display:none!important}
section[id],details[id],div[id]{scroll-margin-top:14px}
/* Prominent Hospital Login, top-right of landing + patient dashboard */
.headtxt{flex:1;min-width:0}
.hosp-login-top{margin-left:auto;flex:0 0 auto;min-height:44px;padding:9px 13px;border-radius:999px;
background:#141a06;color:var(--lime)!important;border:2px solid var(--lime);font-size:13px;font-weight:900;
white-space:nowrap;box-shadow:0 0 0 3px rgba(184,241,53,.14),0 10px 22px rgba(184,241,53,.18)}
.hosp-login-top:active{transform:scale(.97)}
@media(max-width:380px){.hosp-login-top{font-size:12px;padding:8px 10px}h1{font-size:16px}}
.profilegrid{display:grid;grid-template-columns:1fr 1fr;gap:8px}
.profilegrid .small b{display:block;color:#fff;font-size:13.5px;overflow-wrap:anywhere}
/* Reports (patient) black + lime */
.reportcard{position:relative;display:flex;gap:10px;align-items:center;background:#161616;border:1px solid #2a2a2a;
border-radius:15px;padding:10px;margin:7px 0}
.reportcardlink{position:absolute;inset:0;border-radius:15px;z-index:1}
.reportcard:active{border-color:var(--lime);transform:scale(.99)}
.reportchev{color:var(--lime);font-size:22px;font-weight:900}
.reportactions{position:relative;z-index:2}
.samplepaper{background:#fff;color:#17200a;border-radius:16px;padding:18px;margin-top:12px;overflow:hidden}
.samplepaper h3{color:#17200a;margin:4px 0}.samplepaper .small{color:#5b6650}
.sampletable{width:100%;border-collapse:collapse;margin-top:12px;font-size:13px}
.sampletable th,.sampletable td{border-bottom:1px solid #dfe6cf;padding:8px 6px;text-align:left;vertical-align:top}
.sampletable th{background:#eef7d8}.samplexray{display:block;width:100%;max-width:340px;margin:10px auto;border-radius:14px}
.sampleactions{display:flex;gap:8px;margin-top:12px}.sampleactions a{flex:1;text-align:center}
.reporticon{flex:0 0 44px;width:44px;height:44px;border-radius:13px;display:grid;place-items:center;
background:#223304;color:var(--lime);font-size:21px;box-shadow:inset 0 1px 0 rgba(255,255,255,.12)}
.reportinfo{flex:1;min-width:0}.reportinfo b{display:block;color:#fff;font-size:14px;overflow-wrap:anywhere}
.reportinfo span{display:block;color:var(--mut);font-size:12px;margin-top:2px}
.reportactions{display:flex;gap:6px;flex-wrap:wrap;margin-top:7px}
.reportactions a,.reportactions button{min-height:38px;padding:7px 12px;font-size:12.5px;border-radius:999px}
.reportactions form{margin:0}.reportinfo .samplebadge{display:inline-block}.samplebadge{color:#0a0f00;background:var(--lime);border-radius:999px;
padding:2px 8px;font-size:10.5px;font-weight:900;vertical-align:2px}
.reportslink{display:flex;align-items:center;gap:10px;margin-top:10px;background:#1a2208;
border:1px solid #4a6210;border-radius:15px;padding:11px 12px;color:#fff;text-decoration:none}
.reportslink b{color:var(--lime)}.reportslink .arrow{margin-left:auto;color:var(--lime);font-size:22px}
.histhead{color:var(--lime);font-size:13.5px;margin:14px 0 4px}
.histhead:first-child{margin-top:2px}
.staffhistory{margin-top:6px}.staffhistory>summary{list-style:none;display:inline-flex;align-items:center;
min-height:38px;padding:7px 14px;border-radius:999px;background:#1a2208;color:var(--lime);
border:1px solid #4a6210;font-size:12.5px;font-weight:800;cursor:pointer}
.staffhistory>summary::-webkit-details-marker{display:none}
.histbox{margin-top:8px;background:#101010;border:1px solid #2a2a2a;border-radius:14px;padding:10px}
.findreports{margin-top:8px}.findreports>summary{list-style:none;text-align:center;color:var(--lime);
font-size:13px;font-weight:800;padding:8px;cursor:pointer}
.findreports>summary::-webkit-details-marker{display:none}
input[type=file]{padding:11px;background:#0d0d0d}
.cancelbtn{background:#1c0d0d!important;color:#fda4af!important;border:1px solid #7f1d2d!important;
box-shadow:none!important;border-radius:999px;min-height:44px;padding:9px 18px}
.langtoggle{display:flex;gap:4px;justify-content:flex-end;margin:6px 0}
.langtoggle button{min-height:40px;padding:7px 16px;border-radius:999px;background:#1c1c1c;
color:#cfcfcf;border:1px solid #333;box-shadow:none;font-size:13px}
.langtoggle button.active{background:var(--lime);color:#0a0f00;border-color:var(--lime)}
/* Doctor lock: select I am Dr X first, then only that doctor */
.doctorlockgrid{display:grid;grid-template-columns:1fr 1fr;gap:9px;margin-top:10px}
.doctorlockgrid form{margin:0}
.iamdoctor{width:100%;height:100%;min-height:132px;display:flex;flex-direction:column;align-items:center;justify-content:center;gap:3px;
background:linear-gradient(160deg,#1d1d1d,#101010)!important;color:#fff!important;border:1.5px solid #3a4a12!important;
border-radius:17px;padding:12px 8px;box-shadow:0 14px 28px rgba(0,0,0,.55)!important;text-align:center}
.iamdoctor:active{border-color:var(--lime)!important;transform:scale(.98)}
.iamdoctor b{font-size:15px;line-height:1.2;color:#fff}
.iamdoctor span{font-size:11.5px;color:var(--mut);line-height:1.3}
.iamdoctor .iam{color:var(--lime);font-size:12px;font-weight:900;letter-spacing:.4px;text-transform:uppercase}
.lockbanner{border:1.5px solid var(--lime);background:linear-gradient(145deg,#1d2608,#101408);border-radius:16px;padding:12px;margin:8px 0}
.lockbanner b{color:var(--lime);font-size:16px}
.unlockbox{margin-top:10px}.unlockbox summary{color:var(--lime);font-weight:900}
.unlockbox button{width:100%}
/* Hospital Appointments: booked list separate from Reception queue */
.apptrow{display:flex;gap:10px;align-items:flex-start;padding:11px 0;border-bottom:1px solid #262626}
.apptrow:last-child{border-bottom:0}
.appttoken{flex:0 0 54px;text-align:center;background:#223304;border:1px solid #4a6210;border-radius:14px;padding:8px 2px;color:var(--lime)}
.appttoken b{display:block;font-size:20px;line-height:1.05}.appttoken span{font-size:10px;font-weight:900;letter-spacing:.5px}
.apptinfo{flex:1;min-width:0}.apptinfo b{color:#fff}.apptinfo .small{line-height:1.5;overflow-wrap:anywhere}
.statuspill{display:inline-block;border-radius:999px;padding:2px 9px;font-size:11px;font-weight:900;background:#223304;color:var(--lime);border:1px solid #4a6210}
.statuspill.serving{background:var(--lime);color:#0a0f00}.statuspill.done{background:#1c1c1c;color:#a8a8a8;border-color:#333}
.statuspill.absent,.statuspill.cancelled{background:#2a0a0a;color:#fda4af;border-color:#7f1d2d}
@media(max-width:360px){.doctorlockgrid{grid-template-columns:1fr}.iamdoctor{min-height:104px}}
"""

JS_TILT = """<script>
// Gentle pointer tilt on role cards; mouse/pen only, off for touch + reduced motion.
(function(){try{
if(window.matchMedia('(prefers-reduced-motion: reduce)').matches)return;
if(!window.matchMedia('(hover:hover) and (pointer:fine)').matches)return;
document.querySelectorAll('.rolecard').forEach(function(card){
card.addEventListener('pointermove',function(e){
if(e.pointerType==='touch')return;
var r=card.getBoundingClientRect();
var x=(e.clientX-r.left)/r.width-.5, y=(e.clientY-r.top)/r.height-.5;
card.style.transform='perspective(700px) rotateY('+(x*7)+'deg) rotateX('+(-y*7)+'deg) translateY(-3px)'});
card.addEventListener('pointerleave',function(){card.style.transform=''})});
}catch(e){}})();
</script>"""

JS_ALERT = """<script>
// iPhone: WebAudio beeps are silenced by the silent switch, so the chime is a
// generated WAV played through an HTMLAudio (media) element instead.
let soundOn=false,muted=false,alerted=false,chimeAudio=null,soundStateKey='off';
const SOUND_TXT={off:['Sound off','ಶಬ್ದ ಆಫ್ ಆಗಿದೆ'],
on:['Sound alert on','ಶಬ್ದ ಎಚ್ಚರಿಕೆ ಆನ್ ಆಗಿದೆ'],
muted:['Sound muted','ಶಬ್ದ ಮ್ಯೂಟ್ ಆಗಿದೆ'],
blocked:['Sound blocked - tap Enable sound again','ಶಬ್ದ ತಡೆಯಾಗಿದೆ - ಮತ್ತೆ ಶಬ್ದ ಆನ್ ಮಾಡಿ ಟ್ಯಾಪ್ ಮಾಡಿ']};
function setState(k){soundStateKey=k;window.clinicRenderSoundState()}
window.clinicRenderSoundState=function(){let el=document.getElementById('soundstate');
  if(el){let t=SOUND_TXT[soundStateKey]||SOUND_TXT.off;
    el.textContent=window.clinicLang==='kn'?t[1]:t[0]}};
function chimeURI(){ // 3-note WAV (660/880/990 Hz) built in-page, no external file
  let rate=8000,notes=[660,880,990],per=Math.floor(rate*.22),n=per*notes.length;
  let buf=new ArrayBuffer(44+n*2),v=new DataView(buf);
  let ws=(o,s)=>{for(let i=0;i<s.length;i++)v.setUint8(o+i,s.charCodeAt(i))};
  ws(0,'RIFF');v.setUint32(4,36+n*2,true);ws(8,'WAVEfmt ');v.setUint32(16,16,true);
  v.setUint16(20,1,true);v.setUint16(22,1,true);v.setUint32(24,rate,true);
  v.setUint32(28,rate*2,true);v.setUint16(32,2,true);v.setUint16(34,16,true);
  ws(36,'data');v.setUint32(40,n*2,true);
  for(let i=0;i<n;i++){let f=notes[Math.floor(i/per)],t=(i%per)/per;
    let env=Math.min(1,t*8)*Math.min(1,(1-t)*4); // soft attack/decay, no clicks
    v.setInt16(44+i*2,Math.round(Math.sin(2*Math.PI*f*i/rate)*env*26000),true)}
  let bytes=new Uint8Array(buf),bin='';
  for(let i=0;i<bytes.length;i+=8192)bin+=String.fromCharCode.apply(null,bytes.subarray(i,i+8192));
  return 'data:audio/wav;base64,'+btoa(bin)}
function getAudio(){if(!chimeAudio){chimeAudio=new Audio(chimeURI());chimeAudio.preload='auto';chimeAudio.volume=1}return chimeAudio}
function playChime(){try{let a=getAudio();a.pause();a.currentTime=0;
  let p=a.play(); // called synchronously inside the tap so iPhone allows it
  if(p&&p.catch)p.catch(()=>setState('blocked'));
  return true}catch(e){setState('blocked');return false}}
function voice(){try{let kn=window.clinicLang==='kn';
  let u=new SpeechSynthesisUtterance(kn?'ನಿಮ್ಮ ಟೋಕನ್ ಹತ್ತಿರವಾಗಿದೆ. ದಯವಿಟ್ಟು ಈಗ ಮನೆಯಿಂದ ಹೊರಡಿ.':'Your token is near. Please leave home now.');
  u.lang=kn?'kn-IN':'en-IN';u.rate=.95;u.volume=1;
  let vs=speechSynthesis.getVoices().filter(x=>x.lang&&x.lang.toLowerCase().indexOf(kn?'kn':'en-in')===0);
  if(vs.length)u.voice=vs[0];
  speechSynthesis.cancel();speechSynthesis.resume();speechSynthesis.speak(u)}catch(e){}}
function fireAlert(){if(muted)return;playChime();
  if(navigator.vibrate)navigator.vibrate([300,150,300]); // Android; iPhone has no vibration API
  setTimeout(()=>{if(!muted)voice()},750)} // voice right after the chime
function enableSound(){soundOn=true;muted=false;setState('on');fireAlert()}
function testSound(){soundOn=true;muted=false;setState('on');fireAlert()}
function muteSound(){muted=true;soundOn=false;
  try{if(chimeAudio)chimeAudio.pause()}catch(e){}
  try{speechSynthesis.cancel()}catch(e){}
  if(navigator.vibrate)navigator.vibrate(0);
  setState('muted')}
setInterval(()=>{let el=document.getElementById('comenow');if(el&&soundOn&&!muted&&!alerted){alerted=true;fireAlert()}},5000);
setTimeout(()=>location.reload(),60000);
</script>"""

JS_LOCATION = """<script>
// Location is requested only when the person taps the button. Coordinates are
// shown on this phone and sent only to OpenStreetMap for the address lookup;
// they are never posted to / stored on this server (only distance + travel).
function haversineKm(lat1,lon1,lat2,lon2){let r=Math.PI/180;
  let a=Math.sin((lat2-lat1)*r/2)**2+Math.cos(lat1*r)*Math.cos(lat2*r)*Math.sin((lon2-lon1)*r/2)**2;
  return 6371*2*Math.asin(Math.min(1,Math.sqrt(a)))}
function ct(en,kn,vars){return window.clinicText?window.clinicText(en,kn,vars):
  (function(t){if(vars)Object.keys(vars).forEach(function(k){t=t.split('{'+k+'}').join(vars[k])});return t})(en)}
var _locStatus=null;
function setLocStatus(id,en,kn,vars){_locStatus={id:id,en:en,kn:kn||en,vars:vars};
  let el=document.getElementById(id);if(el){el.removeAttribute('data-i18n');el.textContent=ct(en,kn||en,vars)}}
function leaveHomeText(travel){
  let sel=document.querySelector('.docchip input[name=doctor_id]:checked');
  let wait=sel?parseFloat(sel.dataset.wait||'0'):0;
  let leave=new Date(Date.now()+(wait-travel)*60000);
  if(wait-travel<=0)return ct('Leave home now','ಈಗ ಮನೆಯಿಂದ ಹೊರಡಿ');
  let t=leave.toLocaleTimeString('en-IN',{hour:'numeric',minute:'2-digit'});
  if(window.clinicLang==='kn')t=t.replace(/\\bAM\\b/i,'ಪೂರ್ವಾಹ್ನ').replace(/\\bPM\\b/i,'ಅಪರಾಹ್ನ');
  return ct('Leave home by {t}','{t} ಒಳಗೆ ಮನೆಯಿಂದ ಹೊರಡಿ',{t:t})}
function refreshEstimate(travel){
  window.clinicTravelMins=travel;
  if(window.updateBookEstimate)window.updateBookEstimate()}
var _exactState=null;
function paintExact(){
  let st=_exactState;if(!st)return;
  let addr=document.getElementById('exact-address');
  let area=document.getElementById('exact-area');
  let coords=document.getElementById('exact-coords');
  let meta=document.getElementById('exact-meta');
  let maps=document.getElementById('exact-maps');
  if(addr)addr.textContent=st.addrText;
  if(area)area.textContent=ct(st.areaEn,st.areaKn);
  if(coords)coords.textContent=st.coordText+
    (st.accuracy?ct(' · accuracy ±{a} m',' · ನಿಖರತೆ ±{a} ಮೀ',{a:Math.round(st.accuracy)}):'')+
    ct(' · Only distance is saved with your token, not your exact location.',
       ' · ನಿಮ್ಮ ಟೋಕನ್ ಜೊತೆ ದೂರ ಮಾತ್ರ ಉಳಿಯುತ್ತದೆ, ನಿಖರ ಸ್ಥಳ ಅಲ್ಲ.');
  if(meta)meta.textContent=(st.shown===null||st.shown===undefined)
    ? ct('Hospital location not set — enter distance manually below.',
         'ಆಸ್ಪತ್ರೆ ಸ್ಥಳ ಹೊಂದಿಸಿಲ್ಲ — ಕೆಳಗೆ ದೂರವನ್ನು ಕೈಯಿಂದ ನಮೂದಿಸಿ.')
    : ct('{km} km from hospital · travel approx {mins} mins · {leave}',
         'ಆಸ್ಪತ್ರೆಯಿಂದ {km} ಕಿ.ಮೀ. · ಅಂದಾಜು ಪ್ರಯಾಣ {mins} ನಿಮಿಷ · {leave}',
         {km:st.shown,mins:st.travel,leave:leaveHomeText(st.travel)});
  if(maps){maps.href='https://www.google.com/maps?q='+st.lat+','+st.lng;
    maps.textContent=ct('Open in Maps ›','ನಕ್ಷೆಯಲ್ಲಿ ತೆರೆಯಿರಿ ›')}}
window.clinicRenderLocation=function(){
  if(_locStatus)setLocStatus(_locStatus.id,_locStatus.en,_locStatus.kn,_locStatus.vars);
  paintExact()};
function showExactLocation(lat,lng,accuracy,shown,travel){
  let card=document.getElementById('exact-location');if(!card)return;
  // Show the card immediately on GPS success, before address lookup finishes.
  card.hidden=false;card.removeAttribute('hidden');card.classList.add('show');
  card.style.display='block';
  let coordText=lat.toFixed(6)+', '+lng.toFixed(6);
  _exactState={lat:lat,lng:lng,accuracy:accuracy,shown:shown,travel:travel,
    coordText:coordText,addrText:coordText,
    areaEn:'Finding your address...',areaKn:'ನಿಮ್ಮ ವಿಳಾಸ ಹುಡುಕುತ್ತಿದೆ...'};
  paintExact();
  try{card.scrollIntoView({behavior:'smooth',block:'nearest'})}catch(e){}
  // Reverse geocode in the browser (OpenStreetMap Nominatim, no key needed).
  let url='https://nominatim.openstreetmap.org/reverse?format=jsonv2&lat='+
    encodeURIComponent(lat)+'&lon='+encodeURIComponent(lng)+'&zoom=18&addressdetails=1';
  let done=false;
  let fail=function(){if(done)return;done=true;
    _exactState.addrText=coordText;
    _exactState.areaEn='Address lookup failed — exact coordinates shown above.';
    _exactState.areaKn='ವಿಳಾಸ ಸಿಗಲಿಲ್ಲ — ನಿಖರ ನಿರ್ದೇಶಾಂಕಗಳು ಮೇಲೆ ತೋರಿಸಿವೆ.';
    paintExact()};
  if(!window.fetch){fail();return}
  let timer=setTimeout(fail,9000);
  fetch(url,{headers:{'Accept':'application/json'}}).then(function(r){
    if(!r.ok)throw new Error('geocode');return r.json()}).then(function(d){
    if(done)return;done=true;clearTimeout(timer);
    let a=(d&&d.address)||{};
    let areaText=[a.suburb||a.neighbourhood||a.village||a.city_district||'',
      a.city||a.town||a.county||'',a.state||'',a.postcode||'']
      .filter(Boolean).join(', ');
    _exactState.addrText=(d&&d.display_name)||areaText||coordText;
    _exactState.areaEn=areaText||'Exact location found';
    _exactState.areaKn=areaText||'ನಿಖರ ಸ್ಥಳ ಸಿಕ್ಕಿದೆ';
    paintExact();
  }).catch(function(){clearTimeout(timer);fail()})}
function openManualDistance(){
  let d=document.getElementById('manual-distance');if(d)d.open=true}
function allowPatientLocation(hospitalLat,hospitalLng){
  // Exact location always shows after Allow, even if the hospital has not
  // set its own coordinates yet (distance then falls back to manual entry).
  if(!navigator.geolocation){
    openManualDistance();setLocStatus('location-status','Location not available. Enter distance manually below.','ಸ್ಥಳ ಸಿಗುತ್ತಿಲ್ಲ. ಕೆಳಗೆ ದೂರವನ್ನು ಕೈಯಿಂದ ನಮೂದಿಸಿ.');return}
  setLocStatus('location-status','Finding your exact location...','ನಿಮ್ಮ ನಿಖರ ಸ್ಥಳ ಹುಡುಕುತ್ತಿದೆ...');
  navigator.geolocation.getCurrentPosition(function(pos){
    let lat=pos.coords.latitude,lng=pos.coords.longitude;
    if(hospitalLat===null||hospitalLng===null){
      showExactLocation(lat,lng,pos.coords.accuracy,null,null);
      openManualDistance();
      setLocStatus('location-status','📍 Exact location found below. Hospital location not set, enter distance manually below.','📍 ನಿಖರ ಸ್ಥಳ ಕೆಳಗೆ ಸಿಕ್ಕಿದೆ. ಆಸ್ಪತ್ರೆ ಸ್ಥಳ ಹೊಂದಿಸಿಲ್ಲ, ಕೆಳಗೆ ದೂರವನ್ನು ಕೈಯಿಂದ ನಮೂದಿಸಿ.');
      return}
    let km=haversineKm(lat,lng,hospitalLat,hospitalLng);
    let shown=Math.round(km*10)/10, travel=Math.max(1,Math.round(shown*3));
    document.getElementById('distance_km').value=shown;
    let travelInput=document.getElementById('travel_mins');
    if(travelInput)travelInput.value=travel;
    showExactLocation(lat,lng,pos.coords.accuracy,shown,travel);
    setLocStatus('location-status','📍 Exact location found below. You are {km} km from hospital, travel approx {mins} mins','📍 ನಿಖರ ಸ್ಥಳ ಕೆಳಗೆ ಸಿಕ್ಕಿದೆ. ನೀವು ಆಸ್ಪತ್ರೆಯಿಂದ {km} ಕಿ.ಮೀ. ದೂರದಲ್ಲಿದ್ದೀರಿ, ಅಂದಾಜು ಪ್ರಯಾಣ {mins} ನಿಮಿಷ',{km:shown,mins:travel});
    refreshEstimate(travel);
  },function(){
    let card=document.getElementById('exact-location');
    if(card){card.hidden=true;card.classList.remove('show');card.style.display='none'}
    openManualDistance();
    setLocStatus('location-status','Location not allowed. Enter distance manually below.','ಸ್ಥಳ ಅನುಮತಿ ಇಲ್ಲ. ಕೆಳಗೆ ದೂರವನ್ನು ಕೈಯಿಂದ ನಮೂದಿಸಿ.');
  },{timeout:10000,maximumAge:0,enableHighAccuracy:true})}
function setHospitalLocStatus(status,text,cls){
  if(!status)return;status.textContent=text;
  status.className='small locstatus hospital-location-status'+(cls?' '+cls:'');
  status.removeAttribute('hidden');status.style.display='block';
  try{status.scrollIntoView({behavior:'smooth',block:'nearest'})}catch(e){}}
function useHospitalLocation(btn){
  // iOS Safari / in-app browsers: must run directly from the tap, show
  // requesting state at once, and explain denial (no silent nothing).
  var form=btn&&btn.closest?btn.closest('form'):null;
  var status=form?form.querySelector('.hospital-location-status'):
    document.getElementById('hospital-location-status');
  var latInput=form?form.querySelector('input[name="latitude"]'):
    document.getElementById('hospital_latitude');
  var lngInput=form?form.querySelector('input[name="longitude"]'):
    document.getElementById('hospital_longitude');
  var original=btn?btn.textContent:'';
  function restore(text){if(btn){btn.disabled=false;btn.removeAttribute('aria-busy');
    btn.textContent=text||original}}
  if(window.isSecureContext===false){
    setHospitalLocStatus(status,'Location needs a secure https link. Open this page with https:// in Safari, then tap again. You can sign up without it.','err');
    return false}
  if(!navigator.geolocation){
    setHospitalLocStatus(status,'Location is not available in this browser. Open this link in Safari or Chrome, then tap again. You can sign up / save without it.','err');
    return false}
  if(btn){btn.disabled=true;btn.setAttribute('aria-busy','true');
    btn.textContent='📍 Finding hospital location...'}
  setHospitalLocStatus(status,'Finding hospital location... If your phone asks, tap Allow.','waiting');
  navigator.geolocation.getCurrentPosition(function(pos){
    var lat=pos.coords.latitude,lng=pos.coords.longitude;
    if(latInput)latInput.value=lat.toFixed(7);
    if(lngInput)lngInput.value=lng.toFixed(7);
    if(form){var maps=form.querySelector('input[name="maps_url"]');
      if(maps&&!maps.value)maps.value='https://www.google.com/maps?q='+lat.toFixed(7)+','+lng.toFixed(7)}
    restore('✅ Hospital location saved - tap to update');
    var acc=pos.coords.accuracy?' (accuracy \u00B1'+Math.round(pos.coords.accuracy)+' m)':'';
    setHospitalLocStatus(status,'✅ Hospital location saved'+acc+'. Finding exact area... Tap Sign Up / Save to finish.','ok');
    // Exact area/address if possible (OpenStreetMap, no key); failure keeps success.
    if(!window.fetch)return;
    var url='https://nominatim.openstreetmap.org/reverse?format=jsonv2&lat='+
      encodeURIComponent(lat)+'&lon='+encodeURIComponent(lng)+'&zoom=18&addressdetails=1';
    fetch(url,{headers:{'Accept':'application/json'}}).then(function(r){
      if(!r.ok)throw new Error('geocode');return r.json()}).then(function(d){
      var a=(d&&d.address)||{};
      var area=[a.suburb||a.neighbourhood||a.village||a.city_district||'',
        a.city||a.town||a.county||''].filter(Boolean).join(', ');
      var full=(d&&d.display_name)||area;
      if(form&&area){var areaInput=form.querySelector('input[name="area"]');
        if(areaInput&&!areaInput.value)areaInput.value=area}
      if(full)setHospitalLocStatus(status,'✅ Hospital location saved: '+full+
        '. Tap Sign Up / Save to finish.','ok');
    }).catch(function(){
      setHospitalLocStatus(status,'✅ Hospital location saved'+acc+
        '. Tap Sign Up / Save to finish.','ok')});
  },function(err){
    restore();
    var msg='Location not allowed. You can sign up / save without it.';
    if(err&&err.code===1)msg='Location permission denied. iPhone: Settings > Privacy & Security > Location Services > Safari Websites > While Using the App, then tap this button again. If you opened this inside Instagram/WhatsApp, open the link in Safari first. You can also sign up without location.';
    else if(err&&err.code===3)msg='Location took too long. Go near a window/outside and tap Use hospital current location again. You can sign up without it.';
    else if(err&&err.code===2)msg='Phone could not find location now. Check Location Services is ON and tap again. You can sign up without it.';
    setHospitalLocStatus(status,msg,'err');
  },{timeout:15000,maximumAge:0,enableHighAccuracy:true});
  return false}
function setDistance(km){km=parseFloat(km);if(!(km>=0))return;
  document.getElementById('distance_km').value=km;
  let travel=Math.max(1,Math.round(km*3));
  let travelInput=document.getElementById('travel_mins');
  if(travelInput)travelInput.value=travel;
  setLocStatus('location-status','Manual distance {km} km, travel approx {mins} mins','ಕೈಯಿಂದ ನಮೂದಿಸಿದ ದೂರ {km} ಕಿ.ಮೀ., ಅಂದಾಜು ಪ್ರಯಾಣ {mins} ನಿಮಿಷ',{km:km,mins:travel});
  refreshEstimate(travel)}
</script>"""


JS_QUICK = """<script>
// Quick Book: fields always start empty (no remembered prefill), See all
// doctors toggle, 10-digit mobile only, live token estimate.
(function(){try{
try{localStorage.removeItem('clinicQuickBookV1')}catch(e){}
var form=document.getElementById('quickbook-form');if(!form)return;
var phoneEl=document.getElementById('qb-phone');
function cleanMobile(v){var d=String(v||'').replace(/\\D/g,'');
  if(d.length>10&&d.slice(0,2)==='91')d=d.slice(2);
  if(d.length>10&&d.charAt(0)==='0')d=d.slice(1);
  return d.slice(0,10)}
function checkMobile(){if(!phoneEl)return;
  phoneEl.setCustomValidity(/^[6-9][0-9]{9}$/.test(phoneEl.value)?'':
    (window.clinicLang==='kn'?'10 ಅಂಕಿಯ ಮೊಬೈಲ್ ಸಂಖ್ಯೆ ನಮೂದಿಸಿ':'Enter 10 digit mobile number'))}
if(phoneEl){
  phoneEl.addEventListener('beforeinput',function(e){
    if(e.data&&e.data.length===1&&/\\D/.test(e.data))e.preventDefault()});
  phoneEl.addEventListener('paste',function(e){try{
    var t=(e.clipboardData||window.clipboardData).getData('text');
    if(t){e.preventDefault();phoneEl.value=cleanMobile(t);checkMobile()}}catch(err){}});
  phoneEl.addEventListener('input',function(){
    var c=cleanMobile(phoneEl.value);
    if(c!==phoneEl.value)phoneEl.value=c;
    checkMobile()});
  phoneEl.addEventListener('blur',checkMobile)}
var seeBtn=document.getElementById('see-all-doctors');
var chipsBox=document.getElementById('docchips');
if(seeBtn&&chipsBox){seeBtn.addEventListener('click',function(){
  var open=chipsBox.classList.toggle('expanded');
  seeBtn.textContent=window.clinicLang==='kn'?(open?CLINIC_KN.showLess:CLINIC_KN.seeAll):(open?'Show less \u2039':'See all \u203a');
  seeBtn.setAttribute('aria-expanded',open?'true':'false')})}
function chips(){return Array.prototype.slice.call(form.querySelectorAll('.docchip input[name=doctor_id]'))}
function update(){var sel=form.querySelector('.docchip input[name=doctor_id]:checked');
  chips().forEach(function(r){r.closest('.docchip').classList.toggle('selected',r.checked)});
  var estEl=document.getElementById('book-estimate');
  if(sel&&estEl){var leave='';
    if(window.clinicTravelMins&&window.leaveHomeText)leave=' \u00b7 '+window.leaveHomeText(window.clinicTravelMins);
    var kn=window.clinicLang==='kn';
    estEl.innerHTML='<b>'+(kn?'ಮುಂದಿನ ಟೋಕನ್ ~':'Next token ~')+sel.dataset.next+'</b>'+sel.dataset.doctor+
    ' \u00b7 '+(kn?'ಕಾಯುವಿಕೆ ~':'wait ~')+sel.dataset.wait+(kn?' ನಿಮಿಷ':' mins')+leave}}
chips().forEach(function(r){r.addEventListener('change',update)});
form.addEventListener('submit',function(){checkMobile()});
window.updateBookEstimate=update;
update();
}catch(e){}})();
</script>"""

JS_HOSPITAL_FORM = """<script>
// Hospital Sign Up / Edit: clear inline errors (iOS in-app browsers can hide
// native validation bubbles), 10-digit phone, password >= 6, no double tap.
(function(){try{
document.querySelectorAll('form.hospital-form').forEach(function(form){
  var errBox=form.querySelector('.form-error');
  if(errBox&&errBox.classList.contains('show')&&errBox.textContent.trim()){
    setTimeout(function(){try{errBox.scrollIntoView({behavior:'smooth',block:'center'})}catch(e){}},60)}
  function showError(msg,field){
    if(errBox){errBox.textContent=msg;errBox.classList.add('show');
      try{errBox.scrollIntoView({behavior:'smooth',block:'center'})}catch(e){}}
    if(field){try{field.focus({preventScroll:true})}catch(e){field.focus()}}}
  function cleanPhone(v){var d=String(v||'').replace(/\\D/g,'');
    if(d.length===12&&d.slice(0,2)==='91')d=d.slice(2);
    if(d.length===11&&d.charAt(0)==='0')d=d.slice(1);
    return d}
  var phone=form.querySelector('input[name="phone"]');
  if(phone)phone.addEventListener('input',function(){
    var c=cleanPhone(phone.value);if(c.length<=10&&c!==phone.value)phone.value=c});
  form.addEventListener('submit',function(ev){
    var name=form.querySelector('input[name="hospital_name"]');
    var email=form.querySelector('input[name="email"]');
    var pass=form.querySelector('input[name="password"]');
    if(phone)phone.value=cleanPhone(phone.value);
    var msg='',field=null;
    if(name&&!name.value.trim()){msg='Enter hospital name.';field=name}
    else if(phone&&phone.value&&!/^[6-9][0-9]{9}$/.test(phone.value)){
      msg='Enter 10 digit hospital phone number (starting 6, 7, 8 or 9).';field=phone}
    else if(email&&email.value.trim()&&!/^[^@\\s]+@[^@\\s]+\\.[^@\\s]+$/.test(email.value.trim())){
      msg='Enter correct hospital email, or leave email blank.';field=email}
    else if((!phone||!phone.value)&&(!email||!email.value.trim())){
      msg='Enter hospital phone or email - this is your login.';field=phone||email}
    else if(pass&&pass.value.length<6){
      msg='Password must be at least 6 characters.';field=pass}
    if(msg){ev.preventDefault();showError(msg,field);return}
    if(errBox)errBox.classList.remove('show');
    var btn=form.querySelector('button[type="submit"],button:not([type])');
    if(btn){btn.disabled=true;
      btn.textContent=form.id==='hospital-signup-form'?'Creating hospital account...':'Saving...'}
  })});
}catch(e){}})();
</script>"""

def hospital_location_fields(values=None):
    v = values or {}
    def val(k):
        value = v.get(k)
        return "" if value is None else html.escape(str(value), quote=True)
    return f"""<button type="button" class="btn2 locbtn hospital-location-btn" style="width:100%" onclick="return useHospitalLocation(this)">📍 Use hospital current location</button>
    <p class='small locstatus hospital-location-status' id='hospital-location-status' role='status' aria-live='polite'>Tap when you are at the hospital. Allow location if your phone asks. This helps calculate patient distance automatically.</p>
    <input type="hidden" id="hospital_latitude" name="latitude" value="{val('latitude')}">
    <input type="hidden" id="hospital_longitude" name="longitude" value="{val('longitude')}">{JS_LOCATION}"""

def page(title, body, mode, role="landing", path="/", hospital_slug=None, doctor_locked=False):
    """Role-aware nav: patient never sees Reception/Doctor tabs and vice versa."""
    other = "live" if mode == "demo" else "demo"
    other_label = "Live clinic" if mode == "demo" else "Demo"
    if role == "patient":
        slug_q = f"&hospital={hospital_slug}" if hospital_slug else ""
        other_key = "liveClinic" if mode == "demo" else "demo"
        nav = (f'<nav><a class="btn btn2" href="/?mode={mode}" data-i18n="home">Home</a>'
               f'<a class="btn" href="/patient?mode={mode}{slug_q}" data-i18n="patientNav">Patient</a>'
               f'<a class="btn btn2" href="/patient?mode={other}" data-i18n="{other_key}">{other_label}</a></nav>')
    elif role == "hospital" and doctor_locked:
        # Locked doctor screen is its hospital home: no patient Home, no
        # Reception/admin or Demo/Live switch links until password unlock.
        nav = (f'<nav><a class="btn" href="/doctor?mode={mode}">🏥 Hospital Home · 🔒 Doctor</a></nav>')
    elif role == "hospital":
        # Hospital Home = hospital hub, never the patient/landing page.
        nav = (f'<nav class="hospnav"><a class="btn{" btn2" if path != "/hospital" else ""}" href="/hospital?mode={mode}">🏥 Hospital Home</a>'
               f'<a class="btn{" btn2" if path != "/appointments" else ""}" href="/appointments?mode={mode}">🗓 Appointments</a>'
               f'<a class="btn{" btn2" if path != "/reception" else ""}" href="/reception?mode={mode}">Reception</a>'
               f'<a class="btn{" btn2" if path != "/doctor" else ""}" href="/doctor?mode={mode}">Doctor</a>'
               f'<a class="btn{" btn2" if path != "/history" else ""}" href="/history?mode={mode}">📅 History</a>'
               f'<a class="btn btn2" href="{path}?mode={other}">{other_label}</a></nav>')
    else:  # landing / auth: small Demo / Live clinic toggle, stays on same page
        nav = (f'<div class="togglewrap"><div class="modetoggle">'
               f'<a class="btn{" btn2" if mode != "demo" else ""}" href="{path}?mode=demo">Demo</a>'
               f'<a class="btn{" btn2" if mode != "live" else ""}" href="{path}?mode=live">Live clinic</a></div></div>')
    # Naveen could not find the hospital page: big lime-outline button
    # top-right on landing + patient dashboard (landing card stays too).
    hosp_top = ""
    if role == "patient" or (role == "landing" and path == "/"):
        hosp_top = (f'<a class="btn hosp-login-top" href="/hospital/login?mode={mode}" '
                    f'aria-label="Hospital Login" data-i18n="hospitalLogin">🏥 Hospital Login</a>')
    return f"""<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>{title}</title><style>{CSS}</style></head>
<body><div class="blobs" aria-hidden="true"><span class="blob b1"></span><span class="blob b2"></span><span class="blob b3"></span></div><div class="wrap"><header><div class="logo">+</div><div class="headtxt"><h1 data-i18n="brand">Clinic Token Queue</h1><div class="subtitle" data-i18n="subtitle">Wait at home, come when your turn</div></div>{hosp_top}</header>
{nav}
{body}</div></body></html>"""

PUBLIC_BASE_URL_DEFAULT = "https://clinic-token-queue.onrender.com"

def base_url(environ):
    host = environ.get("HTTP_HOST") or environ.get("SERVER_NAME") or ""
    if host:
        proto = environ.get("HTTP_X_FORWARDED_PROTO") or (
            "https" if environ.get("HTTPS") == "on" else "http")
        if host.split(":")[0].endswith(".onrender.com"):
            proto = "https"  # QR/patient link must be the public https URL
        return f"{proto}://{host}"
    return (os.environ.get("PUBLIC_BASE_URL", "").rstrip("/")
            or PUBLIC_BASE_URL_DEFAULT)

def hospital_patient_link(hospital, base=""):
    """Absolute patient URL for QR/share: https://.../h/<slug> (never relative)."""
    slug = (hospital or {}).get("slug") or ""
    if not slug:
        return ""
    root = ((base or "").rstrip("/")
            or os.environ.get("PUBLIC_BASE_URL", "").rstrip("/")
            or PUBLIC_BASE_URL_DEFAULT)
    return f"{root}/h/{slug}"

def qr_svg(url):
    """Scannable QR: error correction H, black on white, 4-module quiet zone.

    segno border=4 is the standard quiet zone; CSS adds a large white pad
    around it and displays it big (320px reception/hub, bigger on poster),
    with crispEdges so modules are not blurred by scaling.
    """
    if not url:
        return ""
    try:
        svg = _qr_code(url).svg_inline(
            scale=10, border=4, dark="#000000", light="#ffffff")
        # segno svg_inline has no viewBox: CSS width would crop the QR
        # (right/bottom finder patterns cut off = scanner cannot read it).
        # Add viewBox so the whole QR scales into the CSS box.
        m = re.search(r'<svg width="(\d+)" height="(\d+)"', svg)
        if m and "viewBox" not in svg:
            svg = svg.replace(
                "<svg ", f'<svg viewBox="0 0 {m.group(1)} {m.group(2)}" '
                         'preserveAspectRatio="xMidYMid meet" ', 1)
        return svg
    except Exception:
        return ""

def _qr_code(url):
    """QR object: highest error correction H, never a micro QR."""
    import segno
    return segno.make(url, error="h", micro=False)

JS_SHARE = """<script>
function copyPatientLink(btn){
  let link=btn.getAttribute('data-link'),status=document.getElementById('copy-link-status');
  function done(){if(status)status.textContent='Link copied. Share it with patients.'}
  function fallback(){
    let box=document.createElement('textarea');box.value=link;box.style.position='fixed';box.style.opacity='0';
    document.body.appendChild(box);box.select();
    try{document.execCommand('copy');done()}
    catch(e){if(status)status.textContent='Copy this link: '+link}
    document.body.removeChild(box)}
  if(navigator.clipboard&&navigator.clipboard.writeText){
    navigator.clipboard.writeText(link).then(done).catch(fallback);
  }else{fallback()}}
</script>"""

def patient_share_text(hospital, link):
    """WhatsApp-ready invite so patients book from home before coming."""
    name = (hospital or {}).get("hospital_name") or "Clinic"
    return (f"{name}\nBook your token from home: {link}\n"
            "No need to wait in hospital. Book token, wait at home, "
            "come when your turn.")

def whatsapp_share_link(hospital, link):
    # wa.me with no number opens WhatsApp's share/contact picker.
    return f"https://wa.me/?text={quote(patient_share_text(hospital, link))}"

def hospital_link_card(hospital, base="", mode="live"):
    if not hospital or not hospital.get("slug"):
        return ""
    link = hospital_patient_link(hospital, base)
    qr = qr_svg(link)
    link_attr = html.escape(link, quote=True)
    qr_html = (f"<div class='qr'><div class='qrbox' role='img' "
               f"aria-label='QR code for patient link {link_attr}'>{qr}</div></div>"
               f"<p class='small' style='text-align:center'>📷 Scan QR to book token from home</p>"
               if qr else "<p class='small'>QR not available, share the link below.</p>")
    share_url = html.escape(whatsapp_share_link(hospital, link), quote=True)
    return (f"<div class='card'><h3>Your patient link + QR</h3>"
            f"<p class='small'>Share this link on WhatsApp/Google so patients book from home. "
            f"QR print for reception walk-ins. Patient opens it, "
            f"<b>{html.escape(hospital['hospital_name'])}</b> shows automatically - "
            f"no patient login, only your doctors show.</p>{qr_html}"
            f"<p class='hospitallink'><a href='{link_attr}'>{html.escape(link)}</a></p>"
            f"<div class='sharebtns'>"
            f"<a class='btn' target='_blank' rel='noopener' href='{share_url}'>Share on WhatsApp</a>"
            f"<button type='button' class='btn2' data-link='{link_attr}' "
            f"onclick='copyPatientLink(this)'>Copy patient link</button>"
            f"<a class='btn btn2' target='_blank' rel='noopener' "
            f"href='/poster?mode={mode}'>Print poster</a></div>"
            f"<p class='small ok' id='copy-link-status' aria-live='polite'></p>{JS_SHARE}</div>")

def poster_page(hospital, base="", mode="live"):
    """Clean one-page printable poster: patients scan/book from home."""
    link = hospital_patient_link(hospital, base)
    qr = qr_svg(link)
    qr_html = (f"<div class='poster-qr'><div class='qrbox' role='img' "
               f"aria-label='QR code for patient link {html.escape(link, quote=True)}'>{qr}</div></div>"
               if qr else "")
    area = (f"<div class='poster-area'>{html.escape(hospital['area'])}</div>"
            if hospital.get("area") else "")
    timing = hospital_timing(hospital)
    details = []
    if timing:
        details.append(f"🕘 {html.escape(timing)}")
    if hospital.get("phone"):
        details.append(f"📞 {html.escape(hospital['phone'])}")
    details_html = (f"<div class='poster-details'>{' &nbsp;·&nbsp; '.join(details)}</div>"
                    if details else "")
    return f"""<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>{html.escape(hospital['hospital_name'])} - Book Token From Home</title>
<style>
*{{box-sizing:border-box}}body{{font-family:system-ui,Arial;margin:0;background:#f0fdfa;color:#134e4a}}
.poster{{max-width:640px;margin:14px auto;background:#fff;border:3px solid #0f766e;
border-radius:20px;padding:26px 22px;text-align:center}}
.poster-name{{font-size:30px;font-weight:800;line-height:1.15}}
.poster-area{{font-size:16px;color:#115e59;margin-top:4px}}
.poster h1{{font-size:38px;line-height:1.1;margin:18px 0 8px;color:#0f766e}}
.poster-text{{font-size:19px;line-height:1.4;margin:0 auto 16px;max-width:480px}}
.poster-qr{{display:flex;justify-content:center;margin:10px 0}}.poster-qr .qrbox{{background:#fff;padding:24px;border:2px solid #111;border-radius:18px;line-height:0}}.poster-qr svg{{display:block;background:#fff;width:min(420px,82vw);height:auto;shape-rendering:crispEdges}}@media print{{.poster-qr svg{{width:130mm;height:130mm}}}}
.poster-link{{font-size:16px;font-weight:700;word-break:break-all;margin:14px 0 6px}}
.poster-details{{font-size:16px;color:#115e59;margin-top:8px}}
.poster-actions{{text-align:center;margin:14px}}
.poster-actions button,.poster-actions a{{background:#0f766e;color:#fff;border:0;padding:12px 18px;
border-radius:10px;font-weight:700;cursor:pointer;text-decoration:none;display:inline-block;margin:3px}}
.poster-actions a{{background:#ccfbf1;color:#115e59}}
@page{{size:A4 portrait;margin:12mm}}
@media print{{body{{background:#fff}}.poster{{margin:0 auto;max-width:100%;border-width:2px;
page-break-inside:avoid}}.poster-actions{{display:none}}}}
</style></head><body>
<div class="poster">
<div class="poster-name">🏥 {html.escape(hospital['hospital_name'])}</div>{area}
<h1>Book Token From Home</h1>
<p class="poster-text">No need to wait in hospital. Book token, wait at home, come when your turn.</p>
{qr_html}
<div class="poster-link">{html.escape(link)}</div>
{details_html}
</div>
<div class="poster-actions"><button onclick="window.print()">Print poster</button>
<a href="/hospital?mode={mode}">Back</a></div>
</body></html>"""

def hospital_banner(hospital):
    if not hospital:
        return ""
    area = f" · {html.escape(hospital['area'])}" if hospital.get("area") else ""
    timing = hospital_timing(hospital)
    timing_html = (f"<div class='small'>🕘 <span{_kn_attr(timing_kn(timing))}>"
                   f"{html.escape(timing)}</span></div>") if timing else ""
    address_html = ""
    if hospital.get("maps_url"):
        maps = (f"<a href='{html.escape(hospital['maps_url'], quote=True)}' "
                f"target='_blank' rel='noopener' data-i18n='maps'>📍 Maps</a>")
        address_html = f"<div class='small'>{maps}</div>"
    phone_html = (f"<div class='small'>📞 {html.escape(hospital['phone'])}</div>"
                  if hospital.get("phone") else "")
    details = timing_html + address_html + phone_html
    if details:
        return (f"<details class='card hospcompact'><summary>"
                f"<span class='hospname'>🏥 {html.escape(hospital['hospital_name'])}{area}</span>"
                f"<span class='more' data-i18n='details'>Details ›</span></summary>"
                f"<div class='hospdetails'>{details}</div></details>")
    return (f"<div class='card hospcompact'><div class='hospname'>"
            f"🏥 {html.escape(hospital['hospital_name'])}{area}</div></div>")

def hospital_profile_card(mode, hospital, msg=""):
    """Profile summary + Edit hospital details (slug/link stays same)."""
    if not hospital:
        return ""
    def val(k):
        return html.escape(str(hospital.get(k) or ""), quote=True)
    timing = hospital_timing(hospital)
    lines = []
    if hospital.get("area"):
        lines.append(f"📍 {html.escape(hospital['area'])}")
    if timing:
        lines.append(f"🕘 {html.escape(timing)}")
    if hospital.get("phone"):
        lines.append(f"📞 {html.escape(hospital['phone'])}")
    if hospital.get("email"):
        lines.append(f"✉️ {html.escape(hospital['email'])}")
    if hospital.get("maps_url"):
        lines.append(f"<a href='{html.escape(hospital['maps_url'], quote=True)}' "
                     f"target='_blank' rel='noopener'>Google Maps link</a>")
    summary = "<br>".join(lines) or "Add area and timing so patients can find you."
    err = f"<p class='err'>{html.escape(msg)}</p>" if msg else ""
    return f"""<div class='card'><h3>Hospital details</h3>
    <div><b>🏥 {html.escape(hospital['hospital_name'])}</b></div>
    <div class='small'>{summary}</div>{err}
    <details><summary class='small'>Edit hospital details</summary>
    <form method="post" action="/edit_hospital" class="hospital-form" novalidate><input type="hidden" name="mode" value="{mode}"><p class='form-error' role='alert'></p>
    <label>Hospital name *</label><input name="hospital_name" required value="{val('hospital_name')}">
    <label>Area / city</label><input name="area" value="{val('area')}" placeholder="e.g. Koramangala, Bengaluru">
    <div class="grid"><div><label>Phone</label><input name="phone" inputmode="tel" value="{val('phone')}"></div>
    <div><label>Email</label><input name="email" type="email" value="{val('email')}"></div></div>
    <p class='small'>Phone or email is your login. Patient link + QR stays same.</p>
    <div class="grid timegrid"><div class="timefield"><label>Open time</label><input name="open_time" type="time" value="{val('open_time')}"></div>
    <div class="timefield"><label>Close time</label><input name="close_time" type="time" value="{val('close_time')}"></div></div>
    <label>Google Maps link (optional)</label><input name="maps_url" type="text" inputmode="url" autocapitalize="none" autocorrect="off" value="{val('maps_url')}" placeholder="https://maps.google.com/...">
    {hospital_location_fields(hospital)}
    <button class="btn2" type="submit">Save hospital details</button></form>{JS_HOSPITAL_FORM}</details></div>"""

def landing_body(mode):
    note = ("Demo sample queue - for testing" if mode == "demo"
            else "Live clinic - today's real queue")
    return f"""<div class="sectiontitle">🚀 Start here</div><div class="rolegrid">
<a class="rolecard patientcard" href="/patient?mode={mode}"><span class="icon">🧑</span>
<span class="txt"><b>Book Token as Patient</b><span class="desc">No login · select doctor · allow location</span></span><span class="arrow">›</span></a>
<a class="rolecard hospitalcard" href="/hospital/login?mode={mode}"><span class="icon">🏥</span>
<span class="txt"><b>Hospital Login</b><span class="desc">Reception &amp; Doctor for clinic staff</span></span><span class="arrow">›</span></a>
</div>
<div class="sectiontitle">🪜 How it works</div><div class="steps"><div class="step"><span class="n">1</span>Book from home</div><span class="steparrow">→</span>
<div class="step"><span class="n">2</span>Wait at home</div><span class="steparrow">→</span>
<div class="step"><span class="n">3</span>Come when turn</div></div>
<div class="sectiontitle">✨ Why wait at home?</div><div class="card">
<div class="feat"><span class="fi">📍</span><div><b>Leave-home time automatic</b><span>From your location + queue position</span></div></div>
<div class="feat"><span class="fi">🔔</span><div><b>Sound alert when turn is near</b><span>Wait at home, come only once</span></div></div>
<div class="feat"><span class="fi">✉️</span><div><b>Confirmation mail</b><span>Token, doctor and leave-home time</span></div></div>
</div>
<p class="small" style="text-align:center">{note}</p>{JS_TILT}{bottom_nav(mode, on_patient=False)}"""

def account_banner(mode, label):
    if label.startswith("Hello "):
        label_html = (f"<span data-kn-text='ಹಲೋ'>Hello</span> "
                      f"{html.escape(label[6:])}")
    else:
        label_html = html.escape(label)
    return (f"<div class='card'><div class='row' style='border:0;padding:0'>"
            f"<b>{label_html}</b>"
            f"<form method='post' action='/logout'><input type='hidden' name='mode' value='{mode}'>"
            f"<button class='btn2' data-i18n='logout'>Logout</button></form></div></div>")

def auth_body(role, kind, mode, msg="", values=None, hospital=None):
    """kind: login|signup. Compact phone-first form; mode preserved."""
    v = values or {}
    def val(k):
        return html.escape(str(v.get(k, "")), quote=True)
    err = f"<p class='err'>{html.escape(msg)}</p>" if msg else ""
    slug = hospital.get("slug") if hospital else ""
    slug_q = f"&hospital={slug}" if slug else ""
    slug_input = f'<input type="hidden" name="hospital" value="{html.escape(slug, quote=True)}">' if slug else ""
    hosp_banner = hospital_banner(hospital) if role == "patient" else ""
    if role == "patient" and kind == "signup":
        return hosp_banner + f"""<div class='card'><h3>Patient Sign Up</h3>{err}
        <form method="post" action="/patient/signup"><input type="hidden" name="mode" value="{mode}">{slug_input}
        <label>Name</label><input name="name" required value="{val('name')}" autocomplete="name">
        <label>Mobile</label><input name="phone" required inputmode="tel" value="{val('phone')}" autocomplete="tel">
        <label>Email (optional)</label><input name="email" type="email" value="{val('email')}" autocomplete="email">
        <label>Password</label><input name="password" type="password" required autocomplete="new-password">
        <button style="width:100%">Sign Up</button></form>
        <p class='small'>Already have account? <a href="/patient/login?mode={mode}{slug_q}">Patient Login</a></p></div>"""
    if role == "patient":
        return hosp_banner + f"""<div class='card'><h3>Patient Login</h3>{err}
        <form method="post" action="/patient/login"><input type="hidden" name="mode" value="{mode}">{slug_input}
        <label>Mobile</label><input name="phone" required inputmode="tel" value="{val('phone')}" autocomplete="tel">
        <label>Password</label><input name="password" type="password" required autocomplete="current-password">
        <button style="width:100%">Login</button></form>
        <p class='small'>New patient? <a href="/patient/signup?mode={mode}{slug_q}">Sign up</a></p></div>"""
    if kind == "signup":
        err_html = (f"<p class='form-error show' role='alert'>{html.escape(msg)}</p>"
                    if msg else "<p class='form-error' role='alert'></p>")
        return f"""<div class='card'><h3>Hospital Sign Up</h3>
        <form method="post" action="/hospital/signup" id="hospital-signup-form" class="hospital-form" novalidate><input type="hidden" name="mode" value="{mode}">{err_html}
        <label>Hospital name *</label><input name="hospital_name" required value="{val('hospital_name')}">
        <label>Area / city</label><input name="area" value="{val('area')}" placeholder="e.g. Koramangala, Bengaluru">
        <div class="grid"><div><label>Phone</label><input name="phone" inputmode="tel" value="{val('phone')}" autocomplete="tel" placeholder="10 digit mobile"></div>
        <div><label>Email</label><input name="email" type="email" value="{val('email')}" autocomplete="email"></div></div>
        <p class='small'>Phone or email is your login. You will get your own patient link + QR code.</p>
        <div class="grid timegrid"><div class="timefield"><label>Open time (optional)</label><input name="open_time" type="time" value="{val('open_time')}"></div>
        <div class="timefield"><label>Close time (optional)</label><input name="close_time" type="time" value="{val('close_time')}"></div></div>
        <label>Google Maps link (optional)</label><input name="maps_url" type="text" inputmode="url" autocapitalize="none" autocorrect="off" value="{val('maps_url')}" placeholder="https://maps.google.com/...">
        {hospital_location_fields(v)}
        <label>Password * (at least 6 characters)</label><input name="password" type="password" required minlength="6" autocomplete="new-password" placeholder="Minimum 6 characters">
        <button type="submit" style="width:100%">Sign Up</button></form>{JS_HOSPITAL_FORM}
        <p class='small'>Already have account? <a href="/hospital/login?mode={mode}">Hospital Login</a></p></div>"""
    return f"""<div class='card'><h3>Hospital Login</h3>{err}
    <form method="post" action="/hospital/login"><input type="hidden" name="mode" value="{mode}">
    <label>Email or mobile</label><input name="identifier" required value="{val('identifier')}" autocomplete="username">
    <label>Password</label><input name="password" type="password" required autocomplete="current-password">
    <button style="width:100%">Login</button></form>
    <p class='small'>New hospital? <a href="/hospital/signup?mode={mode}">Sign up</a></p></div>"""

def hospital_body(mode, hospital=None, base="", msg="", reports_msg=""):
    banner = account_banner(mode, hospital["hospital_name"]) if hospital else ""
    return banner + hospital_profile_card(mode, hospital, msg) + hospital_link_card(hospital, base, mode) + hospital_reports_card(mode, hospital, reports_msg) + f"""<div class="rolegrid">
<a class="rolecard" href="/history?mode={mode}"><span class="icon">📅</span>
<span class="txt"><b>History</b><span class="desc">Yesterday / today / any date · total, done, waiting, cancelled, absent</span></span><span class="arrow">›</span></a>
<a class="rolecard" href="/appointments?mode={mode}"><span class="icon">🗓</span>
<span class="txt"><b>Appointments</b><span class="desc">Booked token · patient · doctor · time · status · mobile</span></span><span class="arrow">›</span></a>
<a class="rolecard receptioncard" href="/reception?mode={mode}"><span class="icon">🛎️</span>
<span class="txt"><b>Reception</b><span class="desc">Walk-ins · patient list · fees · doctors</span></span><span class="arrow">›</span></a>
<a class="rolecard doctorcard" href="/doctor?mode={mode}"><span class="icon">🩺</span>
<span class="txt"><b>Doctor</b><span class="desc">Call next patient for your queue</span></span><span class="arrow">›</span></a>
</div><p class="small" style="text-align:center">{'Demo sample queue' if mode == 'demo' else 'Live clinic'}</p>{JS_TILT}"""

def wa_link(p, text):
    return f"https://wa.me/91{p['phone']}?text={quote(text)}"

def doctor_options(docs, selected_id=None, disable_leave=False):
    out = ""
    for d in docs:
        sel = " selected" if str(d["id"]) == str(selected_id) else ""
        leave = doctor_on_leave(d)
        dis = " disabled" if leave and disable_leave else ""
        suffix = " · On Leave" if leave else " · Available"
        kn_label = d["name"]
        if d.get("specialty"):
            kn_label += " - " + KN_SPECIALTY.get(d["specialty"], d["specialty"])
        kn_label += " · " + ("ಇಂದು ರಜೆ" if leave else "ಲಭ್ಯವಿದೆ")
        out += (f'<option value="{d["id"]}"{sel}{dis}{_kn_attr(kn_label)}>'
                f'{html.escape(doctor_label(d) + suffix)}</option>')
    return out

def doctor_status_pill(d):
    leave = doctor_on_leave(d)
    return (f"<span class='docstatus {'leave' if leave else 'available'}'>"
            f"{'🔴 On Leave Today' if leave else '🟢 Available'}</span>")

def doctor_chips(mode, docs, selected_id, path):
    out = "<div class='chips'>"
    for d in docs:
        cls = "btn" if str(d["id"]) == str(selected_id) else "btn btn2"
        out += (f'<a class="{cls}" href="{path}?mode={mode}&doctor_id={d["id"]}">'
                f'{"🔴" if doctor_on_leave(d) else "🟢"} {html.escape(d["name"])}'
                f'{" · On Leave" if doctor_on_leave(d) else ""}</a>')
    return out + "</div>"


FEMALE_DOCTOR_NAMES = {"priya", "sneha", "meena", "ananya", "kavya", "divya", "lakshmi",
                       "pooja", "aisha", "fatima", "mary", "sara", "nisha", "rekha", "isha"}

def doctor_avatar_svg(name):
    """Illustrated sample avatar (inline SVG, no real photo): female for
    Priya/Sneha etc., male otherwise, generic doctor coat + stethoscope."""
    parts = [re.sub(r"[^a-z]", "", w) for w in (name or "").lower().split()]
    parts = [w for w in parts if w and w != "dr"]
    first = parts[0] if parts else ""
    female = first in FEMALE_DOCTOR_NAMES
    hair_back = ('<path d="M12 46c-3-20 3-34 16-34s19 14 16 34l-2 6h-28z" fill="#2b1a12"/>' if female else "")
    hair = ('<path d="M15 24c1-8 6-12 13-12s12 4 13 12c-4-5-8-7-13-7s-9 2-13 7z" fill="#2b1a12"/>'
            if female else
            '<path d="M15 26c0-10 5-16 13-16s13 6 13 16c-3-6-7-8-13-8s-10 2-13 8z" fill="#1c1410"/>')
    skin = "#c68863" if female else "#a9714b"
    return (f"<span class='docavatar' aria-hidden='true'><svg viewBox='0 0 56 56' role='img'>"
            f"<rect width='56' height='56' fill='#26320c'/>"
            f"{hair_back}<circle cx='28' cy='24' r='13' fill='{skin}'/>{hair}"
            f"<circle cx='23.5' cy='24' r='1.6' fill='#1a1a1a'/><circle cx='32.5' cy='24' r='1.6' fill='#1a1a1a'/>"
            f"<path d='M23 30q5 4 10 0' stroke='#7c4a2d' stroke-width='1.8' fill='none' stroke-linecap='round'/>"
            f"<path d='M8 56c2-11 9-16 20-16s18 5 20 16z' fill='#f5f5f5'/>"
            f"<path d='M23 41l5 7 5-7-5-2z' fill='#b8f135'/>"
            f"<path d='M19 43c0 6 4 9 9 9s9-3 9-9' stroke='#374151' stroke-width='2.2' fill='none'/>"
            f"<circle cx='37' cy='52' r='2.6' fill='#9ca3af'/></svg></span>")

JS_BOTTOMNAV = """<script>
(function(){try{
var TABS=['home','my-tokens','appointments','profile'];
var ALIAS={reports:'profile',tokenpass:'my-tokens'};
var links=document.querySelectorAll('.bottomnav a');
var panels=document.querySelectorAll('.tabpanel[data-panel]');
function tabOf(id){id=(id||'').replace(/^#/,'');if(ALIAS[id])id=ALIAS[id];
  return TABS.indexOf(id)>=0?id:null}
function showTab(id,updateHash){
  id=tabOf(id)||'home';
  panels.forEach(function(p){var on=p.dataset.panel===id;
    p.classList.toggle('active',on);p.hidden=!on});
  links.forEach(function(a){var on=a.dataset.nav===id;
    a.classList.toggle('active',on);
    if(on)a.setAttribute('aria-current','page');else a.removeAttribute('aria-current')});
  if(updateHash&&history.replaceState)history.replaceState(null,'','#'+id);
  window.scrollTo(0,0);
  return id}
window.clinicShowTab=showTab;
links.forEach(function(a){a.addEventListener('click',function(ev){
  if(!panels.length)return; // landing page: link opens the patient tab
  ev.preventDefault();showTab(a.dataset.nav,true)})});
// In-page links (e.g. Reports) switch to that tab only, no long scroll.
document.querySelectorAll("a[href^='#']").forEach(function(a){
  if(a.closest('.bottomnav'))return;
  var id=tabOf(a.getAttribute('href'));if(!id)return;
  a.addEventListener('click',function(ev){if(!panels.length)return;
    ev.preventDefault();showTab(id,true)})});
window.addEventListener('hashchange',function(){
  var id=tabOf(location.hash);if(id&&panels.length)showTab(id,false)});
if(panels.length){
  var initial=tabOf(location.hash);
  if(!initial){var holder=document.querySelector('[data-initial-tab]');
    initial=holder?tabOf(holder.dataset.initialTab):null}
  showTab(initial||'home',false)}
try{localStorage.removeItem('clinicQuickBookV1')}catch(e){}
var last=null;try{last=JSON.parse(localStorage.getItem('clinicLastToken')||'null')}catch(e){}
window.clinicRenderLastToken=function(){
var box=document.getElementById('my-last-token');
if(box&&last&&last.token){
  var kn=window.clinicLang==='kn';
  var doc=last.doctor||'';
  if(kn){doc=doc.replace('General Physician','ಸಾಮಾನ್ಯ ವೈದ್ಯರು')
    .replace('Child Specialist','ಮಕ್ಕಳ ತಜ್ಞರು').replace('Skin Specialist','ಚರ್ಮ ತಜ್ಞರು')
    .replace('Eye Specialist','ಕಣ್ಣಿನ ತಜ್ಞರು').replace('Dental','ದಂತ ವೈದ್ಯರು')}
  box.innerHTML='<b>'+(kn?'ಟೋಕನ್':'Token')+' '+last.token+'</b> · '+doc+
  (last.hospital?'<br><span class="small">'+last.hospital+'</span>':'')}};
window.clinicRenderLastToken();
}catch(e){}})();
</script>"""

def bottom_nav(mode, hospital_slug="", active="home", on_patient=True):
    slug_q = f"&hospital={hospital_slug}" if hospital_slug else ""
    base = f"/patient?mode={mode}{slug_q}"
    def href(anchor):
        return f"#{anchor}" if on_patient else f"{base}#{anchor}"
    items = [("home", "⌂", "Home", href("home")),
             ("my-tokens", "🎟", "My Tokens", href("my-tokens")),
             ("appointments", "🗓", "Appointments", href("appointments")),
             ("profile", "👤", "Profile", href("profile"))]
    out = "<nav class='bottomnav' aria-label='Main'>"
    for key, icon, label, url in items:
        cls = " class='active'" if key == active else ""
        cur = " aria-current='page'" if key == active else ""
        out += f"<a{cls} data-nav='{key}'{cur} href='{url}'><span class='ni'>{icon}</span><span data-i18n='{key}'>{label}</span></a>"
    return out + "</nav>" + JS_BOTTOMNAV


JS_REPORTS = """<script>
(function(){try{
var f=document.getElementById('report-file'),st=document.getElementById('report-file-status');
if(f&&st)f.addEventListener('change',function(){
  if(!f.files||!f.files.length){st.textContent='';return}
  var file=f.files[0],mb=file.size/1048576;
  st.textContent=file.name+' · '+mb.toFixed(2)+' MB'+(file.size>5*1048576?' · Too big, max 5 MB':'');
  st.style.color=file.size>5*1048576?'#fda4af':''});
}catch(e){}})();
</script>"""


JS_LANG = """<script>
// Kannada / English toggle (patient side, all tabs). Choice remembered.
// Names, numbers, hospital name and custom entered text stay as entered;
// every label/button/placeholder/status/sentence below translates.
var CLINIC_KN={home:'ಮುಖಪುಟ','my-tokens':'ನನ್ನ ಟೋಕನ್',appointments:'ಅಪಾಯಿಂಟ್ಮೆಂಟ್',profile:'ಪ್ರೊಫೈಲ್',
brand:'ಕ್ಲಿನಿಕ್ ಟೋಕನ್ ಸರದಿ',subtitle:'ಮನೆಯಲ್ಲಿ ಕಾಯಿರಿ, ನಿಮ್ಮ ಸರದಿ ಬಂದಾಗ ಬನ್ನಿ',
hospitalLogin:'🏥 ಆಸ್ಪತ್ರೆ ಲಾಗಿನ್',patientNav:'ರೋಗಿ',demo:'ಡೆಮೊ',liveClinic:'ಲೈವ್ ಕ್ಲಿನಿಕ್',
details:'ವಿವರಗಳು ›',maps:'📍 ನಕ್ಷೆ',logout:'ಲಾಗ್ ಔಟ್',
nowServing:'ಈಗಿನ ಟೋಕನ್',live:'ಲೈವ್',waiting:'ಕಾಯುತ್ತಿರುವವರು',personQueue:'ಸರದಿಯಲ್ಲಿ ಇದ್ದಾರೆ',
nextToken:'ಮುಂದಿನ ಟೋಕನ್',getReady:'ಸಿದ್ಧರಾಗಿ',selectDoctor:'ವೈದ್ಯರನ್ನು ಆಯ್ಕೆಮಾಡಿ',seeAll:'ಎಲ್ಲಾ ನೋಡಿ ›',
showLess:'ಕಡಿಮೆ ತೋರಿಸಿ ‹',quickBook:'⚡ ಬೇಗ ಬುಕ್ ಮಾಡಿ',bookHome:'ಮನೆಯಿಂದ ಟೋಕನ್ ಬುಕ್ ಮಾಡಿ · ಲಾಗಿನ್ ಇಲ್ಲ',
name:'ಹೆಸರು *',mobile:'ಮೊಬೈಲ್ *',email:'ದೃಢೀಕರಣಕ್ಕಾಗಿ ಇಮೇಲ್',allowLoc:'📍 ನನ್ನ ಸ್ಥಳ ಅನುಮತಿಸಿ',
namePlain:'ಹೆಸರು',mobilePlain:'ಮೊಬೈಲ್',emailPlain:'ಇಮೇಲ್',hospitalPlain:'ಆಸ್ಪತ್ರೆ',
notGiven:'ಕೊಟ್ಟಿಲ್ಲ',bookFirst:'ಮೊದಲು ಟೋಕನ್ ಬುಕ್ ಮಾಡಿ',
noLoginDetails:'ರೋಗಿ ಲಾಗಿನ್ ಇಲ್ಲ. ಟೋಕನ್ ಬುಕ್ ಮಾಡಿದ ನಂತರ ಮಾತ್ರ ನಿಮ್ಮ ವಿವರಗಳು ಇಲ್ಲಿ ಕಾಣುತ್ತವೆ.',
viewDownloadReports:'ನಿಮ್ಮ ವರದಿಗಳನ್ನು ನೋಡಿ ಅಥವಾ ಡೌನ್‌ಲೋಡ್ ಮಾಡಿ',
bookToken:'ಟೋಕನ್ ಬುಕ್ ಮಾಡಿ ›',doctorQueue:'🩺 ವೈದ್ಯರ ಸರದಿ',allDoctors:'ಅಪಾಯಿಂಟ್ಮೆಂಟ್ · ಎಲ್ಲಾ ವೈದ್ಯರು',
reports:'📄 ವರದಿಗಳು',myReports:'ನನ್ನ ವರದಿಗಳು',uploadReport:'ವರದಿ ಅಪ್ಲೋಡ್ ಮಾಡಿ ›',
showReports:'ನನ್ನ ವರದಿಗಳು ತೋರಿಸಿ',reportTitle:'ವರದಿಯ ಶೀರ್ಷಿಕೆ *',reportDate:'ವರದಿಯ ದಿನಾಂಕ',
reportFile:'ವರದಿ ಫೋಟೋ / ಪಿಡಿಎಫ್ *',myMobile:'ನನ್ನ ಮೊಬೈಲ್ ಸಂಖ್ಯೆ',yourBooked:'ನಿಮ್ಮ ಬುಕ್ ಮಾಡಿದ ಟೋಕನ್',
trackToken:'ಟೋಕನ್ ಟ್ರ್ಯಾಕ್ ಮಾಡಿ',thisBooking:'ಈ ಬುಕಿಂಗ್',available:'ಲಭ್ಯವಿದೆ',busy:'ಬ್ಯುಸಿ',onLeave:'ಇಂದು ರಜೆ',
yourToken:'ನಿಮ್ಮ ಟೋಕನ್',hospital:'ಆಸ್ಪತ್ರೆ:',doctor:'ವೈದ್ಯರು:',ahead:'ನಿಮಗಿಂತ ಮುಂದೆ ರೋಗಿಗಳು:',
approxTurn:'ಅಂದಾಜು ನಿಮ್ಮ ಸರದಿ:',leaveHome:'ದಯವಿಟ್ಟು ಮನೆಯಿಂದ ಹೊರಡಿ:',cancelToken:'ಟೋಕನ್ ರದ್ದುಮಾಡಿ',
enableSound:'ಶಬ್ದ ಆನ್ ಮಾಡಿ',testSound:'ಶಬ್ದ ಪರೀಕ್ಷಿಸಿ',mute:'ಮ್ಯೂಟ್',distance:'ದೂರ:',
comeNow:'ದಯವಿಟ್ಟು ಈಗ ಬನ್ನಿ',token:'ಟೋಕನ್',consultation:'ಪರೀಕ್ಷೆ',
liveQueueDemo:'ಲೈವ್ ಸರದಿ · ಡೆಮೊ ಮಾದರಿ ಸರದಿ',liveQueueClinic:'ಲೈವ್ ಸರದಿ · ಲೈವ್ ಕ್ಲಿನಿಕ್',
notStarted:'ಇನ್ನೂ ಆರಂಭವಾಗಿಲ್ಲ',nowWord:'ಈಗ',waitingWord:'ಕಾಯುವಿಕೆ',
yourNamePh:'ನಿಮ್ಮ ಹೆಸರು',mobilePh:'10 ಅಂಕಿಯ ಮೊಬೈಲ್',emailPh:'ಇಮೇಲ್ ವಿಳಾಸ',
tokenNumberPh:'ಟೋಕನ್ ಸಂಖ್ಯೆ',autoPh:'ಸ್ವಯಂ',enterMobileTitle:'10 ಅಂಕಿಯ ಮೊಬೈಲ್ ಸಂಖ್ಯೆ ನಮೂದಿಸಿ',
locationHint:'ಒಂದು ಟ್ಯಾಪ್ — ಲೈವ್ ಸ್ಥಳ ನಿಮ್ಮ ನಿಖರ ವಿಳಾಸ + ದೂರವನ್ನು ಸ್ವಯಂ ತೋರಿಸುತ್ತದೆ.',
exactLocation:'📍 ನಿಮ್ಮ ನಿಖರ ಸ್ಥಳ',openMaps:'ನಕ್ಷೆಯಲ್ಲಿ ತೆರೆಯಿರಿ ›',
changeDistance:'ದೂರ ಬದಲಾಯಿಸಿ',
manualDistanceHint:'ಲೈವ್ ಸ್ಥಳ ಅನುಮತಿ ಇಲ್ಲದಿದ್ದರೆ ಅಥವಾ ತಪ್ಪಾಗಿದ್ದರೆ ಮಾತ್ರ, ದೂರವನ್ನು ಕೈಯಿಂದ ನಮೂದಿಸಿ.',
distanceKm:'ದೂರ ಕಿ.ಮೀ.',travelMinsOptional:'ಪ್ರಯಾಣ ನಿಮಿಷಗಳು (ಐಚ್ಛಿಕ)',
noTokenPhone:'ಈ ಫೋನ್‌ನಲ್ಲಿ ಇನ್ನೂ ಟೋಕನ್ ಬುಕ್ ಆಗಿಲ್ಲ. ಮುಖಪುಟದಲ್ಲಿ ಬುಕ್ ಮಾಡಿ, ನಿಮ್ಮ ಟೋಕನ್ ಇಲ್ಲಿ ಕಾಣುತ್ತದೆ.',
track:'ಟ್ರ್ಯಾಕ್ ಮಾಡಿ',selectHospital:'ಆಸ್ಪತ್ರೆ ಆಯ್ಕೆಮಾಡಿ',bookHere:'ಇಲ್ಲಿ ಬುಕ್ ಮಾಡಿ',
noHospitalYet:'ಇನ್ನೂ ಆಸ್ಪತ್ರೆ ನೋಂದಣಿಯಾಗಿಲ್ಲ',
hospitalSignupFirst:'ಆಸ್ಪತ್ರೆ ಮೊದಲು ಸೈನ್ ಅಪ್ ಮಾಡಬೇಕು. ನಂತರ ರೋಗಿಗಳು ಇಲ್ಲಿ ಬುಕ್ ಮಾಡಬಹುದು.',
travelApprox:'ಅಂದಾಜು ಪ್ರಯಾಣ:',mins:'ನಿಮಿಷ',km:'ಕಿ.ಮೀ.',
soundOff:'ಶಬ್ದ ಆಫ್ ಆಗಿದೆ',
vibrationNote:'ಆಂಡ್ರಾಯ್ಡ್‌ನಲ್ಲಿ ಕಂಪನ ಕೆಲಸ ಮಾಡುತ್ತದೆ; ಐಫೋನ್‌ನಲ್ಲಿ ಶಬ್ದ + ಬ್ಯಾನರ್ ಬರುತ್ತದೆ.',
previousHistory:'ಹಿಂದಿನ ಇತಿಹಾಸ · ನೋಡಿ / ಡೌನ್‌ಲೋಡ್ ಮಾಡಿ',
prescriptions:'💊 ಔಷಧಿ ಚೀಟಿಗಳು',previousVisits:'🗓 ಹಿಂದಿನ ಭೇಟಿಗಳು',
noReports:'ಇನ್ನೂ ವರದಿಗಳಿಲ್ಲ.',noPrescriptions:'ಇನ್ನೂ ಔಷಧಿ ಚೀಟಿಗಳಿಲ್ಲ.',
noVisits:'ಇನ್ನೂ ಹಿಂದಿನ ಭೇಟಿಗಳಿಲ್ಲ.',
enterMobileReports:'ನಿಮ್ಮ ವರದಿಗಳು ಮತ್ತು ಹಿಂದಿನ ಭೇಟಿಗಳನ್ನು ನೋಡಲು ಕೆಳಗೆ ನಿಮ್ಮ ಮೊಬೈಲ್ ನಮೂದಿಸಿ.',
view:'ನೋಡಿ',download:'ಡೌನ್‌ಲೋಡ್ ಮಾಡಿ',tapOpen:'ತೆರೆಯಲು ಟ್ಯಾಪ್ ಮಾಡಿ',sample:'ಮಾದರಿ',
photo:'ಫೋಟೋ',pdf:'ಪಿಡಿಎಫ್',kb:'ಕೆಬಿ',reportWord:'ವರದಿ',
backReports:'‹ ವರದಿಗಳಿಗೆ ಹಿಂತಿರುಗಿ',dateLabel:'ದಿನಾಂಕ:',patientLabel:'ರೋಗಿ:',
samplePatient:'ಮಾದರಿ ರೋಗಿ',demoWord:'ಡೆಮೊ',
sampleDummyWarning:'ಮಾದರಿ ಡಮ್ಮಿ ವರದಿ ಮಾತ್ರ. ವೈದ್ಯಕೀಯ ಬಳಕೆಗೆ ಅಲ್ಲ.',
sampleNotFound:'ಮಾದರಿ ವರದಿ ಸಿಗಲಿಲ್ಲ'};
var CLINIC_KN_MSG={
'Select hospital first':'ಮೊದಲು ಆಸ್ಪತ್ರೆ ಆಯ್ಕೆಮಾಡಿ',
'Token booked. Add email next time for confirmation mail.':'ಟೋಕನ್ ಬುಕ್ ಆಗಿದೆ. ದೃಢೀಕರಣ ಇಮೇಲ್‌ಗಾಗಿ ಮುಂದಿನ ಬಾರಿ ಇಮೇಲ್ ಕೊಡಿ.',
'Name is required':'ಹೆಸರು ಬೇಕು',
'Enter 10 digit mobile number':'10 ಅಂಕಿಯ ಮೊಬೈಲ್ ಸಂಖ್ಯೆ ನಮೂದಿಸಿ',
'Enter correct email':'ಸರಿಯಾದ ಇಮೇಲ್ ನಮೂದಿಸಿ',
'Enter correct distance km':'ಸರಿಯಾದ ದೂರ ಕಿ.ಮೀ. ನಮೂದಿಸಿ',
'Doctor not found for this hospital':'ಈ ಆಸ್ಪತ್ರೆಗೆ ಈ ವೈದ್ಯರು ಸಿಗಲಿಲ್ಲ',
'Token not found today for this doctor':'ಈ ವೈದ್ಯರಿಗೆ ಇಂದು ಈ ಟೋಕನ್ ಸಿಗಲಿಲ್ಲ',
'Token not found for this mobile number':'ಈ ಮೊಬೈಲ್ ಸಂಖ್ಯೆಗೆ ಟೋಕನ್ ಸಿಗಲಿಲ್ಲ',
'No email given':'ಇಮೇಲ್ ಕೊಟ್ಟಿಲ್ಲ'};
var CLINIC_KN_STATUS={waiting:'ಕಾಯುತ್ತಿದ್ದಾರೆ',serving:'ಈಗ ನೋಡುತ್ತಿದ್ದಾರೆ',done:'ಮುಗಿದಿದೆ',
absent:'ಗೈರುಹಾಜರು',cancelled:'ರದ್ದಾಗಿದೆ'};
function clinicTranslateMsg(t){
  if(CLINIC_KN_MSG[t])return CLINIC_KN_MSG[t];
  var m;
  if(m=t.match(/^Token (\\d+) cancelled\\. Queue updated\\.$/))
    return 'ಟೋಕನ್ '+m[1]+' ರದ್ದಾಗಿದೆ. ಸರದಿ ನವೀಕರಿಸಲಾಗಿದೆ.';
  if(m=t.match(/^Confirmation mail sent to (.+)$/))
    return 'ದೃಢೀಕರಣ ಇಮೇಲ್ '+m[1]+' ಗೆ ಕಳುಹಿಸಲಾಗಿದೆ';
  if(m=t.match(/^(.+) is on leave today\\. Please select another doctor\\.$/))
    return m[1]+' ಇಂದು ರಜೆಯಲ್ಲಿದ್ದಾರೆ. ದಯವಿಟ್ಟು ಬೇರೆ ವೈದ್ಯರನ್ನು ಆಯ್ಕೆಮಾಡಿ.';
  if(m=t.match(/^Token (\\d+) is (\\w+), cannot cancel now$/))
    return 'ಟೋಕನ್ '+m[1]+' '+(CLINIC_KN_STATUS[m[2]]||m[2])+', ಈಗ ರದ್ದುಮಾಡಲು ಆಗುವುದಿಲ್ಲ';
  if(m=t.match(/^Mail failed[^:]*:?(.*)$/))
    return 'ಇಮೇಲ್ ಕಳುಹಿಸಲು ಆಗಲಿಲ್ಲ.'+(m[1]?' ವಿವರ:'+m[1]:'');
  return t}
function clinicText(en,kn,vars){
  var t=(window.clinicLang==='kn')?kn:en;
  if(vars)Object.keys(vars).forEach(function(k){t=t.split('{'+k+'}').join(vars[k])});
  return t}
window.clinicText=clinicText;
function setClinicLang(lang){
  window.clinicLang=(lang==='kn')?'kn':'en';
  try{localStorage.setItem('clinicLang',window.clinicLang)}catch(e){}
  document.documentElement.lang=window.clinicLang==='kn'?'kn':'en';
  document.querySelectorAll('[data-i18n]').forEach(function(el){
    if(!el.dataset.enText)el.dataset.enText=el.textContent;
    var k=el.getAttribute('data-i18n');
    el.textContent=window.clinicLang==='kn'?(CLINIC_KN[k]||el.dataset.enText):el.dataset.enText});
  document.querySelectorAll('[data-kn-text]').forEach(function(el){
    if(!el.dataset.enText)el.dataset.enText=el.textContent;
    el.textContent=window.clinicLang==='kn'?el.getAttribute('data-kn-text'):el.dataset.enText});
  document.querySelectorAll('[data-i18n-ph]').forEach(function(el){
    if(!el.dataset.enPh)el.dataset.enPh=el.getAttribute('placeholder')||'';
    var k=el.getAttribute('data-i18n-ph');
    el.setAttribute('placeholder',window.clinicLang==='kn'?(CLINIC_KN[k]||el.dataset.enPh):el.dataset.enPh)});
  document.querySelectorAll('[data-i18n-title]').forEach(function(el){
    if(!el.dataset.enTitle)el.dataset.enTitle=el.getAttribute('title')||'';
    var k=el.getAttribute('data-i18n-title');
    el.setAttribute('title',window.clinicLang==='kn'?(CLINIC_KN[k]||el.dataset.enTitle):el.dataset.enTitle)});
  document.querySelectorAll('[data-i18n-aria]').forEach(function(el){
    if(!el.dataset.enAria)el.dataset.enAria=el.getAttribute('aria-label')||'';
    var k=el.getAttribute('data-i18n-aria');
    el.setAttribute('aria-label',window.clinicLang==='kn'?(CLINIC_KN[k]||el.dataset.enAria):el.dataset.enAria)});
  document.querySelectorAll('[data-kn-aria]').forEach(function(el){
    if(!el.dataset.enAria)el.dataset.enAria=el.getAttribute('aria-label')||'';
    el.setAttribute('aria-label',window.clinicLang==='kn'
      ?el.getAttribute('data-kn-aria'):el.dataset.enAria)});
  document.querySelectorAll('[data-i18n-msg]').forEach(function(el){
    if(!el.dataset.enText)el.dataset.enText=el.textContent;
    el.textContent=window.clinicLang==='kn'?clinicTranslateMsg(el.dataset.enText):el.dataset.enText});
  var en=document.getElementById('lang-en'),kn=document.getElementById('lang-kn');
  if(en)en.classList.toggle('active',window.clinicLang==='en');
  if(kn)kn.classList.toggle('active',window.clinicLang==='kn');
  if(!window._clinicEnTitle)window._clinicEnTitle=document.title;
  document.title=window.clinicLang==='kn'
    ?window._clinicEnTitle.replace('Clinic Token Queue','ಕ್ಲಿನಿಕ್ ಟೋಕನ್ ಸರದಿ')
      .replace('Sample ','ಮಾದರಿ ')
    :window._clinicEnTitle;
  var see=document.getElementById('see-all-doctors'),box=document.getElementById('docchips');
  if(see&&box){var open=box.classList.contains('expanded');
    see.textContent=window.clinicLang==='kn'?(open?CLINIC_KN.showLess:CLINIC_KN.seeAll):(open?'Show less \u2039':'See all \u203a')}
  if(window.updateBookEstimate)window.updateBookEstimate();
  if(window.clinicRenderLastToken)window.clinicRenderLastToken();
  if(window.clinicRenderLocation)window.clinicRenderLocation();
  if(window.clinicRenderSoundState)window.clinicRenderSoundState()}
(function(){var saved='en';try{saved=localStorage.getItem('clinicLang')||'en'}catch(e){}
  setClinicLang(saved);
  // Bottom nav is parsed after this script: reapply once DOM is complete
  // so a remembered ಕನ್ನಡ choice also translates it after booking/reload.
  if(document.readyState==='loading')
    document.addEventListener('DOMContentLoaded',function(){
      setClinicLang(window.clinicLang)})})();
</script>"""

def cancel_form(mode, slug, doctor_id, token, phone):
    return (f"<form method='post' action='/cancel_token' style='display:inline' "
            f"onsubmit=\"return confirm(window.clinicLang==='kn'?'ಈ ಟೋಕನ್ ರದ್ದುಮಾಡಬೇಕೆ?':'Cancel this token?')\">"
            f"<input type='hidden' name='mode' value='{mode}'>"
            f"<input type='hidden' name='hospital' value='{slug}'>"
            f"<input type='hidden' name='doctor_id' value='{doctor_id}'>"
            f"<input type='hidden' name='token' value='{token}'>"
            f"<input type='hidden' name='phone' value='{html.escape(str(phone), quote=True)}'>"
            f"<button type='submit' class='cancelbtn' data-i18n='cancelToken'>Cancel Token</button></form>")

def _history_report_card(r, phone, mode, slug):
    icon = "📄" if r["content_type"] == "application/pdf" else "🖼"
    size_kb = max(1, round((r["size"] or 0) / 1024))
    base_q = (f"id={r['id']}&phone={html.escape(phone, quote=True)}"
              f"&mode={mode}&hospital={slug}")
    kn_title = KN_REPORT_TITLE.get(r['title'], r['title'])
    return f"""<div class='reportcard'><a class='reportcardlink' target='_blank' rel='noopener' href='/reports/file?{base_q}' aria-label='Open {html.escape(r['title'], quote=True)} report' data-kn-aria='{html.escape(kn_title, quote=True)} ವರದಿ ತೆರೆಯಿರಿ'></a><div class='reporticon'>{icon}</div>
    <div class='reportinfo'><b>{report_title_html(r['title'])}</b>
    <span>{html.escape(r['report_date'])} · {size_kb} <span data-i18n='kb'>KB</span></span>
    <div class='reportactions'><a class='btn' target='_blank' rel='noopener' href='/reports/file?{base_q}' data-i18n='view'>View</a>
    <a class='btn btn2' href='/reports/file?{base_q}&download=1' data-i18n='download'>Download</a>
    </div></div><span class='reportchev' aria-hidden='true'>›</span></div>"""


def _sample_report_card(r):
    icon = "📄" if r["kind"] == "PDF" else "🖼"
    href = f"/reports/sample?sample={r['slug']}"
    file_href = f"/reports/sample/file?sample={r['slug']}"
    kind_key = "pdf" if r["kind"] == "PDF" else "photo"
    kn_title = KN_REPORT_TITLE.get(r['title'], r['title'])
    return f"""<div class='reportcard'><a class='reportcardlink' href='{href}' aria-label='Open sample {html.escape(r['title'], quote=True)}' data-kn-aria='ಮಾದರಿ {html.escape(kn_title, quote=True)} ತೆರೆಯಿರಿ'></a><div class='reporticon'>{icon}</div>
    <div class='reportinfo'><b>{report_title_html(r['title'])} <span class='samplebadge' data-i18n='sample'>SAMPLE</span></b>
    <span>{html.escape(r['report_date'])} · <span data-i18n='{kind_key}'>{r['kind']}</span> <span data-i18n='reportWord'>report</span> · <span data-i18n='tapOpen'>Tap to open</span></span>
    <div class='reportactions'><a class='btn' href='{href}' data-i18n='view'>View</a>
    <a class='btn btn2' href='{file_href}&download=1' data-i18n='download'>Download</a>
    </div></div><span class='reportchev' aria-hidden='true'>›</span></div>"""

def _sample_xray_svg():
    ribs = "".join(
        f"<path d='M160 {y} Q{160-w} {y+16} {160-w-28} {y+42}' fill='none' stroke='#d7e6f5' stroke-width='7' stroke-linecap='round'/>"
        f"<path d='M160 {y} Q{160+w} {y+16} {160+w+28} {y+42}' fill='none' stroke='#d7e6f5' stroke-width='7' stroke-linecap='round'/>"
        for y, w in [(92,58),(122,72),(152,82),(182,88),(212,86)])
    return ("<svg class='samplexray' viewBox='0 0 320 330' role='img' "
            "aria-label='Dummy chest X-ray image' data-kn-aria='ಡಮ್ಮಿ ಎದೆಯ ಎಕ್ಸ್-ರೇ ಚಿತ್ರ'>"
            "<rect width='320' height='330' rx='16' fill='#07111d'/>"
            "<ellipse cx='105' cy='175' rx='68' ry='118' fill='#13283d'/>"
            "<ellipse cx='215' cy='175' rx='68' ry='118' fill='#13283d'/>"
            + ribs +
            "<rect x='151' y='58' width='18' height='230' rx='8' fill='#e8f1fa'/>"
            "<path d='M160 205 Q205 220 202 278 Q176 302 145 282 Q132 235 160 205Z' fill='#8fb6d9' opacity='.85'/>"
            "<text x='160' y='318' text-anchor='middle' fill='#b8f135' font-size='15' font-weight='bold' data-kn-text='ಮಾದರಿ ಎಕ್ಸ್-ರೇ'>SAMPLE X-RAY</text></svg>")

KN_SAMPLE_TEXT = {
    "Complete Blood Count (CBC) - dummy values": "ಸಂಪೂರ್ಣ ರಕ್ತ ಎಣಿಕೆ (ಸಿಬಿಸಿ) - ಡಮ್ಮಿ ಮೌಲ್ಯಗಳು",
    "Chest X-Ray PA View - dummy image and findings": "ಎದೆಯ ಎಕ್ಸ್-ರೇ ಪಿಎ ನೋಟ - ಡಮ್ಮಿ ಚಿತ್ರ ಮತ್ತು ಫಲಿತಾಂಶಗಳು",
    "Dummy medicines - do not use": "ಡಮ್ಮಿ ಔಷಧಿಗಳು - ಬಳಸಬೇಡಿ",
    "Test": "ಪರೀಕ್ಷೆ", "Result": "ಫಲಿತಾಂಶ", "Reference": "ಉಲ್ಲೇಖ ವ್ಯಾಪ್ತಿ",
    "Finding": "ಪರೀಕ್ಷಾ ಅಂಶ", "Sample result": "ಮಾದರಿ ಫಲಿತಾಂಶ",
    "Medicine (sample)": "ಔಷಧಿ (ಮಾದರಿ)", "How to take": "ಹೇಗೆ ತೆಗೆದುಕೊಳ್ಳಬೇಕು",
    "Days": "ದಿನಗಳು",
    "Hemoglobin": "ಹಿಮೋಗ್ಲೋಬಿನ್", "WBC Count": "ಡಬ್ಲ್ಯೂಬಿಸಿ ಎಣಿಕೆ",
    "Platelets": "ಪ್ಲೇಟ್‌ಲೆಟ್‌ಗಳು", "RBC Count": "ಆರ್‌ಬಿಸಿ ಎಣಿಕೆ",
    "Fasting Sugar": "ಖಾಲಿ ಹೊಟ್ಟೆ ಸಕ್ಕರೆ", "Cholesterol": "ಕೊಲೆಸ್ಟ್ರಾಲ್",
    "Below 200": "200 ಕ್ಕಿಂತ ಕಡಿಮೆ",
    "Lungs": "ಶ್ವಾಸಕೋಶಗಳು", "Clear (sample)": "ಸ್ಪಷ್ಟವಾಗಿದೆ (ಮಾದರಿ)",
    "Heart size": "ಹೃದಯದ ಗಾತ್ರ", "Normal (sample)": "ಸಾಮಾನ್ಯವಾಗಿದೆ (ಮಾದರಿ)",
    "Bones": "ಮೂಳೆಗಳು", "No fracture seen (sample)": "ಮೂಳೆ ಮುರಿತ ಕಾಣಲಿಲ್ಲ (ಮಾದರಿ)",
    "Impression": "ತೀರ್ಮಾನ",
    "Normal chest X-ray (sample)": "ಸಾಮಾನ್ಯ ಎದೆಯ ಎಕ್ಸ್-ರೇ (ಮಾದರಿ)",
    "Tab. Paracetamol 500 mg": "ಮಾತ್ರೆ ಪ್ಯಾರಾಸಿಟಮಾಲ್ 500 ಮಿ.ಗ್ರಾಂ.",
    "Tab. Cetirizine 10 mg": "ಮಾತ್ರೆ ಸೆಟಿರಿಜಿನ್ 10 ಮಿ.ಗ್ರಾಂ.",
    "ORS Sachet": "ಒಆರ್‌ಎಸ್ ಪ್ಯಾಕೆಟ್",
    "Vitamin C 500 mg": "ವಿಟಮಿನ್ ಸಿ 500 ಮಿ.ಗ್ರಾಂ.",
    "1 tablet, morning + night, after food": "1 ಮಾತ್ರೆ, ಬೆಳಿಗ್ಗೆ + ರಾತ್ರಿ, ಊಟದ ನಂತರ",
    "1 tablet at night": "ರಾತ್ರಿ 1 ಮಾತ್ರೆ",
    "1 sachet in 1 litre water, sip slowly": "1 ಲೀಟರ್ ನೀರಿನಲ್ಲಿ 1 ಪ್ಯಾಕೆಟ್, ನಿಧಾನವಾಗಿ ಕುಡಿಯಿರಿ",
    "1 tablet in the morning": "ಬೆಳಿಗ್ಗೆ 1 ಮಾತ್ರೆ",
    "Impression: All dummy values are within the sample range.":
        "ತೀರ್ಮಾನ: ಎಲ್ಲಾ ಡಮ್ಮಿ ಮೌಲ್ಯಗಳು ಮಾದರಿ ವ್ಯಾಪ್ತಿಯಲ್ಲಿವೆ.",
    "This is sample data only, not a real medical report.":
        "ಇದು ಮಾದರಿ ಮಾಹಿತಿ ಮಾತ್ರ, ನಿಜವಾದ ವೈದ್ಯಕೀಯ ವರದಿ ಅಲ್ಲ.",
    "Dummy X-ray image for demo only.": "ಡೆಮೊಗಾಗಿ ಮಾತ್ರ ಡಮ್ಮಿ ಎಕ್ಸ್-ರೇ ಚಿತ್ರ.",
    "Advice (sample): Drink more water and take rest.":
        "ಸಲಹೆ (ಮಾದರಿ): ಹೆಚ್ಚು ನೀರು ಕುಡಿಯಿರಿ ಮತ್ತು ವಿಶ್ರಾಂತಿ ತೆಗೆದುಕೊಳ್ಳಿ.",
    "Dummy prescription for demo only. Do not take these medicines.":
        "ಡೆಮೊಗಾಗಿ ಮಾತ್ರ ಡಮ್ಮಿ ಔಷಧಿ ಚೀಟಿ. ಈ ಔಷಧಿಗಳನ್ನು ತೆಗೆದುಕೊಳ್ಳಬೇಡಿ.",
}

def sample_text_html(text):
    text = str(text or "")
    kn = KN_SAMPLE_TEXT.get(text)
    if not kn:
        kn = (text.replace(" days", " ದಿನಗಳು").replace("lakh", "ಲಕ್ಷ")
              .replace("million", "ಮಿಲಿಯನ್"))
        if kn == text:
            kn = ""
    return f"<span{_kn_attr(kn)}>{html.escape(text)}</span>"

def sample_report_body(report):
    head = "".join(f"<th>{sample_text_html(c)}</th>" for c in report["columns"] if c)
    rows = ""
    for row in report["rows"]:
        cells = [c for c in row if c]
        rows += "<tr>" + "".join(f"<td>{sample_text_html(c)}</td>" for c in cells) + "</tr>"
    notes = "".join(f"<p class='small'>{sample_text_html(n)}</p>" for n in report["notes"])
    image = _sample_xray_svg() if report["slug"] == "x-ray-report" else ""
    file_href = f"/reports/sample/file?sample={report['slug']}"
    toggle = ("<div class='langtoggle' role='group' aria-label='Language'>"
              "<button type='button' id='lang-en' onclick=\"setClinicLang('en')\">English</button>"
              "<button type='button' id='lang-kn' onclick=\"setClinicLang('kn')\">ಕನ್ನಡ</button></div>")
    return f"""{toggle}<div class='card'><a class='btn btn2' href='/patient?mode=demo#reports' data-i18n='backReports'>‹ Back to Reports</a>
    <div class='samplepaper'><span class='samplebadge' data-i18n='sample'>SAMPLE</span>
    <h3>{report_title_html(report['title'])}</h3>
    <p class='small'><span data-i18n='dateLabel'>Date:</span> {html.escape(report['report_date'])} · {sample_text_html(report['subtitle'])}</p>
    <p class='small'><b data-i18n='patientLabel'>Patient:</b> <span data-i18n='samplePatient'>Sample Patient</span> · <b data-i18n='hospital'>Hospital:</b> City Care Clinic (<span data-i18n='demoWord'>Demo</span>)</p>
    {image}<table class='sampletable'><thead><tr>{head}</tr></thead><tbody>{rows}</tbody></table>
    {notes}<p class='small'><b data-i18n='sampleDummyWarning'>SAMPLE dummy report only. Not for medical use.</b></p></div>
    <div class='sampleactions'><a class='btn' target='_blank' rel='noopener' href='{file_href}' data-i18n='view'>View</a>
    <a class='btn btn2' href='{file_href}&download=1' data-i18n='download'>Download</a></div></div>{JS_LANG}"""

def history_groups_html(conn, mode, hospital, slug, phone, demo_samples=False, doctor_id=None):
    """Previous History: Reports / Prescriptions / Previous Visits groups."""
    hist = patient_history(conn, mode, hospital["id"], phone,
                           doctor_id=doctor_id) if _valid_mobile(phone) else {
        "reports": [], "prescriptions": [], "visits": []}
    out = ""
    # Reports group
    out += "<h4 class='histhead' data-i18n='reports'>📄 Reports</h4>"
    if hist["reports"]:
        out += "".join(_history_report_card(r, phone, mode, slug) for r in hist["reports"])
    elif demo_samples:
        for r in DEMO_SAMPLE_REPORTS:
            if r["title"] == "Prescription":
                continue
            out += _sample_report_card(r)
    else:
        out += "<p class='small' data-i18n='noReports'>No reports yet.</p>"
    # Prescriptions group
    out += "<h4 class='histhead' data-i18n='prescriptions'>💊 Prescriptions</h4>"
    if hist["prescriptions"]:
        out += "".join(_history_report_card(r, phone, mode, slug) for r in hist["prescriptions"])
    elif demo_samples:
        for r in DEMO_SAMPLE_REPORTS:
            if r["title"] != "Prescription":
                continue
            out += _sample_report_card(r)
    else:
        out += "<p class='small' data-i18n='noPrescriptions'>No prescriptions yet.</p>"
    # Previous Visits group (token history)
    out += "<h4 class='histhead' data-i18n='previousVisits'>🗓 Previous Visits</h4>"
    if hist["visits"]:
        for v in hist["visits"]:
            doc = v.get("doctor_name") or "Doctor"
            spec = f" · {specialty_html(v['doctor_specialty'])}" if v.get("doctor_specialty") else ""
            doc_html = ("<span data-kn-text='ವೈದ್ಯರು'>Doctor</span>" if doc == "Doctor"
                        else html.escape(doc))
            out += f"""<div class='reportcard'><div class='reporticon'>🎟</div>
            <div class='reportinfo'><b><span data-i18n='token'>Token</span> {v['token']} · {doc_html}{spec}</b>
            <span>{html.escape(v['day'] or '')} · {status_html(v['status'] or '')}</span></div></div>"""
    elif demo_samples:
        out += """<div class='reportcard'><div class='reporticon'>🎟</div>
        <div class='reportinfo'><b><span data-i18n='token'>Token</span> 4 · Dr. Rao <span class='samplebadge' data-i18n='sample'>SAMPLE</span></b>
        <span>2026-12-18 · <span data-kn-text='ಮುಗಿದಿದೆ'>done</span></span></div></div>"""
    else:
        out += "<p class='small' data-i18n='noVisits'>No previous visits yet.</p>"
    return out

def staff_history_details(conn, mode, hospital, phone, doctor_id=None):
    """History button on reception/doctor patient row (same hospital only).

    Doctor page passes the locked doctor_id so previous visits are only that
    doctor's; reception passes none and sees all doctors' history.
    """
    if not hospital:
        return ""
    slug = hospital.get("slug") or ""
    return (f"<details class='staffhistory'><summary>History</summary>"
            f"<div class='histbox'>{history_groups_html(conn, mode, hospital, slug, phone, doctor_id=doctor_id)}</div></details>")

def reports_section(conn, mode, hospital, slug, reports_phone="", reports_msg="",
                    booked_phone="", booked_name=""):
    """Patient Previous History: only cards, View/Download. Hospital uploads.

    Grouped Reports / Prescriptions / Previous Visits for the booked token
    mobile (or reports_phone). If mobile unknown, collapsed Show My Reports
    asks mobile only.
    """
    phone = _clean_phone(reports_phone or booked_phone)
    known_phone = phone if _valid_mobile(phone) else ""
    msg_html = ""
    if reports_msg:
        cls = "ok" if reports_msg.startswith(("Report saved", "Report deleted")) else "err"
        msg_html = f"<p class='{cls}' data-i18n-msg>{html.escape(reports_msg)}</p>"
    cards = history_groups_html(conn, mode, hospital, slug, known_phone,
                                demo_samples=(mode == "demo" and not known_phone))
    if mode != "demo" and not known_phone:
        cards = "<p class='small' data-i18n='enterMobileReports'>Enter your mobile below to see your reports and previous visits.</p>" + cards
    find_html = ""
    if not known_phone:
        find_html = f"""<details class='findreports'><summary data-i18n='showReports'>Show My Reports</summary>
    <form method='get' action='/patient#reports'><input type='hidden' name='mode' value='{mode}'>
    <input type='hidden' name='hospital' value='{slug}'>
    <label data-i18n='myMobile'>My mobile number</label>
    <input name='reports_phone' type='tel' inputmode='numeric' maxlength='10' pattern='[6-9][0-9]{{9}}' title='Enter 10 digit mobile number' data-i18n-title='enterMobileTitle' placeholder='10 digit mobile' data-i18n-ph='mobilePh' required>
    <button type='submit' class='btn2' style='width:100%;margin-top:8px' data-i18n='showReports'>Show My Reports</button></form></details>"""
    return f"""<div class='sectiontitle' id="reports"><span data-i18n='reports'>📄 Reports</span><span class='small' data-i18n='previousHistory'>Previous History · View / Download</span></div>
    <div class='card'>{msg_html}{cards}{find_html}</div>"""

def hospital_reports_card(mode, hospital, reports_msg=""):
    """Hospital-only upload: patient name, mobile, report type, date, file."""
    if not hospital:
        return ""
    slug = hospital.get("slug") or ""
    msg_html = ""
    if reports_msg:
        cls = "ok" if reports_msg.startswith(("Report saved", "Report deleted")) else "err"
        msg_html = f"<p class='{cls}'>{html.escape(reports_msg)}</p>"
    opts = "".join(f"<option value='{c}'>{c}</option>" for c in REPORT_CATEGORIES)
    return f"""<div class='card' id="upload-report"><h3>📄 Upload Patient Report</h3>{msg_html}
    <form method='post' action='/reports/upload' enctype='multipart/form-data'>
    <input type='hidden' name='mode' value='{mode}'><input type='hidden' name='hospital' value='{html.escape(slug, quote=True)}'>
    <div class='grid'><div><label>Patient name *</label><input name='name' required autocomplete='off' placeholder='Patient name'></div>
    <div><label>Patient mobile *</label><input name='phone' type='tel' inputmode='numeric' maxlength='10' pattern='[6-9][0-9]{{9}}' title='Enter 10 digit mobile number' required autocomplete='off' placeholder='10 digit mobile'></div></div>
    <div class='grid'><div><label>Report type *</label><select name='report_type' required>{opts}</select></div>
    <div><label>Report date</label><input name='report_date' type='date' max='{today_str()}' value='{today_str()}'></div></div>
    <label>Report photo / PDF *</label><input id='report-file' name='report_file' type='file' required accept='.pdf,.jpg,.jpeg,.png,.webp,application/pdf,image/*'>
    <p class='small' id='report-file-status'></p>
    <button type='submit' style='width:100%'>Upload Report ›</button>
    <p class='small'>Patient will see this report in Reports for the same mobile number. Photo/PDF, max 5 MB.</p>
    </form></div>{JS_REPORTS}"""

def patient_body(conn, mode, msg="", booked=None, doctor_id=None, account=None,
                 hospital=None, hospitals=None, needs_select=False,
                 reports_phone="", reports_msg="", clear_last_token=False,
                 initial_tab=""):
    body = account_banner(mode, f"Hello {account['name']}") if account else ""
    lang_toggle = '<div class=\'langtoggle\' role=\'group\' aria-label=\'Language\'><button type=\'button\' id=\'lang-en\' onclick="setClinicLang(\'en\')">English</button><button type=\'button\' id=\'lang-kn\' onclick="setClinicLang(\'kn\')">ಕನ್ನಡ</button></div>'
    if needs_select:
        body += lang_toggle + "<div class='card'><h3 data-i18n='selectHospital'>Select hospital</h3>"
        for h in hospitals or []:
            area = f" · {html.escape(h['area'])}" if h.get("area") else ""
            timing = hospital_timing(h)
            timing_html = (f" · 🕘 <span{_kn_attr(timing_kn(timing))}>"
                           f"{html.escape(timing)}</span>") if timing else ""
            body += (f"<div class='row'><div><b>🏥 {html.escape(h['hospital_name'])}</b>"
                     f"<div class='small'>{area.strip(' ·')}{timing_html}</div></div>"
                     f"<a class='btn' href='/h/{html.escape(h['slug'], quote=True)}' data-i18n='bookHere'>Book here</a></div>")
        return body + "</div>" + JS_LANG
    if not hospital:
        return body + lang_toggle + ("<div class='card'><h3 data-i18n='noHospitalYet'>No hospital registered yet</h3>"
                       "<p class='small' data-i18n='hospitalSignupFirst'>Hospital must sign up first. Then patients can book here.</p></div>") + JS_LANG
    if booked:
        doctor_id = booked[0].get("doctor_id", doctor_id)
    if booked or doctor_id not in (None, ""):
        doctor = get_doctor(conn, mode, doctor_id, hospital["id"])
    else:  # default to first Available doctor (skip On Leave)
        _docs = ensure_doctors(conn, mode, hospital["id"])
        doctor = next((d for d in _docs if not doctor_on_leave(d)), _docs[0])
    state = queue_state(conn, mode, doctor_id=doctor["id"], hospital_id=hospital["id"])
    serving = state["serving"]["token"] if state["serving"] else "Not started"
    board = ""
    doc_chips = ""
    selected_estimate = ""
    selected_next = "-"
    for d in state["doctors"]:
        ds = queue_state(conn, mode, doctor_id=d["id"], hospital_id=hospital["id"])
        now_tok = ds["serving"]["token"] if ds["serving"] else "-"
        _leave = doctor_on_leave(d)
        board += (f"<div class='docline'>{doctor_avatar_svg(d['name'])}<div class='dinfo'><b>{html.escape(d['name'])}</b>"
                  f"<span>{specialty_html(d.get('specialty') or 'Doctor')}</span></div>"
                  f"<span class='qpill {'leavepill' if _leave else 'availpill'}'>"
                  f"<span data-i18n='{'onLeave' if _leave else 'available'}'>"
                  f"{'On Leave' if _leave else 'Available'}</span></span>"
                  f"<span class='qpill'><span data-i18n='nowWord'>Now</span> {now_tok}</span>"
                  f"<span class='qpill waitpill'><span data-i18n='waitingWord'>Waiting</span> {len(ds['waiting'])}</span></div>")
        next_token = max([r["token"] for r in ds["rows"]], default=0) + 1
        ahead = len(ds["waiting"]) + (1 if ds["serving"] else 0)
        wait_mins = round(ahead * ds["avg"])
        leave = doctor_on_leave(d)
        checked = " checked" if d["id"] == doctor["id"] and not leave else ""
        selected_cls = " selected" if d["id"] == doctor["id"] and not leave else ""
        if d["id"] == doctor["id"]:
            selected_next = next_token
            selected_estimate = (
                f"<b><span{_kn_attr(d['name'] + ' ಇಂದು ರಜೆಯಲ್ಲಿದ್ದಾರೆ')}>"
                f"{html.escape(d['name'])} is on leave today</span></b>"
                f"<span data-kn-text='ಬೇರೆ ವೈದ್ಯರನ್ನು ಆಯ್ಕೆಮಾಡಿ'>Select another doctor</span>"
                if leave else
                f"<b><span data-kn-text='ಮುಂದಿನ ಟೋಕನ್ ~{next_token}'>Next token ~{next_token}</span></b>"
                f"{html.escape(d['name'])} · <span data-kn-text='ಕಾಯುವಿಕೆ ~{wait_mins} ನಿಮಿಷ'>"
                f"wait ~{wait_mins} mins</span>")
        specialty = specialty_html(d.get("specialty") or "")
        busy = len(ds['waiting']) >= 3 and not leave
        avail_cls = " leave" if leave else (" busy" if busy else "")
        avail_key = "onLeave" if leave else ("busy" if busy else "available")
        avail_txt = "On Leave" if leave else ("Busy" if busy else "Available")
        doc_chips += (
            f"<label class='docchip{selected_cls}{' onleave' if leave else ''}'>"
            f"<input type='radio' name='doctor_id' value='{d['id']}'{checked}"
            f"{' disabled' if leave else ''} "
            f"data-next='{next_token}' data-wait='{wait_mins}' "
            f"data-doctor='{html.escape(d['name'], quote=True)}'>"
            f"<span class='chipbody'>{doctor_avatar_svg(d['name'])}<b>{html.escape(d['name'])}</b>"
            f"<span>{specialty}</span>"
            f"<span class='avail{avail_cls}'><i></i><span data-i18n='{avail_key}'>{avail_txt}</span></span></span></label>")
    slug = html.escape(hospital.get("slug") or "", quote=True)
    body += hospital_banner(hospital)
    # Bottom-nav tabs: each panel shows only its own section.
    if initial_tab not in ("home", "my-tokens", "appointments", "profile"):
        initial_tab = ("my-tokens" if booked else
                       "profile" if (reports_phone or reports_msg) else "home")
    msg_html = (f"<div class='card {'ok' if any(w in msg for w in ('sent','cancelled','booked')) else 'err'}' data-i18n-msg>"
                f"{html.escape(msg)}</div>") if msg else ""
    def panel_msg(tab):
        return msg_html if initial_tab == tab else ""
    def panel_attrs(tab):
        return (f"class='tabpanel{' active' if initial_tab == tab else ''}' "
                f"data-panel='{tab}' id='{tab}'"
                f"{'' if initial_tab == tab else ' hidden'}")
    tokenpass = ""
    if booked:
        p, c = booked
        tokenpass = f"""<div class='card' id='tokenpass'><div class='small'><span class='livedot'></span><span data-i18n='yourToken'>Your token</span></div><div class='big'><span class='tokennum'>{p['token']}</span></div>
        <div><b data-i18n='hospital'>Hospital:</b> {html.escape(hospital_label({'hospital_name': p.get('hospital_name') or hospital['hospital_name'], 'area': p.get('hospital_area') or hospital.get('area')}))}<br><b data-i18n='doctor'>Doctor:</b> {doctor_label_html(p)}<br><b data-i18n='ahead'>Patients ahead:</b> {c['ahead']}<br><b data-i18n='approxTurn'>Approx your turn:</b> {time_html(fmt_time(c['turn']))}<br>
        <b data-i18n='distance'>Distance:</b> {p['distance_km']:g} <span data-i18n='km'>km</span> · <b data-i18n='travelApprox'>Travel approx:</b> {p['travel_mins']} <span data-i18n='mins'>mins</span><br>
        <b data-i18n='leaveHome'>Please leave home by:</b> {time_html(fmt_time(c['leave']))}</div>
        {'<div class="alert card" id="comenow"><b><span data-i18n=\"comeNow\">Please come now</span></b></div>' if c['come_now'] else ''}
        <p class='small' id='soundstate' data-i18n='soundOff'>Sound off</p>
        <button onclick='enableSound()' data-i18n='enableSound'>Enable sound</button> <button class='btn2' onclick='testSound()' data-i18n='testSound'>Test sound</button> <button class='btn2' onclick='muteSound()' data-i18n='mute'>Mute</button>
        <p class='small' data-i18n='vibrationNote'>Vibration works on Android; iPhone uses sound + banner.</p>
        {cancel_form(mode, slug, p['doctor_id'], p['token'], p['phone']) if p['status'] in ('waiting','serving') else "<p class='err'><span data-i18n='token'>Token</span> " + status_html(p['status']) + "</p>"}</div>{JS_ALERT}<script>try{{localStorage.setItem('clinicLastToken',JSON.stringify({{token:{p['token']},doctor:{json.dumps(doctor_label(p))},hospital:{json.dumps(hospital['hospital_name'])}}}))}}catch(e){{}}</script>"""
    opts = doctor_options(state["doctors"], doctor["id"])
    hospital_lat = repr(float(hospital["latitude"])) if hospital.get("latitude") is not None else "null"
    hospital_lng = repr(float(hospital["longitude"])) if hospital.get("longitude") is not None else "null"
    serving_html = (str(serving) if str(serving).isdigit()
                    else "<span data-i18n='notStarted'>Not started</span>")
    body += f"""<div class='langtoggle' role='group' aria-label='Language'><button type='button' id='lang-en' onclick="setClinicLang('en')">English</button><button type='button' id='lang-kn' onclick="setClinicLang('kn')">ಕನ್ನಡ</button></div>
    <div data-initial-tab="{initial_tab}"></div>
    <section {panel_attrs('home')}>{panel_msg('home')}<div class='stat now nowcard'><div class='nowlabel'><span data-i18n='nowServing'>NOW SERVING</span> <span class='livepill'><span class='livedot'></span><span data-i18n='live'>LIVE</span></span><span class='small' data-i18n='{'liveQueueDemo' if mode=='demo' else 'liveQueueClinic'}'>Live queue · {'Demo sample queue' if mode=='demo' else 'Live clinic'}</span></div>
    <div class='nowmain'><div><div class='nowtoken'><span data-i18n='token'>Token</span> <span class='tokennum'>{serving_html}</span></div>
    <div class='small'>{doctor_label_html(doctor)} · <span data-i18n='{'onLeave' if doctor_on_leave(doctor) else 'available'}'>{doctor_status(doctor)}</span> · <span data-i18n='consultation'>Consultation</span></div>
    <span class='timepill'>🕘 {time_html(fmt_time(now()))}</span></div>
    <div class='tokencircle' aria-hidden='true'><b>{serving if str(serving).isdigit() else '–'}</b><span>🎟</span></div></div></div>
    <div class='stats duo'><div class='stat wait'><span class='sicon'>👥</span><span class='slabel' data-i18n='waiting'>Waiting</span><span class='svalue'>{len(state['waiting'])}</span><span class='ssub' data-i18n='personQueue'>person in queue</span></div>
    <div class='stat next'><span class='sicon'>→</span><span class='slabel' data-i18n='nextToken'>Next Token</span><span class='svalue'>~{selected_next}</span><span class='ssub' data-i18n='getReady'>Get ready</span></div></div>
    <div class='card quickbook'><form id="quickbook-form" method="post" action="/book">
    <input type="hidden" name="mode" value="{mode}"><input type="hidden" name="hospital" value="{slug}">
    <div class='quickhead'><h3 data-i18n='selectDoctor'>Select Doctor</h3><button type="button" class="seeall" id="see-all-doctors" aria-expanded="false" aria-controls="docchips" data-i18n="seeAll">See all ›</button></div>
    <label class='sr' data-i18n='selectDoctor'>Select doctor</label><div class="docchips" id="docchips">{doc_chips}</div>
    <div class='sectiontitle'><span data-i18n='quickBook'>⚡ Quick Book</span><span class='small' data-i18n='bookHome'>Book token from home · No login</span></div>
    <div class="grid"><div><label data-i18n='name'>Name *</label><input id="qb-name" name="name" required autocomplete="off" placeholder="Your name" data-i18n-ph='yourNamePh' value=""></div>
    <div><label data-i18n='mobile'>Mobile *</label><input id="qb-phone" name="phone" type="tel" inputmode="numeric" maxlength="10" pattern="[6-9][0-9]{{9}}" title="Enter 10 digit mobile number" data-i18n-title='enterMobileTitle' required autocomplete="off" placeholder="10 digit mobile" data-i18n-ph='mobilePh' value=""></div></div>
    <label data-i18n='email'>Email for confirmation</label><input id="qb-email" name="email" type="email" autocomplete="off" placeholder="you@example.com" data-i18n-ph='emailPh' value="">
    <button type="button" class="btn2 locbtn" onclick="allowPatientLocation({hospital_lat},{hospital_lng})" data-i18n='allowLoc'>📍 Allow my location</button>
    <p class='small' id='location-status' data-i18n='locationHint'>One tap — live location will show your exact address + distance automatically.</p>
    <div class="exactloc" id="exact-location" hidden aria-live="polite"><div class="loctitle" data-i18n='exactLocation'>📍 Your exact location</div><div class="addr" id="exact-address"></div><div class="area" id="exact-area"></div><div class="coords" id="exact-coords"></div><div class="locmeta"><span id="exact-meta"></span><a id="exact-maps" href="#" target="_blank" rel="noopener" data-i18n='openMaps'>Open in Maps ›</a></div></div>
    <details class="optdetails" id="manual-distance"><summary data-i18n='changeDistance'>Change distance</summary>
    <p class='small' data-i18n='manualDistanceHint'>Only if live location is not allowed or wrong, enter distance manually.</p>
    <div class="grid"><div><label data-i18n='distanceKm'>Distance km</label><input id="distance_km" name="distance_km" type="number" min="0" step="0.1" value="1.5" required onchange="setDistance(this.value)"></div>
    <div><label data-i18n='travelMinsOptional'>Travel mins (optional)</label><input id="travel_mins" name="travel_mins" type="number" min="1" value="5" placeholder="Auto" data-i18n-ph='autoPh'></div></div></details>
    <div class="bookbar"><div class="estimate" id="book-estimate">{selected_estimate}</div><button type="submit" data-i18n='bookToken'{' disabled' if doctor_on_leave(doctor) else ''}>Book Token ›</button></div>
    </form>{JS_LOCATION}{JS_QUICK}</div></section>
    <section {panel_attrs('my-tokens')}>{panel_msg('my-tokens')}
    <div class='sectiontitle'><span data-i18n='my-tokens'>🎟 My Tokens</span><span class='small' data-i18n='yourBooked'>Your booked token</span></div>
    {tokenpass}
    <div class='card'>{'<div><b><span data-i18n=\'token\'>Token</span> ' + str(booked[0]['token']) + '</b> · ' + doctor_label_html(booked[0]) + ' · ' + status_html(booked[0]['status']) + '</div><p>' + (cancel_form(mode, slug, booked[0]['doctor_id'], booked[0]['token'], booked[0]['phone']) if booked[0]['status'] in ('waiting','serving') else '') + '</p>' if booked else '<div id="my-last-token" class=\'small\' data-i18n=\'noTokenPhone\'>No token booked on this phone yet. Book on Home, your token will show here.</div>'}
    <details><summary data-i18n='trackToken'>Track token</summary><form method="get" action="/track"><input type="hidden" name="mode" value="{mode}"><input type="hidden" name="hospital" value="{slug}">
    <label data-i18n='selectDoctor'>Select doctor</label><select name="doctor_id">{opts}</select>
    <div class="grid"><input name="token" type="number" required placeholder="Token number" data-i18n-ph='tokenNumberPh'><button data-i18n='track'>Track</button></div></form></details>
    <details><summary data-i18n='cancelToken'>Cancel Token</summary>
    <form method="post" action="/cancel_token" onsubmit="return confirm(window.clinicLang==='kn'?'ಈ ಟೋಕನ್ ರದ್ದುಮಾಡಬೇಕೆ?':'Cancel this token?')">
    <input type="hidden" name="mode" value="{mode}"><input type="hidden" name="hospital" value="{slug}">
    <label data-i18n='selectDoctor'>Select Doctor</label><select name="doctor_id">{opts}</select>
    <div class="grid"><input name="token" type="number" required placeholder="Token number" data-i18n-ph='tokenNumberPh'>
    <input name="phone" type="tel" inputmode="numeric" maxlength="10" pattern="[6-9][0-9]{{9}}" required placeholder="10 digit mobile" data-i18n-ph='mobilePh' title="Enter 10 digit mobile number" data-i18n-title='enterMobileTitle'></div>
    <button type="submit" class="cancelbtn" data-i18n='cancelToken'>Cancel Token</button></form></details>
    {'<script>try{localStorage.removeItem(\'clinicLastToken\')}catch(e){}</script>' if clear_last_token else ''}</div></section>
    <section {panel_attrs('appointments')}>{panel_msg('appointments')}
    <div class='sectiontitle'><span data-i18n='doctorQueue'>🩺 Doctor queue</span><span class='small' data-i18n='allDoctors'>Appointments · All doctors</span></div>
    <div class='card queuecard'>{board}</div></section>
    <section {panel_attrs('profile')}>{panel_msg('profile')}
    <div class='sectiontitle'><span data-i18n='profile'>👤 Profile</span><span class='small' data-i18n='thisBooking'>This booking</span></div>
    <div class='card'><div class='profilegrid'>
    <div class='small'><span data-i18n='namePlain'>Name</span><b id="profile-name">{html.escape(booked[0]['name']) if booked else "<span data-i18n='bookFirst'>Book a token first</span>"}</b></div>
    <div class='small'><span data-i18n='mobilePlain'>Mobile</span><b id="profile-phone">{html.escape(booked[0]['phone']) if booked else "<span data-i18n='bookFirst'>Book a token first</span>"}</b></div>
    <div class='small'><span data-i18n='emailPlain'>Email</span><b id="profile-email">{html.escape(booked[0]['email']) if booked and booked[0].get('email') else ("<span data-i18n='notGiven'>Not given</span>" if booked else "<span data-i18n='bookFirst'>Book a token first</span>")}</b></div>
    <div class='small'><span data-i18n='hospitalPlain'>Hospital</span><b>{html.escape(hospital['hospital_name'])}{' · ' + html.escape(hospital['area']) if hospital.get('area') else ''}</b></div>
    </div><p class='small' data-i18n='noLoginDetails'>No patient login. Your details show here only after you book a token.</p>
    <a class='reportslink' href='#reports'><span>📄</span><span><b data-i18n='myReports'>My Reports</b><br><span class='small' data-i18n='viewDownloadReports'>View or download your reports</span></span><span class='arrow'>›</span></a></div>
    {reports_section(conn, mode, hospital, slug, reports_phone, reports_msg,
                    booked[0]['phone'] if booked else '', booked[0]['name'] if booked else '')}</section>
    {JS_LANG}{bottom_nav(mode, slug, active=initial_tab)}"""
    return body

def staff_allowed(environ, mode):
    pin = os.environ.get("STAFF_PIN", "")
    if mode == "demo" or not pin:
        return True
    qs = parse_qs(environ.get("QUERY_STRING", ""))
    return qs.get("pin", [""])[0] == pin

def application(environ, start_response):
    path = environ.get("PATH_INFO", "/")
    qs = parse_qs(environ.get("QUERY_STRING", ""))
    mode = qs.get("mode", ["demo"])[0]
    if mode not in ("demo", "live"):
        mode = "demo"
    doctor_id = qs.get("doctor_id", [None])[0]
    hospital_slug = qs.get("hospital", [None])[0]
    conn = db()
    if mode == "demo":
        seed_demo(conn)
    status, ctype, out = "200 OK", "text/html; charset=utf-8", ""
    extra_headers = []
    patient_acct = session_account(conn, environ, "patient")
    hospital_acct = session_account(conn, environ, "hospital")
    doctor_lock = doctor_lock_info(conn, environ, hospital_acct)
    base = base_url(environ)
    def locked_page(request_mode, msg=""):
        return page("Doctor",
                    doctor_locked_notice_body(request_mode, hospital_acct,
                                              doctor_lock, msg),
                    request_mode, "hospital", "/doctor", doctor_locked=True)
    def doctor_page(request_mode, msg=""):
        context = doctor_context_hospital(conn, request_mode, hospital_acct)
        locked_doctor = None
        if (doctor_lock and context
                and doctor_lock["mode"] == request_mode
                and doctor_lock["hospital_id"] == int(context["id"])):
            locked_doctor = doctor_lock["doctor"]
        return page("Doctor",
                    doctor_body(conn, request_mode, hospital=hospital_acct,
                                msg=msg, locked_doctor=locked_doctor,
                                lock=doctor_lock, context_hospital=context),
                    request_mode, "hospital", "/doctor",
                    doctor_locked=bool(doctor_lock))
    def redirect(loc, headers=None):
        start_response("303 See Other", [("Location", loc)] + (headers or []))
        return [b""]
    def patient_page(body_mode, ctx, msg="", booked=None, doc_id=None,
                     reports_phone="", reports_msg="", clear_last_token=False,
                     initial_tab=""):
        hosp = ctx.get("hospital")
        return page("Clinic Token Queue",
                    patient_body(conn, body_mode, msg, booked, doc_id, patient_acct,
                                 hospital=hosp, hospitals=ctx.get("hospitals"),
                                 needs_select=ctx.get("needs_select", False),
                                 reports_phone=reports_phone, reports_msg=reports_msg,
                                 clear_last_token=clear_last_token,
                                 initial_tab=initial_tab),
                    body_mode, "patient", "/patient",
                    hospital_slug=hosp.get("slug") if hosp else None)
    try:
        if environ["REQUEST_METHOD"] == "POST" and path == "/reports/upload":
            if doctor_lock:
                out = locked_page(mode, "Doctor lock is on. Unlock with hospital "
                                        "password to use hospital admin / Reception.")
            # Hospital only: patient side never uploads reports.
            elif True:
                length = int(environ.get("CONTENT_LENGTH") or 0)
                if length > MAX_REPORT_BYTES + 262144:
                    if not hospital_acct:
                        return redirect(f"/hospital/login?mode={mode}")
                    out = page("Reception", reception_body(
                        conn, mode, hospital=hospital_acct, base=base,
                        reports_msg="Report file must be 5 MB or smaller"),
                        mode, "hospital", "/reception")
                else:
                    raw = environ["wsgi.input"].read(length)
                    try:
                        form, files = parse_multipart(environ.get("CONTENT_TYPE", ""), raw)
                    except ValueError as e:
                        form, files = {}, {}
                        upload_error = str(e)
                    else:
                        upload_error = ""
                    mode = form.get("mode", mode)
                    if mode not in ("demo", "live"):
                        mode = "demo"
                    if not hospital_acct:
                        return redirect(f"/hospital/login?mode={mode}")
                    if mode == "demo":
                        seed_demo(conn)
                    # Always the logged-in hospital; slug in form cannot switch it.
                    hosp = hospital_acct
                    phone = form.get("phone", "")
                    if upload_error:
                        out = page("Reception", reception_body(
                            conn, mode, hospital=hosp, base=base,
                            reports_msg=upload_error), mode, "hospital", "/reception")
                    else:
                        filename, _ctype, data = files.get("report_file", ("", "", b""))
                        try:
                            saved = save_report(conn, mode, hosp["id"], form.get("name"),
                                                phone, form.get("report_type") or form.get("title"),
                                                form.get("report_date"), filename, data)
                            out = page("Reception", reception_body(
                                conn, mode, hospital=hosp, base=base,
                                reports_msg=(f"Report saved: {saved['title']} for "
                                             f"{saved['name']} ({saved['phone']})")),
                                mode, "hospital", "/reception")
                        except ValueError as e:
                            out = page("Reception", reception_body(
                                conn, mode, hospital=hosp, base=base,
                                reports_msg=str(e)), mode, "hospital", "/reception")
        elif environ["REQUEST_METHOD"] == "POST":
            length = int(environ.get("CONTENT_LENGTH") or 0)
            form = {k: v[0] for k, v in parse_qs(environ["wsgi.input"].read(length).decode()).items()}
            mode = form.get("mode", mode)
            if mode not in ("demo", "live"):
                mode = "demo"
            doctor_id = form.get("doctor_id", doctor_id)
            hospital_slug = form.get("hospital", hospital_slug)
            if mode == "demo":
                seed_demo(conn)
            if path in ("/patient/signup", "/patient/login"):
                ctx = resolve_hospital_context(conn, mode, hospital_slug)
                hosp = ctx.get("hospital")
                dest = f"/patient?mode={ctx['mode']}" + (f"&hospital={hosp['slug']}" if hosp else "")
                return redirect(dest)
            if path in ("/hospital/signup", "/hospital/login"):
                role = "hospital"
                kind = path.rsplit("/", 1)[1]
                ctx = resolve_hospital_context(conn, mode, hospital_slug) if role == "patient" else {}
                hosp = ctx.get("hospital")
                if hosp:
                    mode = ctx["mode"]
                try:
                    if role == "patient" and kind == "signup":
                        acct = create_patient_account(conn, form.get("name"), form.get("phone"),
                                                      form.get("email", ""), form.get("password", ""))
                    elif role == "patient":
                        acct = login_patient_account(conn, form.get("phone"), form.get("password", ""))
                    elif kind == "signup":
                        acct = create_hospital_account(
                            conn, form.get("hospital_name"), form.get("identifier"),
                            form.get("password", ""), form.get("area", ""),
                            phone=form.get("phone", ""), email=form.get("email", ""),
                            open_time=form.get("open_time", ""),
                            close_time=form.get("close_time", ""), maps_url=form.get("maps_url", ""),
                            latitude=form.get("latitude"), longitude=form.get("longitude"))
                    else:
                        acct = login_hospital_account(conn, form.get("identifier"), form.get("password", ""))
                    token = create_session(conn, role, acct["id"])
                    if role == "patient":
                        dest = f"/patient?mode={mode}" + (f"&hospital={hosp['slug']}" if hosp else "")
                    else:
                        # Real hospital account always lands on its live hub,
                        # even if Sign Up was opened from the Demo toggle.
                        dest = "/hospital?mode=live"
                    return redirect(dest, [("Set-Cookie", session_cookie_header(environ, token))])
                except ValueError as e:
                    title = ("Patient " if role == "patient" else "Hospital ") + ("Sign Up" if kind == "signup" else "Login")
                    out = page(title, auth_body(role, kind, mode, str(e), form, hospital=hosp),
                               mode, "landing", path)
            elif path == "/logout":
                delete_session(conn, environ)
                return redirect(f"/?mode={mode}",
                                [("Set-Cookie", clear_cookie_header(environ))])
            elif path in ("/walkin", "/add_doctor", "/edit_doctor", "/delete_doctor",
                          "/doctor_availability", "/action", "/edit_hospital",
                          "/doctor_lock", "/doctor_unlock") and not hospital_acct:
                return redirect(f"/hospital/login?mode={mode}")
            elif path == "/doctor_lock":
                context = doctor_context_hospital(conn, mode, hospital_acct)
                try:
                    set_doctor_lock(conn, environ, hospital_acct, mode, context,
                                    doctor_id)
                    return redirect(f"/doctor?mode={mode}")
                except ValueError as e:
                    out = doctor_page(mode, str(e))
            elif path == "/doctor_unlock":
                try:
                    clear_doctor_lock(conn, environ, hospital_acct,
                                      form.get("password", ""))
                    return redirect(f"/doctor?mode={mode}")
                except ValueError as e:
                    out = doctor_page(mode, str(e))
            elif doctor_lock and path in ("/walkin", "/add_doctor", "/edit_doctor",
                                          "/delete_doctor", "/doctor_availability",
                                          "/edit_hospital", "/reports/delete"):
                # Locked doctor cannot use Reception/admin for any doctor.
                # Unlock with hospital password first; then admin sees all.
                out = locked_page(mode, "Doctor lock is on. Unlock with hospital "
                                        "password to use Reception / hospital admin "
                                        "for all doctors.")
            elif path == "/edit_hospital":
                try:
                    updated = update_hospital_profile(
                        conn, hospital_acct["id"], form.get("hospital_name"),
                        area=form.get("area", ""), phone=form.get("phone", ""),
                        email=form.get("email", ""), open_time=form.get("open_time", ""),
                        close_time=form.get("close_time", ""), maps_url=form.get("maps_url", ""),
                        latitude=form.get("latitude"), longitude=form.get("longitude"))
                    out = page("Hospital", hospital_body(mode, updated, base,
                               msg=""), mode, "hospital", "/hospital")
                    out = out.replace("<h3>Hospital details</h3>",
                                      "<h3>Hospital details</h3><p class='ok'>Hospital details saved.</p>", 1)
                except ValueError as e:
                    # Keep typed values visible for correction, slug unchanged.
                    shown = {**hospital_acct, **{k: form.get(k, "") for k in
                             ("hospital_name", "area", "phone", "email",
                              "open_time", "close_time", "maps_url", "latitude", "longitude")}}
                    out = page("Hospital", hospital_body(mode, shown, base, msg=str(e)),
                               mode, "hospital", "/hospital")
            elif path == "/reports/delete":
                if not hospital_acct:
                    return redirect(f"/hospital/login?mode={mode}")
                phone = form.get("phone", "")
                try:
                    gone = delete_report(conn, form.get("id"), mode,
                                         hospital_acct["id"], phone)
                    out = page("Reception", reception_body(
                        conn, mode, hospital=hospital_acct, base=base,
                        reports_msg=f"Report deleted: {gone['title']}"),
                        mode, "hospital", "/reception")
                except ValueError as e:
                    out = page("Reception", reception_body(
                        conn, mode, hospital=hospital_acct, base=base,
                        reports_msg=str(e)), mode, "hospital", "/reception")
            elif path == "/cancel_token":
                ctx = resolve_hospital_context(conn, mode, hospital_slug)
                mode = ctx["mode"]; hosp = ctx.get("hospital")
                if not hosp:
                    out = patient_page(mode, ctx, "Select hospital first")
                else:
                    try:
                        gone = cancel_patient_token(conn, mode, hosp["id"], doctor_id,
                                                    form.get("token"), form.get("phone"))
                        out = patient_page(
                            mode, ctx,
                            f"Token {gone['token']} cancelled. Queue updated.",
                            doc_id=gone["doctor_id"], clear_last_token=True,
                            initial_tab="my-tokens")
                    except ValueError as e:
                        out = patient_page(mode, ctx, str(e), doc_id=doctor_id,
                                           initial_tab="my-tokens")
            elif path == "/book":
                ctx = resolve_hospital_context(conn, mode, hospital_slug)
                mode = ctx["mode"]; hosp = ctx.get("hospital")
                if not hosp:
                    msg = ("Select hospital first" if ctx.get("needs_select")
                           else "No hospital registered yet")
                    out = patient_page(mode, ctx, msg, doc_id=doctor_id)
                else:
                    try:
                        p, c, state, mail_msg = book_patient(
                            conn, mode, form.get("name"), form.get("phone"),
                            form.get("email", ""), form.get("distance_km", 5),
                            form.get("travel_mins") or None, "home", doctor_id,
                            hospital_id=hosp["id"])
                        msg = mail_msg or "Token booked. Add email next time for confirmation mail."
                        out = patient_page(mode, ctx, msg, (p, c))
                    except ValueError as e:
                        out = patient_page(mode, ctx, str(e), doc_id=None)
            elif path == "/walkin":
                try:
                    p, c, state, _ = book_patient(conn, mode, form.get("name"), form.get("phone"),
                                                  form.get("email", ""), 0, 0, "walkin", doctor_id,
                                                  hospital_id=hospital_acct["id"])
                    out = page("Reception", reception_body(
                        conn, mode, f"Walk-in token {p['token']} added for {doctor_label(p)}. At clinic.",
                        doctor_id=p["doctor_id"], hospital=hospital_acct, base=base), mode, "hospital", "/reception")
                except ValueError as e:
                    out = page("Reception", reception_body(conn, mode, str(e), doctor_id=None,
                               hospital=hospital_acct, base=base), mode, "hospital", "/reception")
            elif path == "/add_doctor":
                try:
                    d = add_doctor(conn, mode, form.get("doctor_name"), form.get("specialty"),
                                   hospital_id=hospital_acct["id"])
                    out = page("Reception", reception_body(
                        conn, mode, f"Doctor added: {doctor_label(d)}", doctor_id=d["id"],
                        hospital=hospital_acct, base=base), mode, "hospital", "/reception")
                except ValueError as e:
                    out = page("Reception", reception_body(conn, mode, str(e), doctor_id=None,
                               hospital=hospital_acct, base=base), mode, "hospital", "/reception")
            elif path == "/edit_doctor":
                try:
                    d = edit_doctor(conn, mode, doctor_id, form.get("doctor_name"),
                                    form.get("specialty"), hospital_id=hospital_acct["id"])
                    out = page("Reception", reception_body(
                        conn, mode, f"Doctor updated: {doctor_label(d)}", doctor_id=d["id"],
                        hospital=hospital_acct, base=base), mode, "hospital", "/reception")
                except ValueError as e:
                    out = page("Reception", reception_body(conn, mode, str(e), doctor_id=None,
                               hospital=hospital_acct, base=base), mode, "hospital", "/reception")
            elif path == "/delete_doctor":
                try:
                    delete_doctor(conn, mode, doctor_id, hospital_id=hospital_acct["id"])
                    out = page("Reception", reception_body(conn, mode, "Doctor removed.",
                               hospital=hospital_acct, base=base), mode, "hospital", "/reception")
                except ValueError as e:
                    out = page("Reception", reception_body(conn, mode, str(e), doctor_id=None,
                               hospital=hospital_acct, base=base), mode, "hospital", "/reception")
            elif path == "/doctor_availability":
                try:
                    d = set_doctor_availability(conn, mode, doctor_id,
                                                form.get("status"),
                                                hospital_id=hospital_acct["id"])
                    msg = (f"{d['name']} is On Leave Today. Patients cannot book this doctor today."
                           if doctor_on_leave(d) else f"{d['name']} is Available.")
                    out = page("Reception", reception_body(
                        conn, mode, msg, doctor_id=d["id"],
                        hospital=hospital_acct, base=base), mode, "hospital", "/reception")
                except ValueError as e:
                    out = page("Reception", reception_body(conn, mode, str(e), doctor_id=None,
                               hospital=hospital_acct, base=base), mode, "hospital", "/reception")
            elif path == "/action":
                action = form.get("action")
                back = form.get("back", "/")
                doctor_actions = ("next", "complete_next", "absent_next")
                if doctor_lock:
                    # Server-enforced: locked session can act only on locked
                    # doctor, whatever back/doctor_id the form sends.
                    if (action == "reset_demo" or mode != doctor_lock["mode"]
                            or (doctor_id not in (None, "")
                                and str(doctor_id) != str(doctor_lock["doctor_id"]))):
                        out = locked_page(
                            mode,
                            f"Locked to {doctor_lock['doctor']['name']}. "
                            "Next / Complete / Absent only for "
                            f"{doctor_lock['doctor']['name']}, not another doctor. "
                            "Enter hospital password to unlock and change doctor.")
                    else:
                        try:
                            do_action(conn, mode, action, form.get("token"),
                                      doctor_lock["doctor_id"],
                                      hospital_id=doctor_lock["hospital_id"])
                        except ValueError as e:
                            out = doctor_page(mode, str(e))
                        else:
                            return redirect(f"/doctor?mode={mode}")
                elif back == "/doctor" or action in doctor_actions:
                    # No lock yet: doctor Next/Complete/Absent is not allowed
                    # for any doctor until 'I am Dr ...' is selected.
                    out = doctor_page(mode, "First select I am Dr … to lock this "
                                            "screen to your queue. Then Next / "
                                            "Complete / Absent will work only for you.")
                else:
                    # Reception / hospital admin (unlocked): all doctors.
                    try:
                        do_action(conn, mode, action, form.get("token"), doctor_id,
                                  hospital_id=hospital_acct["id"])
                    except ValueError as e:
                        out = page("Reception", reception_body(conn, mode, str(e), doctor_id=None,
                                   hospital=hospital_acct, base=base), mode, "hospital", "/reception")
                    else:
                        dest = back if back in ("/reception", "/hospital", "/") else "/reception"
                        loc = f"{dest}?mode={mode}" + (f"&doctor_id={doctor_id}" if doctor_id else "")
                        return redirect(loc)
            else:
                status = "404 Not Found"; out = "Not found"
        elif path == "/":
            out = page("Clinic Token Queue", landing_body(mode), mode)
        elif path.startswith("/h/"):
            slug = path[3:].strip("/")
            hosp = hospital_by_slug(conn, slug)
            if not hosp:
                status = "404 Not Found"
                out = page("Hospital not found",
                           "<div class='card'><h3>Hospital link not found</h3>"
                           "<p class='small'>Check the link or scan the QR again.</p></div>", mode)
            else:
                mode = "demo" if hosp.get("is_demo") else "live"
                if mode == "demo":
                    seed_demo(conn)
                ctx = {"hospital": hosp, "hospitals": [hosp], "needs_select": False, "mode": mode}
                out = patient_page(mode, ctx, doc_id=doctor_id)
        elif path in ("/patient/login", "/patient/signup"):
            ctx = resolve_hospital_context(conn, mode, hospital_slug)
            hosp = ctx.get("hospital")
            dest = f"/patient?mode={ctx['mode']}" + (f"&hospital={hosp['slug']}" if hosp else "")
            return redirect(dest)
        elif path in ("/hospital/login", "/hospital/signup"):
            role = "hospital"
            kind = path.rsplit("/", 1)[1]
            ctx = resolve_hospital_context(conn, mode, hospital_slug) if role == "patient" else {}
            hosp = ctx.get("hospital")
            if hosp:
                mode = ctx["mode"]
            if role == "patient" and patient_acct:
                dest = f"/patient?mode={mode}" + (f"&hospital={hosp['slug']}" if hosp else "")
                return redirect(dest)
            if role == "hospital" and hospital_acct:
                return redirect("/hospital?mode=live")
            title = ("Patient " if role == "patient" else "Hospital ") + ("Sign Up" if kind == "signup" else "Login")
            out = page(title, auth_body(role, kind, mode, hospital=hosp), mode, "landing", path)
        elif path == "/patient":
            ctx = resolve_hospital_context(conn, mode, hospital_slug)
            mode = ctx["mode"]; hosp = ctx.get("hospital")
            try:
                out = patient_page(mode, ctx, doc_id=doctor_id,
                                   reports_phone=qs.get("reports_phone", [""])[0])
            except ValueError as e:
                out = patient_page(mode, ctx, str(e), doc_id=None)
        elif path == "/reports/sample":
            report = sample_report(qs.get("sample", [""])[0])
            if not report:
                status = "404 Not Found"; out = page("Sample report not found",
                    "<div class='card'><h3>Sample report not found</h3></div>", "demo", "patient", "/patient")
            else:
                out = page(f"Sample {report['title']}", sample_report_body(report),
                           "demo", "patient", "/patient")
        elif path == "/reports/sample/file":
            report = sample_report(qs.get("sample", [""])[0])
            if not report:
                status = "404 Not Found"; ctype = "text/plain"; out = "Sample report not found"
            else:
                out = sample_report_pdf(report); ctype = "application/pdf"
                disp = "attachment" if qs.get("download", [""])[0] == "1" else "inline"
                extra_headers = [("Content-Disposition",
                                  f'{disp}; filename="sample-{report["slug"]}.pdf"'),
                                 ("X-Content-Type-Options", "nosniff"),
                                 ("Cache-Control", "private, no-store")]
        elif path == "/reports/file":
            ctx = resolve_hospital_context(conn, mode, hospital_slug)
            mode = ctx["mode"]; hosp = ctx.get("hospital")
            report = (get_report(conn, qs.get("id", [""])[0], mode, hosp["id"],
                                 qs.get("phone", [""])[0]) if hosp else None)
            fpath = (os.path.join(UPLOAD_DIR, os.path.basename(report["stored_name"]))
                     if report else "")
            if not report or not os.path.isfile(fpath):
                status = "404 Not Found"; ctype = "text/plain"; out = "Report not found"
            else:
                with open(fpath, "rb") as fh:
                    out = fh.read()
                ctype = report["content_type"]
                disp = "attachment" if qs.get("download", [""])[0] == "1" else "inline"
                safe_name = re.sub(r"[^A-Za-z0-9._-]+", "_", report["original_name"] or "report")
                extra_headers = [("Content-Disposition", f'{disp}; filename="{safe_name}"'),
                                 ("X-Content-Type-Options", "nosniff"),
                                 ("Cache-Control", "private, no-store")]
        elif path == "/hospital":
            if not hospital_acct:
                return redirect(f"/hospital/login?mode={mode}")
            out = (locked_page(mode, "Doctor lock is on. Unlock with hospital "
                                     "password to use hospital admin / Reception.")
                   if doctor_lock else
                   page("Hospital", hospital_body(mode, hospital_acct, base), mode, "hospital", "/hospital"))
        elif path == "/poster":
            # Poster is for the logged-in hospital only (its own link/QR).
            if not hospital_acct:
                return redirect(f"/hospital/login?mode={mode}")
            out = (locked_page(mode, "Doctor lock is on. Unlock with hospital "
                                     "password to use hospital admin / Reception.")
                   if doctor_lock else poster_page(hospital_acct, base, mode))
        elif path == "/track":
            ctx = resolve_hospital_context(conn, mode, hospital_slug)
            mode = ctx["mode"]; hosp = ctx.get("hospital")
            if not hosp:
                out = patient_page(mode, ctx, "Select hospital first" if ctx.get("needs_select") else "")
            else:
                token = int(qs.get("token", ["0"])[0] or 0)
                try:
                    doctor = get_doctor(conn, mode, doctor_id, hosp["id"])
                except ValueError as e:
                    out = patient_page(mode, ctx, str(e), doc_id=None)
                else:
                    state = queue_state(conn, mode, doctor_id=doctor["id"], hospital_id=hosp["id"])
                    p = next((r for r in state["rows"] if r["token"] == token), None)
                    if not p:
                        out = patient_page(mode, ctx, "Token not found today for this doctor",
                                           doc_id=doctor["id"])
                    else:
                        out = patient_page(mode, ctx, "", (p, calc_for(p, state)))
        elif path == "/appointments":
            if not hospital_acct:
                return redirect(f"/hospital/login?mode={mode}")
            if doctor_lock:
                out = locked_page(mode, "Doctor lock is on. Unlock with hospital "
                                        "password to see Appointments for all doctors.")
            elif not staff_allowed(environ, mode):
                out = page("Appointments", "<div class='card'>Staff PIN needed.</div>",
                           mode, "hospital", "/appointments")
            else:
                context = doctor_context_hospital(conn, mode, hospital_acct)
                out = page("Appointments",
                           appointments_body(conn, mode, hospital=hospital_acct,
                                             context_hospital=context,
                                             doctor_id=doctor_id,
                                             status=qs.get("status", ["all"])[0]),
                           mode, "hospital", "/appointments")
        elif path == "/history":
            if not hospital_acct:
                return redirect(f"/hospital/login?mode={mode}")
            if doctor_lock:
                out = locked_page(mode, "Doctor lock is on. Unlock with hospital "
                                        "password to see History for all doctors.")
            elif not staff_allowed(environ, mode):
                out = page("History", "<div class='card'>Staff PIN needed.</div>",
                           mode, "hospital", "/history")
            else:
                context = doctor_context_hospital(conn, mode, hospital_acct)
                out = page("History",
                           history_body(conn, mode, hospital=hospital_acct,
                                        context_hospital=context,
                                        date_value=qs.get("date", ["today"])[0]),
                           mode, "hospital", "/history")
        elif path == "/reception":
            if not hospital_acct:
                return redirect(f"/hospital/login?mode={mode}")
            if doctor_lock:
                # Reception/admin all-doctors view needs an unlocked session.
                out = locked_page(mode, "Doctor lock is on. Unlock with hospital "
                                        "password to use Reception for all doctors.")
            else:
                filt = None if doctor_id in (None, "", "all") else doctor_id
                # A doctor filter from another hospital must not leak that queue.
                if filt:
                    try:
                        get_doctor(conn, mode, filt, hospital_acct["id"])
                    except ValueError:
                        filt = None
                out = page("Reception", reception_body(conn, mode, doctor_id=filt, hospital=hospital_acct, base=base) if staff_allowed(environ, mode) else "<div class='card'>Staff PIN needed. Open with ?mode=live&pin=YOUR_PIN</div>", mode, "hospital", "/reception")
        elif path == "/doctor":
            if not hospital_acct:
                return redirect(f"/hospital/login?mode={mode}")
            if not staff_allowed(environ, mode):
                out = page("Doctor", "<div class='card'>Staff PIN needed.</div>",
                           mode, "hospital", "/doctor",
                           doctor_locked=bool(doctor_lock))
            else:
                # doctor_id in URL never switches doctor: locked doctor wins,
                # unlocked screen must first select 'I am Dr ...'.
                msg = ""
                if (doctor_lock and doctor_id not in (None, "")
                        and str(doctor_id) != str(doctor_lock["doctor_id"])):
                    msg = (f"Locked to {doctor_lock['doctor']['name']}. "
                           "Other doctor queue is not shown. Enter hospital "
                           "password to unlock and change doctor.")
                out = doctor_page(mode, msg)
        elif path == "/api/state":
            ctx = resolve_hospital_context(conn, mode, hospital_slug)
            mode = ctx["mode"]; hosp = ctx.get("hospital")
            ctype = "application/json"
            if not hosp:
                out = json.dumps({"mode": mode, "hospital": None,
                                  "hospitals": [{"name": h["hospital_name"], "slug": h["slug"],
                                                 "area": h.get("area") or ""}
                                                for h in ctx.get("hospitals", [])],
                                  "doctors": []})
            else:
                doctor = get_doctor(conn, mode, doctor_id, hosp["id"])
                state = queue_state(conn, mode, doctor_id=doctor["id"], hospital_id=hosp["id"])
                docs = []
                for d in state["doctors"]:
                    ds = queue_state(conn, mode, doctor_id=d["id"], hospital_id=hosp["id"])
                    docs.append({"id": d["id"], "name": d["name"], "specialty": d["specialty"],
                                 "serving": ds["serving"]["token"] if ds["serving"] else None,
                                 "waiting": len(ds["waiting"]), "today_total": ds["today_total"],
                                 "avg_mins": ds["avg"]})
                out = json.dumps({"mode": mode, "hospital": hosp["hospital_name"],
                                  "hospital_slug": hosp["slug"],
                                  "hospital_area": hosp.get("area") or "",
                                  "hospital_timing": hospital_timing(hosp),
                                  "hospital_phone": hosp.get("phone") or "",
                                  "hospital_maps_url": hosp.get("maps_url") or "",
                                  "hospital_latitude": hosp.get("latitude"),
                                  "hospital_longitude": hosp.get("longitude"),
                                  "doctor": doctor_label(doctor), "doctor_id": doctor["id"],
                                  "serving": state["serving"]["token"] if state["serving"] else None,
                                  "waiting": len(state["waiting"]), "today_total": state["today_total"],
                                  "avg_mins": state["avg"], "doctors": docs})
        elif path == "/health":
            ctype = "text/plain"; out = "ok"
        else:
            status = "404 Not Found"; out = "Not found"
    finally:
        conn.close()
    body_bytes = out if isinstance(out, bytes) else out.encode()
    start_response(status, [("Content-Type", ctype),
                            ("Content-Length", str(len(body_bytes)))] + extra_headers)
    return [body_bytes]

def _fmt_created(value):
    try:
        return fmt_time(datetime.fromisoformat(value))
    except Exception:
        return "-"

def appointments_body(conn, mode, hospital=None, context_hospital=None,
                      doctor_id=None, status="all"):
    """Booked appointments list, separate from the Reception queue.

    Today only, own hospital only (demo = demo sample hospital). Shows token,
    patient, doctor, booked time + approx turn, status and mobile.
    """
    context = context_hospital or hospital
    hid = context["id"] if context else None
    if hid is not None:
        ensure_doctors(conn, mode, hid)
    all_state = queue_state(conn, mode, hospital_id=hid)
    docs = all_state["doctors"]
    filt = None if doctor_id in (None, "", "all") else str(doctor_id)
    if filt and filt not in {str(d["id"]) for d in docs}:
        filt = None
    status = status if status in ("waiting", "serving", "done", "absent",
                                   "cancelled") else "all"
    banner = account_banner(mode, hospital["hospital_name"]) if hospital else ""
    demo_note = ("<p class='small'><b>DEMO sample appointments</b> · City Care Clinic.</p>"
                 if mode == "demo" else "")
    chips = "<div class='chips'>"
    chips += (f"<a class='btn{' btn2' if filt else ''}' "
              f"href='/appointments?mode={mode}&doctor_id=all&status={status}'>All doctors</a>")
    for d in docs:
        cls = "btn" if filt == str(d["id"]) else "btn btn2"
        chips += (f"<a class='{cls}' href='/appointments?mode={mode}"
                  f"&doctor_id={d['id']}&status={status}'>"
                  f"{'🔴' if doctor_on_leave(d) else '🟢'} {html.escape(d['name'])}</a>")
    chips += "</div><div class='chips'>"
    for value, label in (("all", "All status"), ("waiting", "Waiting"),
                         ("serving", "Serving"), ("done", "Done"),
                         ("absent", "Absent"), ("cancelled", "Cancelled")):
        cls = "btn" if status == value else "btn btn2"
        chips += (f"<a class='{cls}' href='/appointments?mode={mode}"
                  f"&doctor_id={filt or 'all'}&status={value}'>{label}</a>")
    chips += "</div>"
    rows_html = ""
    shown = 0
    for d in docs:
        if filt and str(d["id"]) != filt:
            continue
        state = queue_state(conn, mode, doctor_id=d["id"], hospital_id=hid)
        for p in state["rows"]:
            if status != "all" and p["status"] != status:
                continue
            shown += 1
            c = calc_for(p, state)
            source = "Booked from home" if p["source"] == "home" else "Walk-in"
            rows_html += f"""<div class='apptrow'>
            <div class='appttoken'><span>TOKEN</span><b>{p['token']}</b></div>
            <div class='apptinfo'><b>{html.escape(p['name'])}</b>
            <span class='statuspill {html.escape(p['status'])}'>{html.escape(p['status'])}</span>
            <div class='small'>🩺 {html.escape(doctor_label(d))}<br>
            🕘 Booked {_fmt_created(p.get('created'))} · Approx turn {fmt_time(c['turn'])} · {source}<br>
            📱 <a href='tel:{html.escape(p['phone'] or '')}'>{html.escape(p['phone'] or '-')}</a>
            {(' · ✉️ ' + html.escape(p['email'])) if p.get('email') else ''}</div></div></div>"""
    if not rows_html:
        rows_html = ("<p class='small'>No appointments today yet. When a patient "
                     "books a token, it will show here automatically.</p>")
    return banner + f"""<div class='card'><h3>🗓 Appointments</h3>{demo_note}
    <p class='small'>Booked appointments today · {shown} shown · Waiting {len(all_state['waiting'])}
    · Today total {all_state['today_total']}. This list is separate from Reception queue.</p>
    {chips}{rows_html}</div>"""


def history_body(conn, mode, hospital=None, context_hospital=None, date_value="today"):
    """Hospital History tab: Yesterday / Today / custom date.

    Shows total appointments that day, done/waiting/serving/cancelled/absent
    counts, and lists all appointments (doctor, patient, token, status).
    Own hospital only (demo = demo sample hospital), separate from Reception.
    """
    context = context_hospital or hospital
    hid = context["id"] if context else None
    if hid is not None:
        ensure_doctors(conn, mode, hid)
    today = now().date(); yesterday = today - timedelta(days=1)
    raw = (date_value or "today").strip().lower(); note = ""
    if raw in ("", "today"):
        day, label = today, "Today"
    elif raw == "yesterday":
        day, label = yesterday, "Yesterday"
    else:
        try:
            day = datetime.strptime(raw, "%Y-%m-%d").date()
            label = ("Today" if day == today else
                     "Yesterday" if day == yesterday else "Custom date")
        except ValueError:
            day, label = today, "Today"
            note = "That date was not correct, so today is shown."
    day_str = day.isoformat(); nice = day.strftime("%d %b %Y")
    rows = [dict(r) for r in conn.execute(
        "SELECT p.*, d.name AS doctor_name, d.specialty AS doctor_specialty "
        "FROM patients p LEFT JOIN doctors d ON d.id=p.doctor_id "
        "WHERE p.mode=? AND p.day=? AND p.hospital_id=? "
        "ORDER BY d.name, p.token, p.id", (mode, day_str, hid)).fetchall()] if hid else []
    counts = {k: sum(1 for r in rows if r["status"] == k)
              for k in ("done", "waiting", "serving", "cancelled", "absent")}
    banner = account_banner(mode, hospital["hospital_name"]) if hospital else ""
    demo_note = ("<p class='small'><b>DEMO sample history</b> · City Care Clinic "
                 "sample patients only.</p>" if mode == "demo" else "")
    count_cards = "".join(
        f"<div class='hc'><b>{n}</b><span>{t}</span></div>" for t, n in [
            ("Total appointments", len(rows)), ("Done", counts["done"]),
            ("Waiting", counts["waiting"]), ("Serving", counts["serving"]),
            ("Cancelled", counts["cancelled"]), ("Absent", counts["absent"])])
    rows_html = ""
    for r in rows:
        doctor_label = html.escape(r.get("doctor_name") or "Doctor")
        if r.get("doctor_specialty"):
            doctor_label += " - " + html.escape(r["doctor_specialty"])
        source = "Booked from home" if r.get("source") == "home" else "Walk-in"
        rows_html += f"""<div class='apptrow'>
        <div class='appttoken'><span>TOKEN</span><b>{r['token']}</b></div>
        <div class='apptinfo'><b>{html.escape(r['name'])}</b>
        <span class='statuspill {html.escape(r['status'])}'>{html.escape(r['status'])}</span>
        <div class='small'>🩺 {doctor_label}<br>
        🕘 Booked {_fmt_created(r.get('created'))} · {source}<br>
        📱 <a href='tel:{html.escape(r['phone'] or '')}'>{html.escape(r['phone'] or '-')}</a></div></div></div>"""
    if not rows_html:
        rows_html = f"<p class='small'>No appointments on {nice}.</p>"
    return banner + f"""<div class='card'><h3>📅 History — {label}</h3>{demo_note}
    <p class='small'>{nice} · all appointments that day. Separate from Reception queue.</p>
    {("<p class='small'><b>" + html.escape(note) + "</b></p>") if note else ""}
    <div class='chips'><a class='btn{" btn2" if day != yesterday else ""}'
    href='/history?mode={mode}&date=yesterday'>Yesterday</a>
    <a class='btn{" btn2" if day != today else ""}'
    href='/history?mode={mode}&date=today'>Today</a></div>
    <form method='get' action='/history'><input type='hidden' name='mode' value='{mode}'>
    <label>Custom date</label><input type='date' name='date' value='{day_str}' required>
    <button style='width:100%'>Show this date</button></form>
    <div class='histcounts'>{count_cards}</div>{rows_html}</div>"""

def reception_body(conn, mode, msg="", doctor_id=None, hospital=None, base="", reports_msg=""):
    """Grouped by doctor; doctor_id filters to one doctor. Hospital-scoped."""
    hid = hospital["id"] if hospital else None
    if hid is not None:
        ensure_doctors(conn, mode, hid)
    all_state = queue_state(conn, mode, hospital_id=hid)
    docs = all_state["doctors"]
    shown = [d for d in docs if doctor_id in (None, "", "all") or str(d["id"]) == str(doctor_id)]
    sel = shown[0]["id"] if len(shown) == 1 else None
    body = account_banner(mode, hospital["hospital_name"]) if hospital else ""
    body += hospital_profile_card(mode, hospital)
    body += hospital_link_card(hospital, base, mode)
    body += hospital_reports_card(mode, hospital, reports_msg)
    body += (f"<div class='card'><b>Reception</b><div class='small'>Waiting {len(all_state['waiting'])} · "
            f"Today {all_state['today_total']} · Fees pending {all_state['fees_pending']}</div>"
            f"{doctor_chips(mode, docs, sel, '/reception')}"
            f"<div class='chips'><a class='btn{' btn2' if sel else ''}' href='/reception?mode={mode}&doctor_id=all'>All doctors</a></div>"
            f"{('<p class=ok>'+html.escape(msg)+'</p>') if msg else ''}</div>")
    opts = doctor_options(docs, sel, disable_leave=True)
    body += f"""<div class='card'><h3>Add walk-in</h3><form method="post" action="/walkin"><input type="hidden" name="mode" value="{mode}">
    <label>Select doctor</label><select name="doctor_id">{opts}</select>
    <div class="grid"><input name="name" required placeholder="Name"><input name="phone" required placeholder="Mobile"></div>
    <input name="email" type="email" placeholder="Email optional"><button>Add Patient</button></form></div>
    <div class='card'><h3>Add new doctor</h3><form method="post" action="/add_doctor"><input type="hidden" name="mode" value="{mode}">
    <div class="grid"><input name="doctor_name" required placeholder="Doctor name"><input name="specialty" required placeholder="Specialty"></div>
    <button class="btn2">Add Doctor</button></form></div>"""
    for d in shown:
        state = queue_state(conn, mode, doctor_id=d["id"], hospital_id=hid)
        _leave = doctor_on_leave(d)
        body += (f"<div class='card'><b>{html.escape(doctor_label(d))}</b> {doctor_status_pill(d)}"
                 f"<form class='availtoggle' method='post' action='/doctor_availability'>"
                 f"<input type='hidden' name='mode' value='{mode}'>"
                 f"<input type='hidden' name='doctor_id' value='{d['id']}'>"
                 f"<input type='hidden' name='status' value='{'available' if _leave else 'leave'}'>"
                 f"<button class='{'availbtn' if _leave else 'leavebtn'}'>"
                 f"{'🟢 Mark Available' if _leave else '🔴 Mark On Leave Today'}</button></form>"
                 f"<div class='small'>Now token {state['serving']['token'] if state['serving'] else '-'} · "
                 f"Waiting {len(state['waiting'])} · Today {state['today_total']} · Fees pending {state['fees_pending']}</div>"
                 f"<details><summary class='small'>Edit / remove doctor</summary>"
                 f"<form method='post' action='/edit_doctor'><input type='hidden' name='mode' value='{mode}'>"
                 f"<input type='hidden' name='doctor_id' value='{d['id']}'>"
                 f"<div class='grid'><input name='doctor_name' required value=\"{html.escape(d['name'], quote=True)}\">"
                 f"<input name='specialty' required value=\"{html.escape(d['specialty'], quote=True)}\"></div>"
                 f"<button class='btn2'>Save doctor</button></form>"
                 f"<form method='post' action='/delete_doctor' onsubmit=\"return confirm('Remove this doctor?')\">"
                 f"<input type='hidden' name='mode' value='{mode}'><input type='hidden' name='doctor_id' value='{d['id']}'>"
                 f"<button class='btn2'>Remove doctor</button></form></details>")
        if not state["rows"]:
            body += "<div class='small'>No patients today.</div>"
        for p in state["rows"]:
            c = calc_for(p, state)
            text = whatsapp_text(p, c, state)
            body += f"""<div class='row'><div><b>{p['token']}. {html.escape(p['name'])}</b><div class='small'>{p['status']} · {p['source']} · fee {p['fee']}{(' · '+html.escape(p['mail_status'])) if p['mail_status'] else ''}</div></div>
            <div>{'' if p['status']=='cancelled' else f"<a class='btn btn2' target='_blank' href=\"{wa_link(p, text)}\">WhatsApp</a>"}
            <form method="post" action="/action" style="display:inline"><input type="hidden" name="mode" value="{mode}"><input type="hidden" name="doctor_id" value="{d['id']}"><input type="hidden" name="token" value="{p['token']}"><input type="hidden" name="back" value="/reception">
            <button name="action" value="toggle_fee" class="btn2">Fee</button>
            <button name="action" value="{'recall' if p['status']=='absent' else 'absent'}" class="btn2">{'Recall' if p['status']=='absent' else 'Absent'}</button></form></div></div>
            {staff_history_details(conn, mode, hospital, p['phone'])}"""
        body += "</div>"
    demo = demo_hospital(conn)
    if mode == "demo" and (not hospital or (demo and hospital["id"] == demo["id"])):
        body += f"""<form method="post" action="/action"><input type="hidden" name="mode" value="demo"><input type="hidden" name="back" value="/reception"><button name="action" value="reset_demo" class="btn2">Reset demo</button></form>"""
    return body

def doctor_unlock_form(mode, locked_name=""):
    """Hospital-password unlock: only way to change doctor / return to admin."""
    who = f" {html.escape(locked_name)}" if locked_name else ""
    return f"""<details class='unlockbox'><summary>🔓 Change doctor / unlock{who}</summary>
    <p class='small'>Changing doctor needs hospital password. After unlock, select
    <b>I am Dr …</b> again, or use Reception as hospital admin for all doctors.</p>
    <form method="post" action="/doctor_unlock">
    <input type="hidden" name="mode" value="{mode}">
    <label>Hospital password</label>
    <input name="password" type="password" required autocomplete="current-password"
           placeholder="Hospital password">
    <button class="btn2" type="submit">Unlock with hospital password</button>
    </form></details>"""

def doctor_locked_notice_body(mode, hospital, lock, msg=""):
    """Locked to another mode/doctor: no queue, no select, unlock only."""
    banner = account_banner(mode, hospital["hospital_name"]) if hospital else ""
    err = f"<div class='card err'>{html.escape(msg)}</div>" if msg else ""
    locked = lock["doctor"] if lock else None
    locked_label = doctor_label(locked) if locked else "another doctor"
    locked_mode = "Demo" if lock and lock["mode"] == "demo" else "Live clinic"
    return banner + err + f"""<div class='card'><div class='lockbanner'>
    <b>🔒 Locked to {html.escape(locked_label)}</b>
    <div class='small'>{locked_mode} doctor lock is on for this screen. Other doctor
    queue is not shown and Next cannot be pressed for another doctor.</div></div>
    {doctor_unlock_form(mode, locked["name"] if locked else "")}</div>"""

def doctor_body(conn, mode, doctor_id=None, hospital=None, msg="",
                locked_doctor=None, lock=None, context_hospital=None):
    """Doctor page with lock.

    No lock yet: first select 'I am Dr X' (no queue, no Next).
    Locked: only that doctor's queue/patients/history, no other doctor chips.
    doctor_id in the URL never selects/switches a doctor by itself.
    """
    context = context_hospital or hospital
    hid = context["id"] if context else None
    if hid is not None:
        ensure_doctors(conn, mode, hid)
    banner = account_banner(mode, hospital["hospital_name"]) if hospital else ""
    err = f"<div class='card err'>{html.escape(msg)}</div>" if msg else ""
    demo_note = ("<p class='small'><b>DEMO sample queue</b> · City Care Clinic. "
                 "Select I am Dr … to test the doctor lock. Unlock uses your "
                 "hospital password.</p>" if mode == "demo" else "")
    if lock and not locked_doctor:
        return doctor_locked_notice_body(mode, hospital, lock, msg)
    if not locked_doctor:
        docs = ensure_doctors(conn, mode, hid) if hid is not None else list_doctors(conn, mode)
        cards = ""
        for d in docs:
            cards += f"""<form method="post" action="/doctor_lock">
            <input type="hidden" name="mode" value="{mode}">
            <input type="hidden" name="doctor_id" value="{d['id']}">
            <button class="iamdoctor" type="submit">{doctor_avatar_svg(d['name'])}
            <span class="iam">I am</span><b>{html.escape(d['name'])}</b>
            <span>{html.escape(d.get('specialty') or '')}</span>
            <span>{'🔴 On Leave Today' if doctor_on_leave(d) else '🟢 Available'}</span>
            </button></form>"""
        return banner + err + f"""<div class='card'><h3>🩺 Who are you?</h3>
        {demo_note}
        <p class='small'>First select <b>I am Dr …</b>. This screen will lock to
        only your queue. You cannot press Next for another doctor. Changing
        doctor needs hospital password.</p>
        <div class='doctorlockgrid'>{cards}</div></div>"""
    doctor = locked_doctor
    # Locked doctor must belong to this mode + context hospital.
    doctor = get_doctor(conn, mode, doctor["id"], hid)
    state = queue_state(conn, mode, doctor_id=doctor["id"], hospital_id=hid)
    serving = state["serving"]
    nxt = ", ".join(str(r["token"]) for r in state["waiting"][:5]) or "None"
    patients_html = ""
    if state["rows"]:
        patients_html = "<div class='card'><h3>Patients</h3>"
        for p in state["rows"]:
            patients_html += (f"<div class='row'><div><b>{p['token']}. {html.escape(p['name'])}</b>"
                              f"<div class='small'>{p['status']} · {html.escape(p['phone'] or '')}</div></div></div>"
                              + staff_history_details(conn, mode, context, p["phone"],
                                                      doctor_id=doctor["id"]))
        patients_html += "</div>"
    return banner + err + f"""<div class='card'>
    <div class='lockbanner'><b>🔒 I am {html.escape(doctor['name'])}</b>
    <div class='small'>Locked to only your queue. Other doctors are not shown here.
    {'DEMO sample queue. ' if mode == 'demo' else ''}Changing doctor needs hospital password.</div></div>
    <div class='small'>{html.escape(doctor_label(doctor))} · Now serving</div>{doctor_status_pill(doctor)}
    <div class='big'>{'Token '+str(serving['token'])+' · '+html.escape(serving['name']) if serving else 'No patient in room'}</div>
    <p>Next tokens: {nxt}<br>Waiting: {len(state['waiting'])} · Average consultation: {state['avg']} mins</p>
    <form method="post" action="/action"><input type="hidden" name="mode" value="{mode}"><input type="hidden" name="doctor_id" value="{doctor['id']}"><input type="hidden" name="back" value="/doctor">
    <button name="action" value="next" style="width:100%;font-size:17px;padding:12px">Next</button><br><br>
    <button name="action" value="complete_next" class="btn2">Complete only</button>
    <button name="action" value="absent_next" class="btn2">Absent / Skip</button></form>
    {doctor_unlock_form(mode, doctor['name'])}</div>{patients_html}"""

if __name__ == "__main__":
    port = int(os.environ.get("PORT", "5000"))
    print(f"Clinic Token Queue on http://127.0.0.1:{port}")
    make_server("0.0.0.0", port, application).serve_forever()
