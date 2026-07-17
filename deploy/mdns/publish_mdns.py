#!/usr/bin/env python3
"""Publish a stable Smart Hub mDNS alias for the current primary IPv4 address."""

from __future__ import annotations

import argparse
import ipaddress
import logging
import re
import shutil
import signal
import subprocess
import time
from collections.abc import Sequence

LOGGER = logging.getLogger("smart-hub-mdns")
SRC_PATTERN = re.compile(r"\bsrc\s+(\d{1,3}(?:\.\d{1,3}){3})\b")
STOP_REQUESTED = False


def primary_ipv4() -> str | None:
    """Return the source address Linux would use for local mDNS multicast."""
    try:
        result = subprocess.run(
            ["ip", "-4", "-o", "route", "get", "224.0.0.251"],
            check=False,
            capture_output=True,
            text=True,
            timeout=5,
        )
    except (OSError, subprocess.TimeoutExpired):
        result = None
    match = SRC_PATTERN.search(result.stdout) if result else None
    candidates = [match.group(1)] if match else []
    if not candidates:
        try:
            fallback = subprocess.run(
                ["hostname", "-I"],
                check=False,
                capture_output=True,
                text=True,
                timeout=5,
            )
            candidates = fallback.stdout.split()
        except (OSError, subprocess.TimeoutExpired):
            candidates = []
    for candidate in candidates:
        try:
            address = ipaddress.ip_address(candidate)
        except ValueError:
            continue
        if isinstance(address, ipaddress.IPv4Address) and not address.is_loopback:
            return str(address)
    return None


def stop_processes(processes: Sequence[subprocess.Popen[bytes]]) -> None:
    for process in processes:
        if process.poll() is None:
            process.terminate()
    deadline = time.monotonic() + 3
    for process in processes:
        if process.poll() is not None:
            continue
        try:
            process.wait(timeout=max(0.1, deadline - time.monotonic()))
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=2)


def start_publishers(
    hostname: str,
    address: str,
    service_name: str,
    port: int,
    *,
    address_only: bool = False,
):
    address_binary = shutil.which("avahi-publish-address")
    service_binary = shutil.which("avahi-publish-service")
    if not address_binary or not service_binary:
        raise RuntimeError("avahi-utils is required (avahi-publish-address was not found)")
    LOGGER.info("Publishing %s as %s", hostname, address)
    address_process = subprocess.Popen(
        [address_binary, "--no-fail", "--no-reverse", hostname, address]
    )
    processes = [address_process]
    if not address_only:
        processes.append(
            subprocess.Popen(
                [
                    service_binary,
                    "--no-fail",
                    f"--host={hostname}",
                    service_name,
                    "_http._tcp",
                    str(port),
                    "path=/",
                ]
            )
        )
    return processes


def request_stop(_signal_number: int, _frame: object) -> None:
    global STOP_REQUESTED
    STOP_REQUESTED = True


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--hostname", default="smart-hub.local")
    parser.add_argument("--service-name", default="Smart Hub")
    parser.add_argument("--port", type=int, default=8080)
    parser.add_argument("--check-seconds", type=int, default=10)
    parser.add_argument(
        "--address-only",
        action="store_true",
        help="Publish only the hostname alias; another process already advertises the service",
    )
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    signal.signal(signal.SIGINT, request_stop)
    signal.signal(signal.SIGTERM, request_stop)
    processes: list[subprocess.Popen[bytes]] = []
    published_address: str | None = None
    try:
        while not STOP_REQUESTED:
            address = primary_ipv4()
            publisher_failed = any(process.poll() is not None for process in processes)
            if address and (address != published_address or publisher_failed or not processes):
                stop_processes(processes)
                processes = start_publishers(
                    args.hostname,
                    address,
                    args.service_name,
                    args.port,
                    address_only=args.address_only,
                )
                published_address = address
            elif not address and published_address:
                LOGGER.warning("No usable IPv4 address; withdrawing %s", args.hostname)
                stop_processes(processes)
                processes = []
                published_address = None
            time.sleep(max(2, args.check_seconds))
    finally:
        stop_processes(processes)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
