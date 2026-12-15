
import os

import africastalking
from dotenv import load_dotenv

from pathlib import Path


BASE_DIR = Path(__file__).resolve().parents[2]

load_dotenv(BASE_DIR / ".env")

username = os.getenv("AT_USERNAME")
api_key = os.getenv("AT_API_KEY")

if not username or not api_key:
    raise RuntimeError(
        "Africa's Talking credentials are not configured."
    )

africastalking.initialize(username, api_key)

sms = africastalking.SMS

try:
    response = sms.send(
        "Nexavo SMS test successful.",
        ["+254791018986"],
    )

    print("SMS test request completed successfully.")

except Exception:
    print("SMS test request failed. Check the application configuration.")
