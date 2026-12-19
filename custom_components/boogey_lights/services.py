"""Home Assistant actions for controller-specific color settings."""

import voluptuous as vol

from homeassistant.components.light import DOMAIN as LIGHT_DOMAIN
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import config_validation as cv, service

from .const import CONTROL_LEVEL_MAX, DOMAIN, ROTATION_EFFECTS

CONTROL_LEVEL = vol.All(vol.Coerce(int), vol.Range(min=0, max=CONTROL_LEVEL_MAX))
BYTE = vol.All(vol.Coerce(int), vol.Range(min=0, max=255))
BRIGHTNESS = vol.All(vol.Coerce(int), vol.Range(min=1, max=255))
RGB_COLOR = vol.All([BYTE], vol.Length(min=3, max=3))


@callback
def async_setup_services(hass: HomeAssistant) -> None:
    service.async_register_platform_entity_service(
        hass, DOMAIN, "set_effect_speed",
        entity_domain=LIGHT_DOMAIN,
        schema={vol.Required("speed"): CONTROL_LEVEL},
        func="async_set_effect_speed",
    )
    service.async_register_platform_entity_service(
        hass, DOMAIN, "set_color_rotation",
        entity_domain=LIGHT_DOMAIN,
        schema={
            vol.Required("colors"): vol.All([RGB_COLOR], vol.Length(min=2, max=3)),
            vol.Optional("mode", default="Custom Color Rolling"): vol.In(ROTATION_EFFECTS),
            vol.Optional("speed"): CONTROL_LEVEL,
            vol.Optional("brightness"): BRIGHTNESS,
        },
        func="async_set_color_rotation",
    )
    service.async_register_platform_entity_service(
        hass, DOMAIN, "set_white_output",
        entity_domain=LIGHT_DOMAIN,
        schema={
            vol.Required("enabled"): cv.boolean,
            vol.Optional("brightness", default=128): BRIGHTNESS,
            vol.Optional("mix", default=5): CONTROL_LEVEL,
        },
        func="async_set_white_output",
    )
