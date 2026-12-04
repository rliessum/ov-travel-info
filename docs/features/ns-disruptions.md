# NS Disruption Monitoring

When **Monitor disruptions and maintenance** is enabled on an NS station entry, the integration adds a disruption binary sensor grouped under the station device.

## Entity

**Entity ID**: `binary_sensor.ns_<station>_disruptions`

- **State**: `on` when active disruptions apply to the station, `off` when clear, `unknown` after 30 minutes without a successful disruptions response.
- **Name when on**: Primary disruption headline (e.g. `Amsterdam Zuid - Schiphol - Leiden Centraal. (+2)`).
- **Attributes**: `message`, `title`, `cause`, `situation`, `additional_travel_time`, `expected_duration`, `period`, `phase`, `disruption_type`, `level`, `stations`, `count`, `station_name`, `other_disruptions`, `latitude`, `longitude`, `disruptions` (full list), and `geojson` (Point FeatureCollection from Spoorkaart when rail-map geometry is available).

## Configuration

1. Go to **Settings** → **Devices & Services** → **RET & NS Departures**
2. Click **Configure** on an NS station entry
3. Toggle **Monitor disruptions and maintenance** and click **Submit**

Uses the same NS API key (`Ocp-Apim-Subscription-Key`) as departures. Subscribe to the **Ns-App** product on [apiportal.ns.nl](https://apiportal.ns.nl); Spoorkaart map enrichment is optional and degrades gracefully if not subscribed.

## Example Automations and Cards

### Notify on New Disruptions

```yaml
automation:
  - alias: "Alert: NS Disruption"
    trigger:
      - platform: state
        entity_id: binary_sensor.ns_rotterdam_centraal_disruptions
        from: 'off'
        to: 'on'
    action:
      - service: notify.mobile_app
        data:
          title: "NS Disruption Alert"
          message: >
            {{ state_attr('binary_sensor.ns_rotterdam_centraal_disruptions', 'disruptions')[0]['title'] }}
            {{ state_attr('binary_sensor.ns_rotterdam_centraal_disruptions', 'disruptions')[0]['cause'] }}
```

### Display Disruptions on Dashboard

```yaml
type: conditional
conditions:
  - entity: binary_sensor.ns_rotterdam_centraal_disruptions
    state: 'on'
card:
  type: markdown
  title: Active Disruptions
  content: |
    {% for d in state_attr('binary_sensor.ns_rotterdam_centraal_disruptions', 'disruptions') %}
    **{{ d.title }}**
    - Type: {{ d.disruption_type }}
    - Impact: {{ d.impact }}/5
    - Cause: {{ d.cause }}
    - Period: {{ d.period }}
    ---
    {% endfor %}
```

### High Impact Alert

```yaml
automation:
  - alias: "Alert: High Impact Disruption"
    trigger:
      - platform: state
        entity_id: binary_sensor.ns_rotterdam_centraal_disruptions
    condition:
      - condition: template
        value_template: >
          {{ state_attr('binary_sensor.ns_rotterdam_centraal_disruptions', 'disruptions') |
             selectattr('impact', 'ge', 4) | list | length > 0 }}
    action:
      - service: notify.mobile_app
        data:
          title: "Major NS Disruption"
          message: "High impact disruption detected at your station!"
          data:
            priority: high
```
