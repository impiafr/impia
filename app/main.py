"""What Vercel loads: its FastAPI preset looks for `app` in app/main.py, never under app/api/."""
from app.api.index import app  # noqa: F401
