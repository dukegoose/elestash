import os
import secrets
from pathlib import Path

from pydantic_settings import BaseSettings, DotEnvSettingsSource, EnvSettingsSource, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="ELESTASH_", env_file=".env", extra="ignore")

    @classmethod
    def settings_customise_sources(cls, settings_cls, init_settings, env_settings, dotenv_settings, file_secret_settings):
        # ELESTASH_* is canonical; legacy CAPTURE_* still works at lower priority.
        legacy_env = EnvSettingsSource(settings_cls, env_prefix="CAPTURE_")
        legacy_dot = DotEnvSettingsSource(settings_cls, env_file=dotenv_settings.env_file, env_prefix="CAPTURE_")
        return init_settings, env_settings, dotenv_settings, legacy_env, legacy_dot, file_secret_settings

    data_dir: Path = Path("./data")
    secret_key: str = ""
    port: int = 27246
    host: str = "0.0.0.0"
    max_upload_mb: int = 100
    whisper_model: str = "base"
    embed_model: str = "BAAI/bge-small-en-v1.5"
    disable_link_previews: bool = False
    cookie_secure: bool = False
    # Not part of the documented env surface; lets tests/ops turn off background loops.
    disable_background: bool = False

    @property
    def db_path(self) -> Path:
        new, old = self.data_dir / "elestash.db", self.data_dir / "capture.db"
        return old if not new.exists() and old.exists() else new  # existing installs keep their file

    @property
    def upload_dir(self) -> Path:
        return self.data_dir / "uploads"

    @property
    def model_dir(self) -> Path:
        return self.data_dir / "models"

    def prepare(self) -> "Settings":
        """Create dirs and resolve (or generate + persist) the secret key."""
        for d in (self.data_dir, self.upload_dir, self.model_dir):
            d.mkdir(parents=True, exist_ok=True)
        if not self.secret_key:
            f = self.data_dir / ".secret_key"
            if f.exists():
                self.secret_key = f.read_text().strip()
            if not self.secret_key:
                self.secret_key = secrets.token_urlsafe(48)
                fd = os.open(f, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
                with os.fdopen(fd, "w") as fh:
                    fh.write(self.secret_key)
            os.chmod(f, 0o600)
        return self
