"""
Configuration loaded from environment variables.
NEVER hardcode credentials directly in this file — use a .env file
(gitignored) or your hosting provider's secrets manager.
"""

import os
from dotenv import load_dotenv

load_dotenv()

# --- Tradovate Demo Credentials ---
TRADOVATE_USERNAME = os.getenv("TRADOVATE_USERNAME", "")
TRADOVATE_PASSWORD = os.getenv("TRADOVATE_PASSWORD", "")
TRADOVATE_APP_ID = os.getenv("TRADOVATE_APP_ID", "")          # Your registered app name
TRADOVATE_APP_VERSION = os.getenv("TRADOVATE_APP_VERSION", "1.0")
TRADOVATE_CID = os.getenv("TRADOVATE_CID", "")                 # API Key Client ID
TRADOVATE_SEC = os.getenv("TRADOVATE_SEC", "")                 # API Key Secret
TRADOVATE_DEVICE_ID = os.getenv("TRADOVATE_DEVICE_ID", "orb-bot-device-001")

# --- Tradovate API base URLs ---
# Demo first. Swap to live.tradovateapi.com only when you're ready to go live.
TRADOVATE_BASE_URL = os.getenv("TRADOVATE_BASE_URL", "https://demo.tradovateapi.com/v1")

# --- Account ---
TRADOVATE_ACCOUNT_ID = os.getenv("TRADOVATE_ACCOUNT_ID", "")   # Numeric account ID, fetched after login if blank
TRADOVATE_ACCOUNT_SPEC = os.getenv("TRADOVATE_ACCOUNT_SPEC", "")  # Your account name, e.g. "DEMO12345"

# --- Risk Management ---
DEFAULT_QTY = int(os.getenv("DEFAULT_QTY", "1"))               # Contracts per trade
MAX_DAILY_LOSS = float(os.getenv("MAX_DAILY_LOSS", "500"))     # USD, safety circuit breaker

# --- Webhook security ---
# Simple shared-secret check so random internet traffic can't trigger trades.
WEBHOOK_SECRET = os.getenv("WEBHOOK_SECRET", "")

# --- Logging ---
LOG_FILE = os.getenv("LOG_FILE", "trades.log")
