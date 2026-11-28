"""Test setup: fake env vars so the app imports without a real DB or API keys.
No test here touches the network, Supabase or Groq."""
import os

os.environ.setdefault("DATABASE_URL", "postgresql+asyncpg://u:p@localhost:5432/test")
os.environ.setdefault("SUPABASE_URL", "http://localhost")
os.environ.setdefault("SUPABASE_SERVICE_KEY", "test")
os.environ.setdefault("GROQ_API_KEY", "test")
