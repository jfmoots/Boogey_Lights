from __future__ import annotations

import logging
import re

import voluptuous as vol

from homeassistant import config_entries
from homeassistant.components import bluetooth
from homeassistant.const import CONF_NAME
from homeassistant.core import callback
from homeassistant.helpers.selector import TextSelector, TextSelectorConfig, TextSelectorType

from .boogey import BoogeyClient, BoogeyCommunicationError, BoogeyConnectionError
from .const import (
    CONF_ADDRESS,
    CONF_CLEAR_CONTROLLER_PASSWORD,
    CONF_CONTROLLER_PASSWORD,
    CONF_DEVICE_NAME,
    CONF_SELECTION,
    CONF_SKIP_CONNECTION_TEST,
    CONF_WHITE_OUTPUTS,
    CONF_ZONE_1_NAME,
    CONF_ZONE_2_NAME,
    CONTROLLER_PASSWORD_PATTERN,
    DEFAULT_NAME,
    DEFAULT_ZONE_1_NAME,
    DEFAULT_ZONE_2_NAME,
    DOMAIN,
)

_LOGGER = logging.getLogger(__name__)

MANUAL = "manual"
PASSWORD_INPUT = TextSelector(TextSelectorConfig(type=TextSelectorType.PASSWORD))


class BoogeyLightsConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    VERSION = 1

    @staticmethod
    @callback
    def async_get_options_flow(config_entry):
        return BoogeyLightsOptionsFlow()

    def __init__(self) -> None:
        self._discovered: dict[str, str] = {}

    @callback
    def _get_discovered_devices(self) -> dict[str, str]:
        """Return discovered Boogey-looking BLE devices as address -> label."""
        devices: dict[str, str] = {}
        for info in bluetooth.async_discovered_service_info(self.hass, connectable=True):
            name = info.name or info.local_name or ""
            address = info.address
            if not address:
                continue
            # Boogey GEN2 controllers advertise like BLE#0x609866F31D92.
            # Keep the filter a little broad for clones/firmware variants.
            if name.startswith("BLE#") or "BOOGEY" in name.upper():
                devices[address] = f"{name or 'Boogey Lights'} ({address})"
        return devices

    async def async_step_user(self, user_input=None):
        errors: dict[str, str] = {}
        self._discovered = self._get_discovered_devices()

        if user_input is not None:
            selection = user_input[CONF_SELECTION]
            if selection == MANUAL:
                return await self.async_step_manual()
            return await self._create_or_name_entry(selection, self._discovered.get(selection, DEFAULT_NAME))

        options = dict(self._discovered)
        options[MANUAL] = "Enter address manually"

        schema = vol.Schema({vol.Required(CONF_SELECTION): vol.In(options)})

        return self.async_show_form(step_id="user", data_schema=schema, errors=errors)

    async def async_step_manual(self, user_input=None):
        errors: dict[str, str] = {}

        if user_input is not None:
            address = user_input[CONF_ADDRESS].strip().upper()
            return await self._create_or_name_entry(
                address, user_input.get(CONF_NAME, DEFAULT_NAME), manual=True
            )

        schema = vol.Schema(
            {
                vol.Required(CONF_NAME, default=DEFAULT_NAME): str,
                vol.Required(CONF_ADDRESS): vol.All(str, vol.Strip, vol.Length(min=1)),
            }
        )
        return self.async_show_form(step_id="manual", data_schema=schema, errors=errors)

    async def _create_or_name_entry(
        self, address: str, discovered_label: str, *, manual: bool = False
    ):
        await self.async_set_unique_id(address)
        self._abort_if_unique_id_configured()

        default_name = DEFAULT_NAME
        if discovered_label and "(" in discovered_label:
            default_name = discovered_label.split("(", 1)[0].strip() or DEFAULT_NAME

        self.context["title_placeholders"] = {CONF_NAME: default_name}
        self._pending_address = address
        self._pending_name = default_name
        self._manual_setup = manual
        return await self.async_step_options()

    async def async_step_options(self, user_input=None):
        errors: dict[str, str] = {}
        values = user_input or {}
        if user_input is not None:
            password = user_input.get(CONF_CONTROLLER_PASSWORD) or None
            if password and not re.fullmatch(CONTROLLER_PASSWORD_PATTERN, password):
                errors[CONF_CONTROLLER_PASSWORD] = "invalid_controller_password"
            elif not (self._manual_setup and user_input.get(CONF_SKIP_CONNECTION_TEST)):
                try:
                    await BoogeyClient(
                        self.hass, self._pending_address, password=password
                    ).async_test_connection()
                except BoogeyConnectionError as err:
                    _LOGGER.debug("Boogey setup connection test failed: %s", err)
                    errors["base"] = f"connection_{err.stage}"
                except BoogeyCommunicationError as err:
                    _LOGGER.debug("Boogey setup connection test failed: %s", err)
                    errors["base"] = "connection_failed"
            if not errors:
                name = user_input[CONF_NAME]
                return self.async_create_entry(
                    title=name,
                    options={CONF_CONTROLLER_PASSWORD: password} if password else {},
                    data={
                        CONF_NAME: name,
                        CONF_ADDRESS: self._pending_address,
                        CONF_DEVICE_NAME: self._pending_name,
                        CONF_ZONE_1_NAME: user_input[CONF_ZONE_1_NAME],
                        CONF_ZONE_2_NAME: user_input[CONF_ZONE_2_NAME],
                    },
                )

        fields = {
            vol.Required(CONF_NAME, default=values.get(CONF_NAME, self._pending_name)): str,
            vol.Required(
                CONF_ZONE_1_NAME, default=values.get(CONF_ZONE_1_NAME, DEFAULT_ZONE_1_NAME)
            ): str,
            vol.Required(
                CONF_ZONE_2_NAME, default=values.get(CONF_ZONE_2_NAME, DEFAULT_ZONE_2_NAME)
            ): str,
        }
        fields[vol.Optional(CONF_CONTROLLER_PASSWORD)] = PASSWORD_INPUT
        if self._manual_setup:
            fields[vol.Optional(CONF_SKIP_CONNECTION_TEST, default=False)] = bool
        return self.async_show_form(step_id="options", data_schema=vol.Schema(fields), errors=errors)


class BoogeyLightsOptionsFlow(config_entries.OptionsFlowWithReload):
    async def async_step_init(self, user_input=None):
        errors: dict[str, str] = {}
        options = dict(self.config_entry.options)
        if user_input is not None:
            password = user_input.get(CONF_CONTROLLER_PASSWORD)
            clear = user_input.get(CONF_CLEAR_CONTROLLER_PASSWORD)
            if password and clear:
                errors["base"] = "password_conflict"
            elif password and not re.fullmatch(CONTROLLER_PASSWORD_PATTERN, password):
                errors[CONF_CONTROLLER_PASSWORD] = "invalid_controller_password"
            else:
                options[CONF_WHITE_OUTPUTS] = user_input[CONF_WHITE_OUTPUTS]
                if clear:
                    options.pop(CONF_CONTROLLER_PASSWORD, None)
                elif password:
                    options[CONF_CONTROLLER_PASSWORD] = password
                return self.async_create_entry(data=options)

        fields = {
            vol.Required(
                CONF_WHITE_OUTPUTS,
                default=(user_input or options).get(CONF_WHITE_OUTPUTS, False),
            ): bool,
            vol.Optional(CONF_CONTROLLER_PASSWORD): PASSWORD_INPUT,
        }
        if options.get(CONF_CONTROLLER_PASSWORD):
            fields[vol.Optional(CONF_CLEAR_CONTROLLER_PASSWORD, default=False)] = bool
        return self.async_show_form(step_id="init", data_schema=vol.Schema(fields), errors=errors)
