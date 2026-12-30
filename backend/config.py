import ipaddress
import os
import secrets
from pathlib import Path

from pydantic import field_validator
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
    update_check: bool = True  # daily GET of the latest version number from GitHub; false = no requests
    setup_code: str = ""  # optional first-run setup code for automated installs; empty = generate one and print it at startup
    ocr: bool = True  # recognize text in uploaded images (local Tesseract)
    pdf_previews: bool = True  # render a first-page JPEG for uploaded PDFs
    ocr_langs: str = "eng"  # Tesseract language codes separated by + or ,
    ocr_backfill: bool = True  # after startup, process existing images/PDFs in the background
    enable_api_docs: bool = False
    trusted_proxies: str = ""  # comma-separated CIDRs / single IPs; empty = ignore all forwarded headers
    client_ip_header: str = "x-forwarded-for"  # or "cf-connecting-ip"; only read when the peer is trusted
    # Not part of the documented env surface; lets tests/ops turn off background loops.
    disable_background: bool = False

    @field_validator("trusted_proxies")
    @classmethod
    def _check_proxies(cls, v: str) -> str:
        for part in v.split(","):
            if part.strip():
                ipaddress.ip_network(part.strip(), strict=False)  # ValueError -> startup failure
        return v

    @field_validator("client_ip_header")
    @classmethod
    def _check_header(cls, v: str) -> str:
        v = v.strip().lower()
        if v not in ("x-forwarded-for", "cf-connecting-ip"):
            raise ValueError("must be x-forwarded-for or cf-connecting-ip")
        return v

    @property
    def proxy_networks(self) -> list:
        return [ipaddress.ip_network(p.strip(), strict=False) for p in self.trusted_proxies.split(",") if p.strip()]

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

    @property
    def preview_dir(self) -> Path:
        return self.data_dir / "previews"

    def prepare(self) -> "Settings":
        """Create dirs and resolve (or generate + persist) the secret key."""
        for d in (self.data_dir, self.upload_dir, self.model_dir, self.preview_dir):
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
