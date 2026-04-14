from pathlib import Path

# Resolve project root: src/g_api_mcp/config.py -> src/g_api_mcp -> src -> project root
PROJECT_ROOT = Path(__file__).parent.parent.parent

CREDENTIALS_DIR = PROJECT_ROOT / "credentials"
CLIENT_SECRET_FILE = CREDENTIALS_DIR / "oauth_client_secret.json"
TOKEN_FILE = CREDENTIALS_DIR / "token.json"

DATA_DIR = PROJECT_ROOT / "data"
DB_PATH = DATA_DIR / "state.db"

SCOPES = [
    "https://www.googleapis.com/auth/gmail.modify",
    "https://www.googleapis.com/auth/gmail.settings.basic",
    "https://www.googleapis.com/auth/calendar",
]

# Gmail API limits
GMAIL_MAX_BATCH = 100          # max message IDs per batch modify
GMAIL_MAX_RESULTS = 100        # max results per list call
GMAIL_QUOTA_UNITS_PER_SEC = 250

# Calendar
CALENDAR_DEFAULT_ID = "primary"
CALENDAR_MAX_RESULTS = 250

# Importance scoring weights (must sum to 1.0)
IMPORTANCE_WEIGHTS = {
    "vip":        0.35,
    "thread":     0.20,
    "urgency":    0.20,
    "deadline":   0.10,
    "engagement": 0.10,
    "recency":    0.05,
}

# Engagement EMA
ENGAGEMENT_ALPHA = 0.3
ENGAGEMENT_DECAY_PER_DAY = 0.05   # score drifts 5% toward 0.5 per idle day

# Score cache TTL in seconds (4 hours)
SCORE_CACHE_TTL = 4 * 3600

# Auto-unsubscribe thresholds
UNSUBSCRIBE_MIN_EMAILS = 5
UNSUBSCRIBE_MAX_ENGAGEMENT = 0.2
UNSUBSCRIBE_LOOKBACK_DAYS = 90

# Write-guard: max body length for send_acknowledgment
ACK_MAX_CHARS = 500
