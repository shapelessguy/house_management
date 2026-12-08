"""ChatMock behind CyanHouse's own tokens: `chatmock serve` itself accepts
any Authorization header, so every request here must carry the token that
users.json (mounted at /users.json) gives one of the users in
CHATMOCK_USERS (comma-separated). The file is read on each request, so a
token changed there applies at once.

CHATMOCK_WEB_SEARCH=1 gives every request OpenAI's own web search (run on
OpenAI's side, as in the ChatGPT app) beside its own tools; a request can
leave it out with "responses_tool_choice": "none"."""
import hmac
import json
import os
import sys

from flask import jsonify, request

from chatmock.app import create_app

USERS_FILE = "/users.json"
USERS = [u.strip() for u in os.environ.get("CHATMOCK_USERS", "").split(",") if u.strip()]
if not USERS:
    sys.exit("CHATMOCK_USERS is empty: refusing to serve without a token")


def allowed_tokens():
    try:
        with open(USERS_FILE) as f:
            users = json.load(f)
    except (OSError, ValueError):
        return []
    return [t for t in (users.get(u, {}).get("token") for u in USERS) if isinstance(t, str) and t]


app = create_app(
    default_web_search=os.environ.get("CHATMOCK_WEB_SEARCH", "").strip().lower() in ("1", "true", "yes", "on"))


@app.before_request
def require_token():
    if request.method == "OPTIONS":  # CORS preflight carries no credentials
        return None
    header = request.headers.get("Authorization", "")
    given = header[7:].strip() if header[:7].lower() == "bearer " else ""
    if not given or not any(hmac.compare_digest(given, t) for t in allowed_tokens()):
        return jsonify({"error": {"message": "Invalid or missing bearer token", "type": "invalid_request_error"}}), 401
    return None


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=8000, use_reloader=False, threaded=True)
