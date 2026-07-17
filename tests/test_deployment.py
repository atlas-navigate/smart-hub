from __future__ import annotations

import subprocess
from pathlib import Path

ROOT = Path(__file__).parents[1]


def test_pi_install_and_update_scripts_are_valid_bash():
    scripts = [
        ROOT / "install.sh",
        ROOT / "deploy/update/smart-hub-update",
        ROOT / "deploy/kiosk/start-smart-hub-kiosk",
    ]
    for script in scripts:
        subprocess.run(["bash", "-n", str(script)], check=True)
        assert script.read_text(encoding="utf-8").startswith("#!/usr/bin/env bash")


def test_update_systemd_units_are_present_and_pat_free():
    unit_dir = ROOT / "deploy/systemd"
    for unit in (
        "smart-hub.service",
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
