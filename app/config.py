import os
from dataclasses import dataclass

from dotenv import load_dotenv

load_dotenv()


def get_env_str(name: str, default: str | None = None, required: bool = False) -> str:
    raw = os.getenv(name)
    if raw is None or raw.strip() == "":
        if required and default is None:
            raise ValueError(f"Missing required environment variable: {name}")
        if default is None:
            return ""
        return default
    return raw.strip()


def get_env_int(
    name: str,
    default: int | None = None,
    required: bool = False,
    min_value: int | None = None,
    max_value: int | None = None,
) -> int:
    raw = os.getenv(name)
    if raw is None or raw.strip() == "":
        if required and default is None:
            raise ValueError(f"Missing required environment variable: {name}")
        if default is None:
            raise ValueError(f"Missing integer value for environment variable: {name}")
        value = default
    else:
        try:
            value = int(raw.strip())
        except ValueError as ex:
            raise ValueError(f"Invalid integer for {name}: {raw}") from ex

    if min_value is not None and value < min_value:
        raise ValueError(f"{name} must be >= {min_value}, got {value}")
    if max_value is not None and value > max_value:
        raise ValueError(f"{name} must be <= {max_value}, got {value}")
    return value


def get_env_bool(name: str, default: bool = False) -> bool:
    raw = os.getenv(name)
    if raw is None or raw.strip() == "":
        return default

    val = raw.strip().lower()
    if val in {"1", "true", "yes", "y", "on"}:
        return True
    if val in {"0", "false", "no", "n", "off"}:
        return False

    raise ValueError(f"Invalid boolean for {name}: {raw}")


@dataclass(frozen=True)
class PostgresConfig:
    host: str
    port: int
    db: str
    user: str
    password: str
    pool_min: int = 1
    pool_max: int = 8


@dataclass(frozen=True)
class FlaskConfig:
    host: str
    port: int
    debug: bool


@dataclass(frozen=True)
class DeviceConfig:
    name: str
    type: str
    host: str
    port: int
    enabled: bool = True


@dataclass(frozen=True)
class Settings:
    postgres: PostgresConfig
    flask: FlaskConfig
    collect_interval_minutes: int
    mikrotik_username: str
    mikrotik_password: str
    linux_ssh_username: str
    linux_ssh_password: str
    linux_ssh_strict_host_key: bool
    linux_ssh_known_hosts: str
    devices: list[DeviceConfig]


postgres_cfg = PostgresConfig(
    host=get_env_str("POSTGRES_HOST", "postgres"),
    port=get_env_int("POSTGRES_PORT", 5432, min_value=1, max_value=65535),
    db=get_env_str("POSTGRES_DB", "monitor"),
    user=get_env_str("POSTGRES_USER", "monitor"),
    password=get_env_str("POSTGRES_PASSWORD", required=True),  # required secret
    pool_min=get_env_int("POSTGRES_POOL_MIN", 1, min_value=1, max_value=64),
    pool_max=get_env_int("POSTGRES_POOL_MAX", 8, min_value=1, max_value=64),
)

if postgres_cfg.pool_max < postgres_cfg.pool_min:
    raise ValueError(
        f"POSTGRES_POOL_MAX ({postgres_cfg.pool_max}) must be >= POSTGRES_POOL_MIN ({postgres_cfg.pool_min})"
    )

flask_cfg = FlaskConfig(
    # S104: 0.0.0.0 binds inside the container only. Docker publishes it to
    # 127.0.0.1 on the host, and Nginx is what faces the network.
    host=get_env_str("FLASK_HOST", "0.0.0.0"),  # noqa: S104
    port=get_env_int("FLASK_PORT", 8000, min_value=1, max_value=65535),
    debug=get_env_bool("FLASK_DEBUG", False),
)

devices_cfg = [
    DeviceConfig(
        "CHR-1",
        "mikrotik",
        get_env_str("CHR1_HOST", "10.0.3.1"),
        get_env_int("CHR1_PORT", 8728, min_value=1, max_value=65535),
        get_env_bool("CHR1_ENABLED", True),
    ),
    DeviceConfig(
        "CHR-2",
        "mikrotik",
        get_env_str("CHR2_HOST", "10.0.2.2"),
        get_env_int("CHR2_PORT", 8728, min_value=1, max_value=65535),
        get_env_bool("CHR2_ENABLED", True),
    ),
    DeviceConfig(
        "CHR-3",
        "mikrotik",
        get_env_str("CHR3_HOST", "10.0.3.2"),
        get_env_int("CHR3_PORT", 8728, min_value=1, max_value=65535),
        get_env_bool("CHR3_ENABLED", True),
    ),
    DeviceConfig(
        "linux-vm",
        "linux",
        get_env_str("LINUX_VM_HOST", "192.168.10.10"),
        get_env_int("LINUX_VM_PORT", 22, min_value=1, max_value=65535),
        get_env_bool("LINUX_VM_ENABLED", True),
    ),
]

settings = Settings(
    postgres=postgres_cfg,
    flask=flask_cfg,
    collect_interval_minutes=get_env_int("COLLECT_INTERVAL_MINUTES", 5, min_value=1, max_value=1440),
    mikrotik_username=get_env_str("MIKROTIK_USERNAME", required=True),
    mikrotik_password=get_env_str("MIKROTIK_PASSWORD", required=True),  # required secret
    linux_ssh_username=get_env_str("LINUX_SSH_USERNAME", required=True),
    linux_ssh_password=get_env_str("LINUX_SSH_PASSWORD", required=True),  # required secret
    linux_ssh_strict_host_key=get_env_bool("LINUX_SSH_STRICT_HOST_KEY", True),
    linux_ssh_known_hosts=get_env_str("LINUX_SSH_KNOWN_HOSTS", "/app/known_hosts"),
    devices=devices_cfg,
)
