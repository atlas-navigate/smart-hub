from __future__ import annotations

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).parents[1]


def test_pi_install_and_update_scripts_are_valid_bash():
    scripts = [
        ROOT / "install.sh",
        ROOT / "deploy/update/smart-hub-update",
        ROOT / "deploy/kiosk/start-smart-hub-kiosk",
        ROOT / "deploy/home-assistant/manage",
    ]
    for script in scripts:
        subprocess.run(["bash", "-n", str(script)], check=True)
        assert script.read_text(encoding="utf-8").startswith("#!/usr/bin/env bash")


def test_update_systemd_units_are_present_and_pat_free():
    unit_dir = ROOT / "deploy/systemd"
    for unit in (
        "smart-hub.service",
        "smart-hub-home-assistant.service",
        "smart-hub-home-assistant-mdns.service",
        "smart-hub-mdns.service",
        "smart-hub-update.service",
        "smart-hub-update.timer",
        "smart-hub-update.path",
    ):
        assert (unit_dir / unit).is_file()

    deployment_text = "\n".join(
        path.read_text(encoding="utf-8")
        for path in [ROOT / "install.sh", *sorted((ROOT / "deploy").rglob("*"))]
        if path.is_file()
    )
    assert "https://ghp_" not in deployment_text
    assert "https://github_pat_" not in deployment_text


def test_home_assistant_container_uses_host_network_and_persistent_config():
    compose = (ROOT / "deploy/home-assistant/compose.yaml").read_text(encoding="utf-8")
    assert "ghcr.io/home-assistant/home-assistant:stable" in compose
    assert "network_mode: host" in compose
    assert "privileged: true" in compose
    assert "SMART_HUB_HA_CONFIG_DIR" in compose
    assert ":/config" in compose
    assert "127.0.0.1:8123/manifest.json" in compose


def test_home_assistant_bootstrap_creates_smart_hub_integration(tmp_path):
    config_dir = tmp_path / "home-assistant"
    script = ROOT / "deploy/home-assistant/bootstrap_config.py"
    subprocess.run(
        [sys.executable, str(script), "--config-dir", str(config_dir)],
        check=True,
    )

    configuration = (config_dir / "configuration.yaml").read_text(encoding="utf-8")
    assert "packages: !include_dir_named packages" in configuration
    assert "filename: dashboards/smart_hub.yaml" in configuration
    assert (config_dir / "packages/smart_hub.yaml").is_file()
    assert (config_dir / "custom_sentences/en/smart_hub.yaml").is_file()
    assert (config_dir / "dashboards/smart_hub.yaml").is_file()
    assert (
        'smart_hub_voice_url: "http://127.0.0.1:8080/api/voice/query"'
        in (config_dir / "secrets.yaml").read_text(encoding="utf-8")
    )

    configuration_path = config_dir / "configuration.yaml"
    configuration_path.write_text(f"{configuration}\n# user setting\n", encoding="utf-8")
    subprocess.run(
        [sys.executable, str(script), "--config-dir", str(config_dir)],
        check=True,
    )
    assert configuration_path.read_text(encoding="utf-8").endswith("# user setting\n")
