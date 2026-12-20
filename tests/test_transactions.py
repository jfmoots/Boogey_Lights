from __future__ import annotations

import asyncio
import sys
import time
import types
import unittest
from unittest.mock import AsyncMock, patch


# The packet/transaction layer has very small HA and BLE import surfaces. Stub
# those optional runtime modules so these tests run in an ordinary Python env.
bleak = types.ModuleType("bleak")
bleak.BleakClient = object
sys.modules.setdefault("bleak", bleak)
bleak_exc = types.ModuleType("bleak.exc")
bleak_exc.BleakError = type("BleakError", (Exception,), {})
sys.modules.setdefault("bleak.exc", bleak_exc)
ha_exceptions = types.ModuleType("homeassistant.exceptions")
ha_exceptions.HomeAssistantError = type("HomeAssistantError", (Exception,), {})
ha_exceptions.ServiceValidationError = type("ServiceValidationError", (Exception,), {})
sys.modules.setdefault("homeassistant.exceptions", ha_exceptions)

retry = types.ModuleType("bleak_retry_connector")
retry.establish_connection = None
sys.modules.setdefault("bleak_retry_connector", retry)

homeassistant = types.ModuleType("homeassistant")
components = types.ModuleType("homeassistant.components")
bluetooth = types.ModuleType("homeassistant.components.bluetooth")
core = types.ModuleType("homeassistant.core")
core.HomeAssistant = object
config_entries = types.ModuleType("homeassistant.config_entries")
config_entries.ConfigEntry = object
ha_const = types.ModuleType("homeassistant.const")
ha_const.CONF_NAME = "name"
helpers = types.ModuleType("homeassistant.helpers")
entity_platform = types.ModuleType("homeassistant.helpers.entity_platform")
entity_platform.AddEntitiesCallback = object
restore_state = types.ModuleType("homeassistant.helpers.restore_state")
restore_state.RestoreEntity = type("RestoreEntity", (), {})
light_component = types.ModuleType("homeassistant.components.light")
light_component.ATTR_BRIGHTNESS = "brightness"
light_component.ATTR_EFFECT = "effect"
light_component.ATTR_RGB_COLOR = "rgb_color"
light_component.ColorMode = types.SimpleNamespace(RGB="rgb")
light_component.LightEntity = type("LightEntity", (), {})
light_component.LightEntityFeature = types.SimpleNamespace(EFFECT=1)
bluetooth.async_last_service_info = lambda *args, **kwargs: None
bluetooth.async_ble_device_from_address = lambda *args, **kwargs: None
bluetooth.async_clear_advertisement_history = lambda *args, **kwargs: None
bluetooth.async_process_advertisements = None
bluetooth.BluetoothScanningMode = types.SimpleNamespace(ACTIVE="active")
components.bluetooth = bluetooth
sys.modules.setdefault("homeassistant", homeassistant)
sys.modules.setdefault("homeassistant.components", components)
sys.modules.setdefault("homeassistant.components.bluetooth", bluetooth)
sys.modules.setdefault("homeassistant.components.light", light_component)
sys.modules.setdefault("homeassistant.core", core)
sys.modules.setdefault("homeassistant.config_entries", config_entries)
sys.modules.setdefault("homeassistant.const", ha_const)
sys.modules.setdefault("homeassistant.helpers", helpers)
sys.modules.setdefault("homeassistant.helpers.entity_platform", entity_platform)
sys.modules.setdefault("homeassistant.helpers.restore_state", restore_state)

from custom_components.boogey_lights import boogey  # noqa: E402
from custom_components.boogey_lights.boogey import BoogeyClient  # noqa: E402
from custom_components.boogey_lights.const import CHANNEL_1, CHANNEL_2, HEADER, NOTIFY_UUID, TAIL, WRITE_UUID  # noqa: E402
from custom_components.boogey_lights.light import BoogeyCoordinator, BoogeyLight  # noqa: E402


class _FakeHass:
    @property
    def loop(self):
        return asyncio.get_running_loop()


class _FakeBleakClient:
    def __init__(self) -> None:
        self.is_connected = True
        self.disconnect_calls = 0
        self.notifications = None
        self.writes: list[bytes] = []
        self.results: list[int | None] = []
        self.rgb_results: list[int | None] = []
        self.password_results: list[int | None] = []
        self._split_command: int | None = None
        characteristics = {
            boogey.WRITE_UUID: types.SimpleNamespace(properties=["write"]),
            boogey.NOTIFY_UUID: types.SimpleNamespace(properties=["notify"]),
        }
        service = types.SimpleNamespace(get_characteristic=characteristics.get)
        self.services = types.SimpleNamespace(get_service={boogey.SERVICE_UUID: service}.get)

    async def start_notify(self, uuid, callback) -> None:
        assert uuid == NOTIFY_UUID
        self.notifications = callback

    async def write_gatt_char(self, uuid, data, *, response) -> None:
        assert uuid == WRITE_UUID and response
        self.writes.append(data)
        await asyncio.sleep(0)
        if self._split_command is not None:
            cmd = self._split_command
            self._split_command = None
            outcomes = self.rgb_results if cmd == boogey.CMD_RGB else self.password_results
        elif data.startswith(HEADER) and data[5] in (boogey.CMD_RGB, boogey.CMD_PASSWORD):
            self._split_command = data[5]
            return
        elif data.startswith(HEADER) and data[5] == boogey.CMD_SYSTEM:
            cmd = boogey.CMD_SYSTEM
            outcomes = self.results
        else:
            return
        result = outcomes.pop(0) if outcomes else 1
        if result is not None:
            reply = HEADER + bytes([1, cmd]) + result.to_bytes(2, "big") + TAIL
            self.notifications(None, bytearray(reply[:5]))
            self.notifications(None, bytearray(reply[5:]))

    async def disconnect(self) -> None:
        self.disconnect_calls += 1
        self.is_connected = False


class _RecordingTransactionClient:
    def __init__(self) -> None:
        self.calls: list[dict] = []
        self.first_started = asyncio.Event()
        self.release_first = asyncio.Event()

    async def turn_on_transaction(self, **kwargs) -> None:
        self.calls.append(kwargs)
        if len(self.calls) == 1:
            self.first_started.set()
            await self.release_first.wait()


class TransactionTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.original_delay = boogey.INTER_PACKET_DELAY_SECONDS
        boogey.INTER_PACKET_DELAY_SECONDS = 0
        self.client = BoogeyClient(_FakeHass(), "test-controller")
        self.link = _FakeBleakClient()
        self.client._client = self.link
        self.client._connected_monotonic = time.monotonic()
        await self.link.start_notify(
            NOTIFY_UUID, lambda _, data: self.client._receive_notification(data)
        )

    async def asyncTearDown(self) -> None:
        boogey.INTER_PACKET_DELAY_SECONDS = self.original_delay
        await self.client.async_close()

    def system_actions(self) -> list[int]:
        return [
            data[7] for data in self.link.writes
            if data.startswith(HEADER) and data[5] == boogey.CMD_SYSTEM
        ]

    async def test_all_on_uses_native_all_commands(self) -> None:
        await self.client.turn_on_transaction(channel=0, red=1, green=2, blue=3, brightness=4)
        self.assertEqual(self.system_actions(), [0x11, 0x41])
        self.assertEqual([len(data) for data in self.link.writes], [19, 19, 20, 8])

    async def test_all_off_uses_one_acknowledged_native_action(self) -> None:
        await self.client.turn_off_transaction(channel=0)
        self.assertEqual(self.system_actions(), [0x40])

    async def test_all_off_falls_back_when_controller_rejects_native_action(self) -> None:
        self.link.results = [0, 1]
        await self.client.turn_off_transaction(channel=0)
        self.assertEqual(self.system_actions(), [0x40, 0x10])

    async def test_warm_on_uses_one_command_for_unchanged_settings(self) -> None:
        settings = dict(channel=1, red=1, green=2, blue=3, brightness=4)
        await self.client.turn_on_transaction(**settings)
        self.link.writes.clear()
        await self.client.turn_on_transaction(**settings)
        self.assertEqual(self.system_actions(), [0x21])
        self.assertEqual(len(self.link.writes), 1)

    async def test_operations_do_not_interleave(self) -> None:
        on = asyncio.create_task(
            self.client.turn_on_transaction(
                channel=2, red=1, green=2, blue=3, brightness=4, zone_2_on=True
            )
        )
        await asyncio.sleep(0)
        off = asyncio.create_task(self.client.turn_off_transaction(channel=2))
        await asyncio.gather(on, off)
        self.assertEqual(self.system_actions(), [0x11, 0x20, 0x31, 0x30])
        self.assertEqual([len(data) for data in self.link.writes], [19, 19, 19, 20, 8, 19])

    async def test_rgb_update_splits_one_frame_and_waits_for_rgb_ack(self) -> None:
        settings = dict(channel=1, red=255, green=0, blue=0, brightness=255)
        await self.client.update_rgb_transaction(**settings)
        self.assertEqual([len(data) for data in self.link.writes], [20, 8])
        self.assertEqual(b"".join(self.link.writes), boogey.rgb_packet(**settings))

    async def test_rgb_does_not_accept_unrelated_system_ack(self) -> None:
        self.link.rgb_results = [None]
        task = asyncio.create_task(self.client.update_rgb_transaction(
            channel=1, red=1, green=2, blue=3, brightness=4,
        ))
        async with asyncio.timeout(1):
            while len(self.link.writes) < 2:
                await asyncio.sleep(0)
        self.client._receive_notification(
            bytearray(HEADER + bytes([1, boogey.CMD_SYSTEM, 0, 1]) + TAIL)
        )
        await asyncio.sleep(0)
        self.assertFalse(task.done())
        self.client._receive_notification(
            bytearray(HEADER + bytes([1, boogey.CMD_RGB, 0, 1]) + TAIL)
        )
        await task

    async def test_rgb_rejection_does_not_mark_packet_as_delivered(self) -> None:
        self.link.rgb_results = [0]
        with self.assertRaisesRegex(boogey.BoogeyCommandRejected, "RGB ch=1"):
            await self.client.update_rgb_transaction(
                channel=1, red=1, green=2, blue=3, brightness=4,
            )
        self.assertEqual(self.client._rgb_packets, {})

    async def test_rotation_serializes_custom_palette_and_speed(self) -> None:
        await self.client.update_rgb_transaction(
            channel=2, red=0, green=0, blue=0, brightness=55, effect=8, speed=4,
            rotation_colors=((255, 0, 0), (255, 255, 255), (0, 100, 25)),
        )
        packet = b"".join(self.link.writes)
        self.assertEqual(
            packet[7:21], bytes([2, 8, 3, 4, 55, 255, 0, 0, 255, 255, 255, 0, 100, 25])
        )

    async def test_white_output_and_normal_off_use_dedicated_actions_when_enabled(self) -> None:
        self.client.white_outputs = True
        self.client._master_power = True
        await self.client.set_white_output(
            channel=1, enabled=True, brightness=50, mix=5, zone_1_on=False, zone_2_on=False,
        )
        self.assertEqual(self.link.writes[0][5:12], bytes([2, 5, 1, 1, 5, 50, 0]))
        await self.client.turn_off_transaction(channel=1)
        self.assertEqual(self.system_actions(), [0x51, 0x20, 0x50])


class CoordinatorTests(unittest.IsolatedAsyncioTestCase):
    async def test_parallel_zone_start_uses_updated_other_zone_state(self) -> None:
        client = _RecordingTransactionClient()
        coordinator = BoogeyCoordinator(client)

        passenger = asyncio.create_task(coordinator.async_turn_on(CHANNEL_1))
        await client.first_started.wait()
        driver = asyncio.create_task(coordinator.async_turn_on(CHANNEL_2))
        await asyncio.sleep(0)

        self.assertEqual(len(client.calls), 1)
        client.release_first.set()
        await asyncio.gather(passenger, driver)

        self.assertFalse(client.calls[0]["zone_2_on"])
        self.assertTrue(client.calls[1]["zone_1_on"])
        self.assertTrue(client.calls[1]["zone_2_on"])


class ColorControlTests(unittest.IsolatedAsyncioTestCase):
    async def test_set_all_speeds_preserves_each_zones_color(self) -> None:
        calls = []

        async def update(**kwargs):
            calls.append(kwargs)

        coordinator = BoogeyCoordinator(types.SimpleNamespace(update_rgb_transaction=update))
        all_zones = BoogeyLight(coordinator, "test", "All", 0, "all")
        for channel in (CHANNEL_1, CHANNEL_2):
            BoogeyLight(coordinator, "test", f"Zone {channel}", channel, str(channel))
            coordinator.states[channel].is_on = True
            coordinator.command_confirmed[channel] = True
        coordinator.states[CHANNEL_1].red = 10
        coordinator.states[CHANNEL_2].red = 20

        await all_zones.async_set_effect_speed(speed=6)

        self.assertEqual([(call["channel"], call["red"], call["speed"]) for call in calls],
                         [(CHANNEL_1, 10, 6), (CHANNEL_2, 20, 6)])

    async def test_speed_on_off_zone_only_saves_settings(self) -> None:
        coordinator = BoogeyCoordinator(types.SimpleNamespace())
        light = BoogeyLight(coordinator, "test", "Passenger", CHANNEL_1, "passenger")
        await light.async_set_effect_speed(speed=7)
        self.assertFalse(light.is_on)
        self.assertEqual(light.extra_state_attributes["effect_speed"], 7)

    async def test_steady_color_exits_rotation(self) -> None:
        calls = []

        async def send(**kwargs):
            calls.append(kwargs)

        coordinator = BoogeyCoordinator(types.SimpleNamespace(
            turn_on_transaction=send, update_rgb_transaction=send,
        ))
        light = BoogeyLight(coordinator, "test", "Passenger", CHANNEL_1, "passenger")
        await light.async_set_color_rotation(
            colors=[[255, 0, 0], [255, 255, 255]], mode="Custom Color Rolling", speed=4,
        )
        self.assertEqual(light.extra_state_attributes["rotation_colors"],
                         ((255, 0, 0), (255, 255, 255)))
        await light.async_turn_on(effect="Steady", rgb_color=[5, 10, 20])
        self.assertEqual(light.rgb_color, (5, 10, 20))
        self.assertEqual(calls[-1]["rotation_colors"], ())
        self.assertEqual(calls[-1]["effect"], 1)


class IdleDisconnectTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.original_idle_seconds = boogey.IDLE_DISCONNECT_SECONDS
        self.client = BoogeyClient(_FakeHass(), "test-controller")

    async def asyncTearDown(self) -> None:
        boogey.IDLE_DISCONNECT_SECONDS = self.original_idle_seconds
        await self.client.async_close()

    async def test_idle_connection_is_released(self) -> None:
        boogey.IDLE_DISCONNECT_SECONDS = 0
        bleak_client = _FakeBleakClient()
        self.client._client = bleak_client
        self.client._last_write_monotonic = time.monotonic()

        self.client._schedule_idle_disconnect()
        await self.client._idle_disconnect_task

        self.assertIsNone(self.client._client)
        self.assertEqual(bleak_client.disconnect_calls, 1)

    async def test_rescheduling_replaces_idle_timer(self) -> None:
        boogey.IDLE_DISCONNECT_SECONDS = 60

        self.client._schedule_idle_disconnect()
        first_task = self.client._idle_disconnect_task
        self.client._schedule_idle_disconnect()
        second_task = self.client._idle_disconnect_task
        await asyncio.sleep(0)

        self.assertIsNot(first_task, second_task)
        self.assertTrue(first_task.cancelled())
        self.assertFalse(second_task.done())


class ConnectionAgeTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.original_max_age = boogey.MAX_CONNECTION_AGE_SECONDS
        self.original_establish_connection = boogey.establish_connection
        self.client = BoogeyClient(_FakeHass(), "test-controller")

    async def asyncTearDown(self) -> None:
        boogey.MAX_CONNECTION_AGE_SECONDS = self.original_max_age
        boogey.establish_connection = self.original_establish_connection
        await self.client.async_close()

    async def test_connection_is_reused_before_maximum_age(self) -> None:
        existing = _FakeBleakClient()
        self.client._client = existing
        self.client._connected_monotonic = time.monotonic()

        connected = await self.client._ensure_connected()

        self.assertIs(connected, existing)
        self.assertEqual(existing.disconnect_calls, 0)

    async def test_connection_is_refreshed_after_maximum_age(self) -> None:
        boogey.MAX_CONNECTION_AGE_SECONDS = 60
        existing = _FakeBleakClient()
        replacement = _FakeBleakClient()
        self.client._client = existing
        self.client._connected_monotonic = time.monotonic() - 61

        async def get_device(deadline: float):
            self.assertIsNotNone(self.client._discover_after)
            return object(), "proxy", -60

        async def connect(*args, **kwargs):
            return replacement

        self.client._get_ble_device = get_device
        boogey.establish_connection = connect

        connected = await self.client._ensure_connected()

        self.assertIs(connected, replacement)
        self.assertEqual(existing.disconnect_calls, 1)
        self.assertGreater(self.client._connected_monotonic, 0)


class ColdConnectTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.client = BoogeyClient(_FakeHass(), "test-controller")
        self.addAsyncCleanup(self.client.async_close)

    async def test_reconnect_ignores_cached_and_replayed_advertisements(self) -> None:
        timestamp = time.monotonic()
        stale = types.SimpleNamespace(time=timestamp - 1, device=object(), source="local", rssi=-80)
        fresh = types.SimpleNamespace(time=timestamp + 1, device=object(), source="proxy", rssi=-60)
        self.client._discover_after = timestamp

        async def process(hass, callback, matcher, mode, timeout):
            self.assertFalse(callback(stale))
            self.assertTrue(callback(fresh))
            self.assertEqual(matcher, {"address": "test-controller", "connectable": True})
            return fresh

        with (
            patch.object(bluetooth, "async_last_service_info", return_value=stale),
            patch.object(bluetooth, "async_process_advertisements", process),
            patch.object(bluetooth, "async_clear_advertisement_history") as clear,
        ):
            result = await self.client._get_ble_device(timestamp + 5)
        self.assertEqual(result, (fresh.device, "proxy", -60))
        clear.assert_called_once_with(self.client.hass, self.client.address)

    async def test_reconnect_can_use_advertisement_seen_after_disconnect(self) -> None:
        stamp = time.monotonic()
        self.client._discover_after = stamp - 1
        info = types.SimpleNamespace(time=stamp, device=object(), source="proxy", rssi=-50)
        with patch.object(bluetooth, "async_last_service_info", return_value=info):
            device, source, rssi = await self.client._get_ble_device(stamp + 1)
        self.assertEqual((device, source, rssi), (info.device, "proxy", -50))

    async def test_discovery_wait_has_a_deadline(self) -> None:
        with self.assertRaisesRegex(boogey.BoogeyConnectionError, "did not advertise"):
            await self.client._get_ble_device(time.monotonic())

    async def test_test_connection_subscribes_and_disconnects_without_writes(self) -> None:
        link = _FakeBleakClient()
        with (
            patch.object(bluetooth, "async_ble_device_from_address", return_value=object()),
            patch.object(boogey, "establish_connection", return_value=link, new_callable=AsyncMock),
        ):
            await self.client.async_test_connection()
        self.assertIsNotNone(link.notifications)
        self.assertEqual(link.writes, [])
        self.assertEqual(link.disconnect_calls, 1)

    async def test_test_connection_rejects_wrong_device_and_disconnects(self) -> None:
        link = _FakeBleakClient()
        link.services = types.SimpleNamespace(get_service=lambda uuid: None)
        with (
            patch.object(bluetooth, "async_ble_device_from_address", return_value=object()),
            patch.object(boogey, "establish_connection", return_value=link, new_callable=AsyncMock),
        ):
            with self.assertRaises(boogey.BoogeyConnectionError) as raised:
                await self.client.async_test_connection()
        self.assertEqual(raised.exception.stage, "characteristics")
        self.assertEqual(link.disconnect_calls, 1)


class PasswordTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.client = BoogeyClient(_FakeHass(), "test-controller", password="5678")
        self.addAsyncCleanup(self.client.async_close)
        self.link = _FakeBleakClient()

    async def test_setup_authenticates_without_sending_a_light_command_or_logging_password(self):
        with (
            patch.object(bluetooth, "async_ble_device_from_address", return_value=object()),
            patch.object(boogey, "establish_connection", new=AsyncMock(return_value=self.link)),
            self.assertLogs(boogey.__name__, level="DEBUG") as logs,
        ):
            await self.client.async_test_connection()
        self.assertEqual([len(chunk) for chunk in self.link.writes], [20, 2])
        self.assertEqual(self.link.writes[0][5], boogey.CMD_PASSWORD)
        self.assertEqual(self.link.writes[0][7:15], bytes(4) + b"5678")
        self.assertEqual(self.link.disconnect_calls, 1)
        self.assertNotIn("5678", "\n".join(logs.output))
        self.assertNotIn("35 36 37 38", "\n".join(logs.output))

    async def test_rejected_password_blocks_commands_and_subsequent_attempts(self):
        self.link.password_results = [0]
        with (
            patch.object(bluetooth, "async_ble_device_from_address", return_value=object()),
            patch.object(boogey, "establish_connection", new=AsyncMock(return_value=self.link)) as connect,
        ):
            for _ in range(2):
                with self.assertRaises(boogey.BoogeyConnectionError) as caught:
                    await self.client.turn_off_transaction(channel=1)
                self.assertEqual(caught.exception.stage, "password_rejected")
        connect.assert_awaited_once()
        self.assertEqual([len(chunk) for chunk in self.link.writes], [20, 2])
        self.assertEqual(self.link.writes[0][5], boogey.CMD_PASSWORD)
        self.assertEqual(self.link.disconnect_calls, 1)

    async def test_password_transport_errors_do_not_leak_backend_write_details(self):
        with (
            patch.object(bluetooth, "async_ble_device_from_address", return_value=object()),
            patch.object(boogey, "establish_connection", new=AsyncMock(return_value=self.link)),
            patch.object(self.link, "write_gatt_char", side_effect=OSError("failed to send 5678")),
        ):
            with self.assertRaises(boogey.BoogeyConnectionError) as caught:
                await self.client.async_test_connection()
        self.assertEqual(caught.exception.stage, "password_unconfirmed")
        self.assertNotIn("5678", str(caught.exception))
        self.assertTrue(caught.exception.__suppress_context__)


if __name__ == "__main__":
    unittest.main()
