"""Runtime settings, all from environment variables set by the Terraform module."""

import os
from dataclasses import dataclass
from functools import lru_cache


@dataclass(frozen=True)
class Settings:
    # "app" (the API, called by the web service), "worker", "ops", "agents" (the
    # public address other Claude clients connect to) or "links" (the public
    # redirect behind short links).
    role: str = "app"
    app_name: str = "aperture-social"
    public_url: str = "http://localhost:8080"
    # Where agents connect: the public agents service. Empty: not offered.
    agents_url: str = ""
    # The hostname short links live on, e.g. https://go.example.org. Empty: not offered.
    links_url: str = ""
    enabled_platforms: tuple[str, ...] = ()
    # What networks see when the app registers itself. Plain on purpose.
    platform_app_name: str = "Social Publisher"

    # IAP: audience of the signed header on every request. Empty only in local
    # development, where LOCAL_DEV_USER stands in for a signed-in person.
    iap_audience: str = ""
    local_dev_user: str = ""

    # Database. In the cloud: Cloud SQL through the Python Connector, IAM auth.
    # DATABASE_URL (tests and local development) takes precedence.
    database_url: str = ""
    instance_connection_name: str = ""
    instance_ip_type: str = "PRIVATE"
    db_name: str = "aperture_social"
    db_user: str = ""

    # Token encryption: a KMS key in the cloud, a local key for development.
    tokens_kms_key: str = ""
    local_tokens_key: str = ""

    # Publishing: Cloud Tasks deliver to the worker. Empty queue = publish inline.
    tasks_queue: str = ""
    tasks_invoker: str = ""
    worker_url: str = ""

    # Developer app credentials (Secret Manager, named <prefix>-<name>) and the
    # media bucket. Without a project, secrets come from environment variables
    # and media is held in memory: local development and tests only.
    gcp_project: str = ""
    secret_prefix: str = "aperture-social"
    media_bucket: str = ""

    # What the running image was built from (scripts/build-image.sh).
    build_commit: str = "unknown"
    build_time: str = "unknown"

    @property
    def runtime_role(self) -> str:
        """Postgres role holding data access; per database, since roles are instance-wide."""
        return f"{self.db_name}_runtime"


@lru_cache
def get_settings() -> Settings:
    env = os.environ
    platforms = tuple(p for p in env.get("ENABLED_PLATFORMS", "").split(",") if p)
    return Settings(
        role=env.get("ROLE", "app"),
        app_name=env.get("APP_NAME", "aperture-social"),
        public_url=env.get("PUBLIC_URL", "http://localhost:8080").rstrip("/"),
        agents_url=env.get("AGENTS_URL", "").rstrip("/"),
        links_url=env.get("LINKS_URL", "").rstrip("/"),
        enabled_platforms=platforms,
        platform_app_name=env.get("PLATFORM_APP_NAME", "Social Publisher"),
        iap_audience=env.get("IAP_AUDIENCE", ""),
        local_dev_user=env.get("LOCAL_DEV_USER", ""),
        database_url=env.get("DATABASE_URL", ""),
        instance_connection_name=env.get("INSTANCE_CONNECTION_NAME", ""),
        instance_ip_type=env.get("INSTANCE_IP_TYPE", "PRIVATE"),
        db_name=env.get("DB_NAME", "aperture_social"),
        db_user=env.get("DB_USER", ""),
        tokens_kms_key=env.get("TOKENS_KMS_KEY", ""),
        local_tokens_key=env.get("LOCAL_TOKENS_KEY", ""),
        tasks_queue=env.get("TASKS_QUEUE", ""),
        tasks_invoker=env.get("TASKS_INVOKER", ""),
        worker_url=env.get("WORKER_URL", "").rstrip("/"),
        gcp_project=env.get("GCP_PROJECT", ""),
        secret_prefix=env.get("SECRET_PREFIX", "aperture-social"),
        media_bucket=env.get("MEDIA_BUCKET", ""),
        build_commit=env.get("BUILD_COMMIT", "unknown"),
        build_time=env.get("BUILD_TIME", "unknown"),
    )
