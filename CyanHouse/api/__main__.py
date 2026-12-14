"""Run the API on the port from config.json:  python -m api   (from the project root)"""
import uvicorn

from api.config import API_PORT, HOST

if __name__ == "__main__":
    uvicorn.run(
        "api.main:app",
        host=HOST,
        port=API_PORT,
        reload=True,
        # Only the project is watched. The users are in users.db, which
        # api/auth.py reads again by itself when it changes.
        reload_includes=["*.py", "config.json", "secrets.json"],
        # A restart (a reload, above) waits for the requests still open to
        # finish — and every open page keeps one open for up to 25 s on
        # purpose (api/longpoll.py). Cut them after 2 s instead: the pages
        # simply ask again.
        timeout_graceful_shutdown=2,
    )
