import os
from pathlib import Path

PROJECT_ENV = Path(__file__).resolve().parents[2] / ".env"


def local_secret(name: str, project_env: Path | None = None) -> str | None:
    if value := os.environ.get(name, "").strip():
        return value
    for dotenv in (project_env or PROJECT_ENV, Path.cwd() / ".env"):
        if dotenv.is_file():
            for line in dotenv.read_text(encoding="utf-8").splitlines():
                key, _, value = line.partition("=")
                if key.strip() == name:
                    return value.strip().strip('"\'') or None
    return None
