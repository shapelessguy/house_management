"""ChatMock behind CyanHouse's own tokens: `chatmock serve` itself accepts
any Authorization header, so every request here must carry the token that
CyanHouse's users.db (mounted read-only at /users.db) gives one of the users
in CHATMOCK_USERS (comma-separated). It is read on each request, so a token
changed on the admin page applies at once.

CHATMOCK_WEB_SEARCH=1 gives every request OpenAI's own web search (run on
OpenAI's side, as in the ChatGPT app) beside its own tools; a request can
leave it out with "responses_tool_choice": "none"."""
import hmac
import os
import sqlite3
import sys

from flask import jsonify, request

from chatmock.app import create_app

USERS_DB = "/users.db"
USERS = [u.strip() for u in os.environ.get("CHATMOCK_USERS", "").split(",") if u.strip()]
if not USERS:
    sys.exit("CHATMOCK_USERS is empty: refusing to serve without a token")


def allowed_tokens():
    try:
        db = sqlite3.connect(f"file:{USERS_DB}?mode=ro", uri=True, timeout=5)
        try:
            rows = db.execute(f"SELECT token FROM users WHERE name IN ({','.join('?' * len(USERS))})", USERS).fetchall()
        finally:
            db.close()
    except sqlite3.Error:
        return []
    return [t for (t,) in rows if isinstance(t, str) and t]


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
