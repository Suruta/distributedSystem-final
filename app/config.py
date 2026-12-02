import socket
from functools import lru_cache

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    # Infrastructure
    database_url: str = "postgresql+psycopg://bookings:bookings@localhost:5432/bookings"
    redis_url: str | None = "redis://localhost:6379/0"
    instance_id: str = Field(default_factory=socket.gethostname)  # container id when in Docker

    # Object storage (S3-compatible, MinIO AIStor)
    s3_endpoint: str = "http://localhost:9000"
    s3_public_endpoint: str = "http://localhost:9000"  # host used in presigned URLs
    s3_access_key: str = "minioadmin"
    s3_secret_key: str = "minioadminpassword"
    s3_bucket: str = "campus-booking"
    s3_region: str = "us-east-1"
    max_upload_bytes: int = 5 * 1024 * 1024
    presign_ttl_seconds: int = 300

    # Security
    jwt_secret: str = "change-me-in-production-please-use-32+chars"
    jwt_algorithm: str = "HS256"
    access_token_minutes: int = 60
    bcrypt_rounds: int = 12

    # Seed data
    admin_email: str = "admin@campus.kz"
    admin_password: str = "Admin12345"

    # Business rules
    min_booking_minutes: int = 15
    max_booking_minutes: int = 240
    max_active_bookings_per_user: int = 3
    cancel_min_notice_minutes: int = 60

    # Cache
    cache_ttl_seconds: int = 30


@lru_cache
def get_settings() -> Settings:
    return Settings()
