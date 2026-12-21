import os
from functools import lru_cache
from pathlib import Path
from dotenv import load_dotenv

BACKEND_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BACKEND_DIR / ".env")


class Settings:
    """Application settings loaded from environment variables."""

    def __init__(self) -> None:
        self.supabase_url: str = os.getenv("SUPABASE_URL", "").strip()
        self.supabase_anon_key: str = os.getenv("SUPABASE_ANON_KEY", "").strip()
        self.supabase_service_role_key: str = os.getenv("SUPABASE_SERVICE_ROLE_KEY", "").strip()
        self.gemini_api_key: str = os.getenv("GEMINI_API_KEY", "").strip()
        self.gemini_chat_model: str = os.getenv("GEMINI_CHAT_MODEL", "gemini-3.5-flash-lite").strip()
        self.gemini_embedding_model: str = os.getenv("GEMINI_EMBEDDING_MODEL", "gemini-embedding-001").strip()
        self.frontend_origin: str = os.getenv("FRONTEND_ORIGIN", "http://localhost:5173").strip()

    @property
    def supabase_key(self) -> str:
        """Prefer anon key for user-JWT RLS; fall back to service role key if provided."""
        return self.supabase_anon_key or self.supabase_service_role_key

    @property
    def supabase_configured(self) -> bool:
        return bool(
            self.supabase_url
            and self.supabase_key
            and "your-project-ref" not in self.supabase_url
            and "your-supabase" not in self.supabase_key
        )

    @property
    def gemini_configured(self) -> bool:
        return bool(self.gemini_api_key and "your-gemini" not in self.gemini_api_key)

    @property
    def is_ready(self) -> bool:
        return self.supabase_configured and self.gemini_configured


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
