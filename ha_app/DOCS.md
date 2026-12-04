# Split-Flap Middleware (Home Assistant App)

This app runs the `splitflap-middleware` service locally inside Home Assistant OS, persisting recipes, schedules, and display layouts in `/data/splitflap.db`.

## Configuration

| Option | Description | Default |
| --- | --- | --- |
| `board_host` | HTTP base URL of your Master ESP32-C3 controller on your LAN | `http://192.168.0.90` |
| `board_id` | Logical board identifier | `default` |
| `api_token` | Optional Bearer token for `/api/v1/*` requests (leave empty for open LAN access) | `""` |
| `timezone` | IANA timezone for Clock recipes and Cron schedules | `America/Chicago` |
| `poll_interval_seconds` | Scheduler/recipe poll interval in seconds | `60` |

## Example Home Assistant `rest_command`

Add this to your `configuration.yaml` to push alerts or messages from automations:

```yaml
rest_command:
  splitflap_notify:
    url: "http://localhost:8080/api/v1/display"
    method: POST
    content_type: "application/json"
    payload: >
      {
        "text": "{{ text }}",
        "transient": {{ transient | default(true) | tojson }},
        "hold_seconds": {{ hold_seconds | default(30) }},
        "priority": {{ priority | default(80) }}
      }
```
