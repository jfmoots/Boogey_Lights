# Boogey Lights for Home Assistant

Local Bluetooth control for Boogey Lights GEN2 controllers, with independent RGB zones, built-in effects, custom color rotations, and optional dedicated white-output control.

![Boogey Lights](assets/logo.png)

## Current status

The latest published release is **v1.1.10**, matching the integration manifest. It adds optional four-digit controller-password support. Recent releases also add acknowledged RGB commands, effect speed and color rotation actions, and connection validation during setup.

This is a custom integration tested with a GEN2 dual-zone RGB underglow installation and the Dual Zone HD RF Wireless + Bluetooth Combo Controller. Other GEN2 models and dedicated white-output wiring need validation on the target hardware.

Home Assistant reports **commanded RGB state**, not measured light output. Controller acknowledgments confirm command acceptance; changes made with the vendor app or RF remote are not read back into Home Assistant. See [state and diagnostics](#state-and-diagnostics) before using entity state to confirm shutdown.

- [Release history](CHANGELOG.md)
- [Shutdown package and hardware validation](docs/stabilization-validation.md)
- [Development and automated checks](docs/development.md)
- [Report an issue](https://github.com/jfmoots/Boogey_Lights/issues)

## Installation and updates

### HACS custom repository

1. In HACS, open **Custom repositories**.
2. Add `https://github.com/jfmoots/Boogey_Lights` with category **Integration**.
3. Download **Boogey Lights**.
4. Restart Home Assistant, then follow [setup](#setup).

This repository includes HACS metadata. Adding it as a custom repository does not require it to be listed in the default catalog.

### Manual installation

Copy the entire `custom_components/boogey_lights` folder from the desired release into:

```text
config/custom_components/boogey_lights/
```

Restart Home Assistant, then follow setup. For updates, replace that folder with the new release's copy and restart Home Assistant. Reloading YAML alone does not load Python integration changes.

## Setup

Home Assistant needs a working, connectable Bluetooth adapter or Bluetooth proxy within range of the controller.

1. Open **Settings → Devices & services → Add integration → Boogey Lights**.
2. Select a discovered controller, or choose **Enter address manually**.
3. Set the integration and zone names. The defaults are **Passenger Side** for zone 1 and **Driver Side** for zone 2; choose names that match your wiring.
4. If the controller has a four-digit password set in the vendor app, enter it.
5. Complete the connection test. It checks the expected GEN2 characteristics, subscribes to notifications, and signs in if a password is provided, without changing the lights.

Manual setup offers **Skip connection test** for an offline controller. Skipping validation creates the entry without confirming that the controller is reachable or compatible.

### Controller password

In **Configure** on the integration, enter a replacement four-digit password, leave the field blank to keep a saved password, or choose **Forget the saved controller password** to remove it from Home Assistant. Home Assistant stores the password in integration options and signs in on each new connection. Rejected credentials are reported without logging the password.

Set or change the controller's own password in the Boogey Lights app. Clearing Home Assistant's saved copy does not remove the controller's password.

## Light entities

Each controller exposes three RGB light entities:

| Entity | Target |
| --- | --- |
| Passenger Side (default name) | Zone 1 |
| Driver Side (default name) | Zone 2 |
| All | Both zones |

Each supports power, brightness, RGB color, and effects. Entity IDs depend on your chosen names and Home Assistant's entity registry; replace example IDs with yours.

**All** reports on only when both zones are commanded on. If one zone is on, All reports off. Use explicit `light.turn_on` and `light.turn_off` actions for bulk control rather than relying on an All toggle. For complete shutdown, target All once; parallel OFF calls to All and both zones are unnecessary.

### Built-in effects

- Steady
- Single Color Strobe
- 7 Color Strobe
- 7 Color Switching
- Single Color Breathing
- 7 Color Breathing
- 7 Color Morphing

Custom Color Rolling and Custom Color Breathing become selectable after a rotation palette has been configured for that entity.

## GEN2 color controls

Use these actions in Home Assistant scripts or automations. Brightness in the custom actions uses **1–255**, RGB components use **0–255**, and speed and white mix use **0–9**.

### Effect speed

`boogey_lights.set_effect_speed` updates an active zone's effect speed. For an off zone it saves the speed for the next ON. Targeting All updates each side while preserving its own colors.

```yaml
action: boogey_lights.set_effect_speed
target:
  entity_id: light.boogey_lights_all
data:
  speed: 4
```

### Custom color rotation

`boogey_lights.set_color_rotation` runs a two- or three-color palette on the controller. It turns on the target zone(s). The mode defaults to **Custom Color Rolling**; **Custom Color Breathing** is also supported. Speed and brightness are optional and otherwise retain the entity's settings.

```yaml
action: boogey_lights.set_color_rotation
target:
  entity_id: light.boogey_lights_all
data:
  colors:
    - [255, 0, 0]
    - [255, 255, 255]
  mode: Custom Color Rolling
  speed: 4
  brightness: 70
```

Choose **Steady** to leave rotation. Save repeatable palettes as Home Assistant scripts.

### Dedicated white outputs

Enable **Dedicated white outputs** in the integration's Configure options only after confirming compatible controller outputs and wiring. This option is disabled by default.

`boogey_lights.set_white_output` controls dedicated outputs through an action; it does not create separate white light entities. The RGB entities and their confirmation attributes do not track white-output state.

```yaml
action: boogey_lights.set_white_output
target:
  entity_id: light.boogey_lights_all
data:
  enabled: true
  brightness: 128
  mix: 5
```

Use `enabled: false` to disable white output. The default brightness is 128 and default raw mix is 5; mix is not a calibrated color temperature. With this option enabled, normal light OFF also disables the corresponding dedicated white output.

## State and diagnostics

The three entities share one commanded-state model. Successful RGB operations update the affected zones together. Home Assistant restores remembered RGB settings after restart, with command confirmation initially false.

| Attribute | Meaning |
| --- | --- |
| `command_confirmed` | Confirmation for the zone's commanded RGB state; All requires both zones. False initially and after relevant failures. Does not measure light output or track white actions. |
| `last_transport_error` | Most recently recorded coordinator communication error, shared across the controller's RGB entities. |
| `last_successful_command` | Unix timestamp of the last successful RGB/power operation recorded by the coordinator, shared across entities. |
| `effect_speed` | Remembered speed, 0–9. |
| `rotation_colors` | Remembered custom RGB palette. |

Current power/zone and RGB commands wait for controller acknowledgments. Warm ON avoids redundant master-power and unchanged RGB writes. All OFF uses the native All RGB OFF command, with master-power OFF as a fallback if the controller explicitly rejects it. This supersedes the longer shutdown sequences described in early release notes.

Bluetooth sessions are reused while warm, released after five idle minutes, and refreshed on the next command after three minutes of connection age. Reconnects wait for a fresh connectable advertisement. The cold-command budget is 45 seconds; a complete operation, including queueing, is bounded to 50 seconds. A cold call can therefore take substantially longer than a warm call.

For troubleshooting, enable integration logging:

```yaml
logger:
  logs:
    custom_components.boogey_lights: info
```

Logs identify connection stages, reconnect reasons, and candidate adapter/proxy information. A candidate source is diagnostic context, not a guarantee of the final connection route. When reporting an issue, include the integration and Home Assistant versions, controller model, Bluetooth setup, action that failed, and relevant logs.

## Apple Home

Expose the light entities through Home Assistant's **HomeKit Bridge** for Apple Home and Siri power, brightness, and color control. Effects and controller-specific actions remain available in Home Assistant.

## Shutdown automation and validation

The optional [Mooterhome shutdown package](examples/mooterhome_boogey_shutdown.yaml) retries OFF up to three times, checks both zone entities and command confirmation, and creates a persistent Home Assistant notification when confirmation fails.

It contains installation-specific entity IDs and Holiday helpers. Follow the [adaptation and validation guide](docs/stabilization-validation.md) before installing it. Confirmation is not proof of physical darkness; observe the lights during hardware acceptance testing.

## Branding

Artwork is included under `assets/`, `custom_components/boogey_lights/`, and `brands/custom_integrations/boogey_lights/`.
