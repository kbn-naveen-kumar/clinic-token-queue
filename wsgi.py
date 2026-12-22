import os, sys
# Adjust path if project folder is different on the host.
path = os.path.expanduser("~/clinic-token-queue-python")
if path not in sys.path:
    sys.path.insert(0, path)
# Set these in hosting env / here by Naveen himself. Never commit real keys.
# os.environ["RESEND_API_KEY"] = "..."
# os.environ["MAIL_FROM"] = "Clinic Token <onboarding@resend.dev>"
# os.environ["STAFF_PIN"] = "..."
from app import application
