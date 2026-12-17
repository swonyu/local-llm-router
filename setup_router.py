#!/usr/bin/env python3
"""Create private configuration files without probing endpoints or changing existing settings."""

import argparse
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent
CONFIG_DIR = ROOT / "config"
CONFIG_PATH = CONFIG_DIR / "router_config.json"
ENV_PATH = CONFIG_DIR / ".env"


def create_file(path: Path, contents: str) -> bool:
    """Use exclusive creation and a private mode, including on the first write."""
    if CONFIG_DIR.is_symlink():
        raise OSError("Expected a regular config directory.")
    try:
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        if path.is_symlink() or not path.is_file():
            raise OSError("Expected a regular configuration file.") from None
        return False
    with os.fdopen(fd, "w", encoding="utf-8") as output:
        output.write(contents)
    return True


def write_env() -> bool:
    lines = ["# Optional local overrides. Uncomment only the settings you use."]
    for role in ("CODING", "RESEARCH", "LONG_CONTEXT"):
        for field in ("ENDPOINT", "MODEL", "API_KEY", "TIMEOUT", "TEMP"):
            lines.append(f"# ROUTER_{field}_{role}=")
    return create_file(ENV_PATH, "\n".join(lines) + "\n")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--write-env", action="store_true", help="Create an empty override template"
    )
    args = parser.parse_args()
    try:
        if args.write_env:
            created = write_env()
            name = "config/.env"
        else:
            template = CONFIG_DIR / "router_config.example.json"
            created = create_file(CONFIG_PATH, template.read_text(encoding="utf-8"))
            name = "config/router_config.json"
    except OSError:
        print(
            "Could not create the local file. Check the config directory and permissions."
        )
        return 2
    print(f"Created {name}." if created else f"Kept existing {name} unchanged.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
