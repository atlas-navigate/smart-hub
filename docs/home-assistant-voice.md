# Home Assistant Voice Preview Edition

Smart Hub does not need or run a local LLM. Voice Preview Edition captures audio and
sends it through an Assist pipeline in Home Assistant. Home Assistant's built-in
conversation agent recognizes the included Smart Hub sentences, calls the hub over
your LAN, and speaks the JSON response returned by `/api/voice/query`.

## 1. Configure Voice Preview Edition

Pair Voice Preview Edition using Home Assistant's discovery and setup wizard. Under
**Settings → Voice assistants**, assign it an assistant that uses:

- **Conversation agent:** Home Assistant
- **Speech-to-text and text-to-speech:** Home Assistant Cloud is the simplest option
  for low-powered hardware. A focused local Speech-to-Phrase pipeline also works for
  the predefined sentences if you prefer it.

Neither choice uses an LLM on the Jetson or Raspberry Pi. The built-in conversation
agent handles normal Home Assistant commands and the exact Smart Hub intents below.

## 2. Confirm Home Assistant can reach Smart Hub

From another device on the same local network, open:

```text
http://smart-hub.local:8080/api/health
```

You should receive JSON with `"status":"ok"`. The included mDNS service publishes
`smart-hub.local` even when the device address changes. If Home Assistant is on a
different VLAN or cannot resolve mDNS, use a router-reserved IP address instead.

## 3. Install the included Home Assistant files

Copy these repository files into Home Assistant:

```text
deploy/home-assistant/packages/smart_hub.yaml
  → /config/packages/smart_hub.yaml

deploy/home-assistant/custom_sentences/en/smart_hub.yaml
  → /config/custom_sentences/en/smart_hub.yaml

deploy/home-assistant/dashboards/smart_hub.yaml
  → /config/dashboards/smart_hub.yaml
```

Add the hub endpoint to `/config/secrets.yaml`:

```yaml
smart_hub_voice_url: "http://smart-hub.local:8080/api/voice/query"
```

Enable packages beneath your existing `homeassistant:` section in
`/config/configuration.yaml`:

```yaml
homeassistant:
  packages: !include_dir_named packages
```

Do not add a second `homeassistant:` key if one already exists. Add only the
`packages:` line beneath the existing key.

Run **Developer tools → YAML → Check configuration**, fix any reported error, and
restart Home Assistant.

## 4. Add every module to the Home Assistant App

In Smart Hub, open **Settings → Home Assistant**, enable **Publish app module entities**,
save, and select **Sync app modules**. This creates these Home Assistant entities:

- `sensor.smart_hub_status`
- `sensor.smart_hub_weather`
- `sensor.smart_hub_calendar`
- `sensor.smart_hub_tasks`
- `sensor.smart_hub_headlines`
- `sensor.smart_hub_sports`
- `sensor.smart_hub_market`
- `sensor.smart_hub_productivity`

Add the included phone-friendly dashboard beneath the existing top-level `lovelace:`
key in `/config/configuration.yaml`:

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

Do not add a second `lovelace:` key if one already exists. After checking the YAML and
restarting, **Smart Hub** appears in the Home Assistant sidebar and Companion App.
Display layout choices do not remove these entities: a module can be hidden from the
wall display and still be read in the app or through Assist.

## 5. Test before using the wake word

Go to **Settings → Voice assistants**, open the assistant assigned to Voice Preview
Edition, select **Debug**, and run a text pipeline with:

```text
What are the hub headlines?
```

The debug result should show `SmartHubNews`, and the response should match the hub's
headline card. Then use the selected wake word, such as “Okay Nabu,” and say one of:

- “What are the hub headlines?”
- “What does the hub say about the weather?”
- “What are my hub sports scores?”
- “What are my hub stock prices?”
- “What is on my hub calendar?”
- “What hub timers are active?”
- “What is on my hub to-do list?”
- “What is Jordan working on on the hub?”
- “Add prepare the slides to the hub to-do list.”
- “Add prepare the slides to the hub to-do list for Jordan.”
- “Set the hub to-do prepare the slides to 50 percent complete.”
- “Assign the hub to-do prepare the slides to Jordan.”
- “Mark the hub to-do prepare the slides complete.”
- “Set a hub timer for 10 minutes.”
- “Remind me on the hub in 20 minutes to check the oven.”

Normal requests such as turning on a light continue to be handled directly by Home
Assistant. Hub data questions and productivity changes are forwarded to Smart Hub,
so Voice Preview and the screen use the same records. Use Cloud speech-to-text or
Whisper if you want arbitrary to-do titles and assignee names; the more constrained
Speech-to-Phrase pipeline is best for fixed commands. Without an LLM, arbitrary
general-knowledge questions are outside the built-in conversation agent's scope; a
cloud conversation agent can be added later without placing an LLM on the Pi.

## Troubleshooting

- If the sentence is not recognized, use **Developer tools → Assist** to confirm the
  custom intent is loaded.
- If the intent matches but no answer returns, verify Home Assistant can reach the
  Smart Hub LAN URL and that port `8080` is not blocked. If `.local` does not resolve
  across your network layout, use a router-reserved IP in `smart_hub_voice_url`.
- If the answer says a source is unavailable, open the Smart Hub dashboard and fix
  that provider in Settings; voice deliberately uses the same cached dashboard data.
- The Home Assistant token configured in Smart Hub is still required for calendars,
  notifications, and device actions. It is separate from the Voice-to-Smart-Hub REST
  call.
