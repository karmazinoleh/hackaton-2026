"""Конфігурація бекенду. Читає backend/.env (без pydantic-settings, мінімум залежностей)."""
import os
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parent.parent


def _load_dotenv() -> None:
    p = BACKEND_DIR / ".env"
    if not p.exists():
        return
    for line in p.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        os.environ.setdefault(k.strip(), v.strip())  # реальний env має пріоритет


_load_dotenv()


class Settings:
    db_path: str = os.getenv("SMARTHOME_DB", "smarthome.db")
    # E3: логін демо-оператора (без реєстрації; перевизначається у .env)
    admin_username: str = os.getenv("ADMIN_USERNAME", "admin")
    admin_password: str = os.getenv("ADMIN_PASSWORD", "nimda")
    opencode_base_url: str = os.getenv("OPENCODE_BASE_URL", "")
    opencode_api_token: str = os.getenv("OPENCODE_API_TOKEN", "")
    llm_model_id: str = os.getenv("OPENCODE_LLM_MODEL_ID", "glm-5.3-flash")
    llm_provider_id: str = os.getenv("OPENCODE_LLM_PROVIDER_ID", "opencode-go")
    sim_default_speed: float = float(os.getenv("SIM_DEFAULT_SPEED", "60"))
    port: int = int(os.getenv("PORT", "8000"))

    @property
    def db_url(self) -> str:
        p = Path(self.db_path)
        if not p.is_absolute():
            p = BACKEND_DIR / p
        return f"sqlite:///{p}"


settings = Settings()
