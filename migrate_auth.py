
import json
import keyring
from pathlib import Path

TOKEN_PATH = Path("credentials/token.json")
KEYRING_SERVICE = "g-api-mcp"
KEYRING_USERNAME = "oauth_token"

def migrate():
    if not TOKEN_PATH.exists():
        print("token.json not found, nothing to migrate.")
        return

    with TOKEN_PATH.open() as f:
        data = json.load(f)

    # Remote expected scopes include more APIs (Tasks, Contacts).
    # If the current token doesn't have them, the user might still need to re-auth.
    # But let's migrate what we have first.
    
    # Strip client identity as expected by auth.py
    data.pop("client_id", None)
    data.pop("client_secret", None)
    
    keyring.set_password(KEYRING_SERVICE, KEYRING_USERNAME, json.dumps(data))
    print("Migration successful! token.json moved to keyring.")

if __name__ == "__main__":
    migrate()
