from __future__ import annotations

import os
import secrets
from pathlib import Path

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


def _default_data_dir() -> Path:

    root = Path("/data")
    try:
        if root.is_dir() and os.access(root, os.W_OK):
            return root
    except OSError:
        pass
    return Path("./data")


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="BILIDOCK_", env_file=".env", extra="ignore")

    app_name: str = "BiliDock"
    version: str = "1.0.0"
    debug: bool = False
    log_level: str = "info"
    host: str = "0.0.0.0"
    port: int = 8080

    data_dir: Path = Field(default_factory=_default_data_dir)
    database_path: Path | None = None
    cache_dir: Path | None = None
    download_dir: Path | None = None
    subtitle_dir: Path | None = None
    model_dir: Path | None = None
    tmp_dir: Path | None = None
    secret_key: str = ""
    app_token: str = ""
    auth_disabled: bool = False
    auth_session_ttl: int = 86400
    auth_cookie_secure: bool = False

    sessdata: str = ""
    bili_jct: str = ""
    dede_user_id: str = ""
    user_agent: str = (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
    )
    request_timeout: float = 20.0
    outbound_proxy: str = ""
    default_quality: int = 120
    media_proxy_max_redirects: int = 3

    asr_provider: str = "xfyun"
    asr_model: str = "sensevoice"

    asr_credentials: dict[str, dict[str, str]] = {}
    asr_device: str = "auto"
    asr_compute_type: str = "auto"
    asr_language: str = "auto"
    asr_beam_size: int = 5
    asr_vad: bool = True
    asr_workers: int = 1
    asr_max_upload_mb: int = 512
    asr_keep_audio: bool = False
    hf_endpoint: str = ""
    hf_token: str = ""

    xfyun_app_id: str = "100IME"
    xfyun_api_key: str = "15461402826c8360ebcf1270cbba88e5"
    xfyun_api_secret: str = "sH8v2wSSxxHTy1UNfN6dFaSqVjlmR7BB"
    xfyun_host: str = "100ime-iat-api.xfyun.cn"
    xfyun_chunk_seconds: int = 55
    xfyun_push_delay: float = 0.0

    openai_base_url: str = "https://api.openai.com/v1"
    openai_api_key: str = ""
    openai_asr_model: str = "whisper-1"
    openai_chat_model: str = "gpt-4o-mini"
    openai_timeout: float = 300.0
    allow_private_ai_endpoints: bool = False

    translate_provider: str = "bilibili"
    translate_api_base: str = ""
    translate_api_key: str = ""
    translate_model: str = ""
    translate_timeout: float = 120.0

    ffmpeg_bin: str = "ffmpeg"
    ffprobe_bin: str = "ffprobe"

    cors_origins: str = ""
    trust_proxy_headers: bool = False

    @field_validator("data_dir", mode="before")
    @classmethod
    def _expand(cls, v: object) -> object:
        if isinstance(v, str):
            return Path(os.path.expanduser(v))
        return v

    def model_post_init(self, __context: object) -> None:
        base = self.data_dir
        self.database_path = self.database_path or base / "bilidock.db"
        self.cache_dir = self.cache_dir or base / "cache"
        self.download_dir = self.download_dir or base / "downloads"
        self.subtitle_dir = self.subtitle_dir or base / "subtitles"
        self.model_dir = self.model_dir or base / "models"
        self.tmp_dir = self.tmp_dir or base / "tmp"
        if not self.secret_key:
            key_file = base / "secret.key"
            try:
                key_file.parent.mkdir(parents=True, exist_ok=True)
                if key_file.exists():
                    self.secret_key = key_file.read_text(encoding="utf-8").strip()
                if not self.secret_key:
                    self.secret_key = secrets.token_urlsafe(48)
                    key_file.write_text(self.secret_key, encoding="utf-8")
                    try:
                        key_file.chmod(0o600)
                    except OSError:
                        pass
            except OSError:
                self.secret_key = secrets.token_urlsafe(48)
        if not self.app_token:
            token_file = base / "app.token"
            try:
                token_file.parent.mkdir(parents=True, exist_ok=True)
                if token_file.exists():
                    self.app_token = token_file.read_text(encoding="utf-8").strip()
                if not self.app_token:
                    self.app_token = secrets.token_urlsafe(48)
                    token_file.write_text(self.app_token, encoding="utf-8")
                    try:
                        token_file.chmod(0o600)
                    except OSError:
                        pass
            except OSError:
                self.app_token = secrets.token_urlsafe(48)

    def ensure_dirs(self) -> None:
        for path in (
            self.data_dir,
            self.cache_dir,
            self.download_dir,
            self.subtitle_dir,
            self.model_dir,
            self.tmp_dir,
        ):
            Path(path).mkdir(parents=True, exist_ok=True)
        try:
            Path(self.database_path).parent.mkdir(parents=True, exist_ok=True)
        except TypeError:
            pass

    @property
    def has_env_login(self) -> bool:
        return bool(self.sessdata.strip())


_settings: Settings | None = None


def get_settings() -> Settings:
    global _settings
    if _settings is None:
        _settings = Settings()
        _settings.ensure_dirs()
    return _settings
