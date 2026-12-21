# Boogey Lights 1.1.8

> Historical release notes. Later versions may supersede this behavior. See the [current guide](README.md) and [release history](CHANGELOG.md).

- Wait for a GEN2 controller acknowledgment on RGB writes. Failed or missing replies are reported to Home Assistant.
- Add `boogey_lights.set_effect_speed` on the controller's 0–9 scale. An off zone stores its setting for the next ON.
- Add `boogey_lights.set_color_rotation` for controller-run Rolling and Breathing with two or three RGB colors.
- Add `boogey_lights.set_white_output` for compatible dedicated outputs, with brightness and a 0–9 white mix. Enable this in integration options after checking the wiring. It is disabled by default.

Command acknowledgments confirm acceptance by the controller. The light entities continue to report commanded state.

See the [action examples](https://github.com/jfmoots/Boogey_Lights/blob/v1.1.8/README.md#gen2-color-controls). Update from Home Assistant Marketplace, or HACS on older Home Assistant versions, then restart Home Assistant.
