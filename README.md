# Smart Hub

A local-first smart display for time, weather, calendars, headlines, sports, stocks,
assigned productivity lists, alarms, timers, reminders, and Home Assistant automations.
The runtime is intentionally small: a FastAPI service, SQLite, and a framework-free
browser UI. The appliance also hosts Home Assistant Container for integrations and
Voice Preview Edition. A Raspberry Pi 5 with 4 GB RAM is recommended for the combined
services, and the same build can be developed on an NVIDIA Jetson Orin Nano.

## What works in this MVP

- Full-screen, responsive dashboard with clock, date, seven-day weather, calendar
  agenda/month view, RSS headlines, sports results, stock quotes, and upcoming tasks.
- User-selectable module visibility, order, and 12-column sizing from Layout settings.
- Persistent alarms, countdown timers, reminders, and recurring schedules.
- Persistent assigned to-dos with per-item and overall completion percentages.
- Scheduled Home Assistant service calls and Home Assistant mobile-app notifications.
- Google and Apple/iCloud calendars through Home Assistant calendar entities.
- Home Assistant conversation commands from the GUI and matching Voice Preview
  Edition access to headlines, weather, sports, stocks, calendars, hub tasks, and
  productivity list reporting and updates.
- GUI configuration for city/ZIP location lookup, timezone, display, RSS feeds,
  calendars, notifications, Home Assistant, NCAA basketball, favorite teams, and stocks.
- Offline application shell and stale provider caching for short network outages.
- A Home Assistant App dashboard backed by live entities for every Smart Hub module.

## Architecture

```text
Voice Preview Edition ──┐
Phone companion apps ───┼── Home Assistant :8123 ── Google Calendar
Google / iCloud auth ───┘          │                 Apple CalDAV
                                   │ loopback REST API
                                   ▼
Touch display ── browser ── Smart Hub :8080 ── SQLite tasks/to-dos/settings
                                  ├── Open-Meteo weather
                                  ├── RSS / Atom news
                                  ├── TheSportsDB + NCAA basketball
                                  └── Twelve Data market quotes

                       one Raspberry Pi or Jetson appliance
```

Home Assistant is the identity and automation bridge and runs on the same appliance by
default. The display never needs direct Google OAuth or an Apple account password. Home
Assistant exposes the resulting `calendar.*` entities, mobile notification actions, and
device services through one local API token.

## Run on the Jetson

Python 3.10 or newer is required.

```bash
python3 -m venv .venv
.venv/bin/pip install -e '.[dev]'
deploy/home-assistant/manage start
.venv/bin/smart-hub
```

The Home Assistant command requires Docker Engine 23 or newer and Docker Compose. Its
first start downloads the official Home Assistant image and can take several minutes.
Open Smart Hub at <http://localhost:8080> and Home Assistant at
<http://localhost:8123>. Complete Home Assistant onboarding promptly, create a long-lived
access token from your profile, and save that token under **Smart Hub → Settings → Home
Assistant**. Keep the default Smart Hub integration URL `http://127.0.0.1:8123`.

After enabling the included mDNS publisher below, other devices on the same LAN can use
<http://smart-hub.local:8080> for Smart Hub and
<http://homeassistant.local:8123> for Home Assistant.

Runtime-only environment variables are in [.env.example](.env.example). All normal
Smart Hub configuration is saved from the GUI to `data/smart-hub.db`. Development Home
Assistant configuration is persisted under `data/home-assistant`.

### Enable `smart-hub.local` on the Jetson

Avahi publishes the stable name even if the Jetson's address changes. The current
user service assumes this repository is at `~/smart-hub`:

```bash
sudo apt install avahi-daemon avahi-utils
install -D -m 0644 deploy/mdns/smart-hub-mdns-user.service \
  ~/.config/systemd/user/smart-hub-mdns.service
install -D -m 0644 deploy/mdns/home-assistant-mdns-user.service \
  ~/.config/systemd/user/home-assistant-mdns.service
systemctl --user daemon-reload
systemctl --user enable --now smart-hub-mdns.service home-assistant-mdns.service
```

Verify both aliases with `avahi-resolve-host-name -4 smart-hub.local` and
`avahi-resolve-host-name -4 homeassistant.local`. mDNS works on the local multicast
network; VLANs or an isolated phone/voice network may require an mDNS reflector or a
reserved IP fallback. Smart Hub uses port `8080`; Home Assistant uses port `8123`.

## Connect Home Assistant

1. Open `http://homeassistant.local:8123` (or the appliance's numeric LAN IP on port
   `8123`) and complete Home Assistant onboarding.
2. In Home Assistant, add the **Google Calendar** integration. For Apple Calendar,
   add **CalDAV** with `https://caldav.icloud.com` and an Apple app-specific password.
3. Open your Home Assistant profile and create a long-lived access token.
4. In Smart Hub, open **Settings → Home Assistant**, keep the local URL
   `http://127.0.0.1:8123`, enter the token,
   then choose **Save & test connection**.
5. Choose **Discover entities** and select the calendar and phone notification
   actions you want. Save again.

The token is stored locally in SQLite. The settings API only reports whether a token
exists; it never returns the token to the browser.

### Voice Preview Edition shared-data answers

No local LLM is required. The Voice Preview Edition connects to Home Assistant's
built-in Assist pipeline. The included custom intents make Home Assistant call Smart
Hub for its answer, so a spoken headline, score, or stock quote is based on the same
cached data shown on screen. See the complete [Voice Preview Edition setup guide](docs/home-assistant-voice.md).

The managed container bootstraps the package, custom sentences, dashboard, and secret
automatically. The generated `/config/secrets.yaml` entry uses loopback because both
services share the appliance network:

```yaml
smart_hub_voice_url: "http://127.0.0.1:8080/api/voice/query"
```

For an existing or external Home Assistant configuration, copy
[the package](deploy/home-assistant/packages/smart_hub.yaml) and
[custom sentences](deploy/home-assistant/custom_sentences/en/smart_hub.yaml) manually.
If packages are not already enabled, add this beneath `homeassistant:` in
`configuration.yaml`:

   ```yaml
   homeassistant:
     packages: !include_dir_named packages
   ```

Check the configuration and restart Home Assistant. Test phrases under
   **Developer tools → Assist** before trying the Voice Preview Edition.

Normal Home Assistant voice control and timers continue to use its native Assist
pipeline. The included custom phrases add Smart Hub-specific questions such as
“What are the hub headlines?” and “What are my hub sports scores?” Say “Set a hub
timer for 10 minutes” or “Remind me on the hub in 20 minutes to check the oven” when
you want the item to appear and ring on this display. Voice can also report, create,
assign, update, and complete productivity items, for example “Add finish the report
to the hub to-do list for Alex” and “Set the hub to-do finish the report to 75 percent.”

### Home Assistant App dashboard

Smart Hub can publish status, weather, calendar, timer/schedule, headline, sports,
stock, and productivity entities to Home Assistant. These entities remain available
when you hide or resize a module on the physical display.

1. In **Smart Hub → Settings → Home Assistant**, configure the URL and long-lived
   token, enable **Publish app module entities**, save, and select **Sync app modules**.
2. Copy [smart_hub.yaml](deploy/home-assistant/dashboards/smart_hub.yaml) to
   `/config/dashboards/smart_hub.yaml` in Home Assistant.
3. Add this beneath the top-level `lovelace:` key in `configuration.yaml` (merge it
   with that key if it already exists):

   ```yaml
   lovelace:
     dashboards:
       smart-hub:
         mode: yaml
         filename: dashboards/smart_hub.yaml
         title: Smart Hub
         icon: mdi:view-dashboard
         show_in_sidebar: true
   ```

4. Check the configuration and restart Home Assistant. **Smart Hub** then appears in
   the Home Assistant web UI and mobile app sidebar. The app's Assist button uses the
   same custom intents for spoken or typed module questions and productivity changes.

## Raspberry Pi 5 deployment

Use 64-bit Raspberry Pi OS with Desktop. Because the appliance now runs Chromium,
Smart Hub, and Home Assistant together, a Raspberry Pi 5 with 4 GB RAM is recommended.
A 2 GB model is the practical minimum when speech processing uses Home Assistant Cloud;
it is not suitable for a general local speech model or LLM. Voice Preview Edition
connects to the Home Assistant server hosted on this appliance, and Home Assistant
forwards Smart Hub-specific intents over loopback.

After the repository has been pushed to GitHub, install it on the Pi with:

```bash
git clone https://github.com/atlas-navigate/smart-hub.git
cd smart-hub
sudo ./install.sh
```

The installer is repeatable and performs the complete appliance setup:

- Installs Python, build tools, Chromium, Avahi/mDNS, Git, and required system packages.
- Creates a locked-down `smart-hub` service account, `/opt/smart-hub` checkout,
  isolated Python environment, and persistent `/var/lib/smart-hub` data directory.
- Installs a supported Docker Engine when needed, runs the official Home Assistant
  Container with persistent configuration in `/var/lib/home-assistant`, and bootstraps
  the Smart Hub voice package.
- Installs and enables Home Assistant, the dashboard, `smart-hub.local`, kiosk
  autostart, updater, timer, and manual-update trigger services.
- Validates Python imports and systemd units, then waits for both live health endpoints.

Use `sudo ./install.sh --no-kiosk` for Raspberry Pi OS Lite, or
`sudo ./install.sh --kiosk-user USER` when the desktop account is not the account that
invoked `sudo`. Use `--no-home-assistant` only when deliberately connecting to an
external Home Assistant server. Run `./install.sh --help` for all options.

### Software updates

The Pi checks the configured GitHub `main` branch every 15 minutes. It accepts only
fast-forward history, installs Python dependency changes, restarts Smart Hub, and
waits for the health check. If installation or startup fails, it automatically resets
to and reinstalls the previous commit and database backup. The five most recent update
backups are retained under `/var/lib/smart-hub/backups`. Dashboard data and secrets are
not part of the Git checkout and remain in `/var/lib/smart-hub` through updates.

To request an immediate check, open **Settings → Software → Check for updates now**,
or run:

```bash
sudo systemctl start smart-hub-update.service
journalctl -u smart-hub-update.service -n 100 --no-pager
systemctl list-timers smart-hub-update.timer
```

The public HTTPS repository does not need a GitHub token. Do not put a PAT in the
remote URL, installer command, or tracked files. If the repository becomes private,
use a read-only GitHub deploy key and pass its SSH URL with `--repo`.

## Sports provider note

The default TheSportsDB key `123` supports team search, schedules, and recent results.
Its premium plan is required for faster live-score endpoints. Provider code is kept
behind one adapter so a licensed league-specific data source can be added later
without changing the GUI.

## Development and tests

```bash
.venv/bin/ruff check .
.venv/bin/pytest
```

The OpenAPI explorer is available at <http://localhost:8080/docs>.

## Current boundaries

- Internet provider data requires network access; cached data remains available after
  it has been loaded once, but the cache is memory-only in this MVP.
- A browser generally requires one user interaction before it permits alarm audio.
  The kiosk command includes Chromium's autoplay flag for appliance use.
- Calendar editing stays in Google, Apple, or Home Assistant. Smart Hub currently
  reads calendar events and creates its own local reminders/schedules.
- Expose the service only on a trusted home LAN. Add a reverse proxy with HTTPS and
  authentication before making it reachable from the public internet.
