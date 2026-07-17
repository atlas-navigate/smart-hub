#!/usr/bin/env python3
"""Create the appliance-owned Home Assistant configuration without replacing user data."""

from __future__ import annotations

import argparse
import os
import re
import shutil
import tempfile
from pathlib import Path

SOURCE_DIR = Path(__file__).resolve().parent
DEFAULT_CONFIGURATION = """\
# Initial Home Assistant configuration for the Smart Hub appliance.
# User changes are preserved by future Smart Hub installs.
default_config:

homeassistant:
  packages: !include_dir_named packages

lovelace:
  mode: storage
  dashboards:
    smart-hub:
      mode: yaml
      filename: dashboards/smart_hub.yaml
      title: Smart Hub
      icon: mdi:view-dashboard
      show_in_sidebar: true
"""
PACKAGE_INCLUDE = "packages: !include_dir_named packages"
DASHBOARD_FILENAME = "filename: dashboards/smart_hub.yaml"


def atomic_write(path: Path, content: str, mode: int = 0o640) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temp_name = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    temp_path = Path(temp_name)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            handle.write(content)
        os.chmod(temp_path, mode)
        os.replace(temp_path, path)
    finally:
        temp_path.unlink(missing_ok=True)


def copy_managed_file(source: Path, destination: Path) -> None:
    destination.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temp_name = tempfile.mkstemp(
        prefix=f".{destination.name}.", dir=destination.parent
    )
    os.close(descriptor)
    temp_path = Path(temp_name)
    try:
        shutil.copyfile(source, temp_path)
        os.chmod(temp_path, 0o640)
        os.replace(temp_path, destination)
    finally:
        temp_path.unlink(missing_ok=True)


def ensure_secret(secrets_path: Path, smart_hub_url: str) -> None:
    entry = f'smart_hub_voice_url: "{smart_hub_url}"\n'
    if not secrets_path.exists():
        atomic_write(secrets_path, entry)
        return
    content = secrets_path.read_text(encoding="utf-8")
    if re.search(r"(?m)^\s*smart_hub_voice_url\s*:", content):
        return
    separator = "" if not content or content.endswith("\n") else "\n"
    atomic_write(secrets_path, f"{content}{separator}{entry}")


def bootstrap(config_dir: Path, smart_hub_url: str) -> list[str]:
    config_dir.mkdir(parents=True, exist_ok=True)
    copy_managed_file(
        SOURCE_DIR / "packages" / "smart_hub.yaml",
        config_dir / "packages" / "smart_hub.yaml",
    )
    copy_managed_file(
        SOURCE_DIR / "custom_sentences" / "en" / "smart_hub.yaml",
        config_dir / "custom_sentences" / "en" / "smart_hub.yaml",
    )
    copy_managed_file(
        SOURCE_DIR / "dashboards" / "smart_hub.yaml",
        config_dir / "dashboards" / "smart_hub.yaml",
    )
    ensure_secret(config_dir / "secrets.yaml", smart_hub_url)

    configuration_path = config_dir / "configuration.yaml"
    if not configuration_path.exists():
        atomic_write(configuration_path, DEFAULT_CONFIGURATION)
        return []

    configuration = configuration_path.read_text(encoding="utf-8")
    warnings: list[str] = []
    if PACKAGE_INCLUDE not in configuration:
        warnings.append(
            "configuration.yaml already exists; add "
            "'homeassistant: packages: !include_dir_named packages' to load Smart Hub intents"
        )
    if DASHBOARD_FILENAME not in configuration:
        warnings.append(
            "configuration.yaml already exists; add the Smart Hub Lovelace dashboard include"
        )
    return warnings


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config-dir", required=True, type=Path)
    parser.add_argument(
        "--smart-hub-url",
        default="http://127.0.0.1:8080/api/voice/query",
    )
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    warnings = bootstrap(args.config_dir.expanduser().resolve(), args.smart_hub_url)
    for warning in warnings:
        print(f"[home-assistant bootstrap] WARNING: {warning}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
