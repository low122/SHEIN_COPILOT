from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

ROOT = Path(__file__).resolve().parent.parent

DATA_DIR = ROOT / "data"

DB_URL = f"sqlite:///{ROOT / 'copilot.db'}"


class Settings(BaseSettings):
    """从 .env 或环境变量读取；密钥永远不写进代码。"""

    model_config = SettingsConfigDict(env_file=ROOT / ".env", extra="ignore")

    google_api_key: str = ""
    gemini_model: str = "gemini-3.5-flash"
    deepseek_api_key: str = ""
    deepseek_model: str = "deepseek-flash"


settings = Settings()
