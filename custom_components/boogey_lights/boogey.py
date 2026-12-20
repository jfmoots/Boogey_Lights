from __future__ import annotations

import asyncio
import contextlib
import logging
import re
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass

from bleak import BleakClient
from bleak.exc import BleakError
from bleak_retry_connector import establish_connection
from homeassistant.components import bluetooth
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError

from .const import (
    CMD_PASSWORD, CMD_RGB, CMD_SYSTEM, CMD_WHITE, CONTROLLER_PASSWORD_PATTERN,
    HEADER, NOTIFY_UUID, SERVICE_UUID, TAIL, WRITE_UUID,
)

_LOGGER = logging.getLogger(__name__)

# Keep the session warm long enough for a scheduled preflight and the command
# burst that follows, then release it. This is still intentionally finite: the
# GEN2 controller can wedge when a BLE session is held indefinitely.
# The GEN2 controller can stop accepting new BLE sessions after a connection is
# held indefinitely, and recovering it requires a controller power cycle.
IDLE_DISCONNECT_SECONDS = 300.0
# Traffic during an active effect continually resets the idle timer. Cap the
# total lifetime of a connection as well so a busy show cannot keep one BLE
# session alive long enough for the GEN2 controller to wedge.
MAX_CONNECTION_AGE_SECONDS = 180.0
# A controller that has been idle may not be present in Home Assistant's latest
# connectable-device cache at the instant a command arrives. Wait for a fresh
# advertisement, but put one deadline around discovery, connect, retries, and
# the GATT write so callers never hang indefinitely.
# Slow BLE handshakes can take about 30 seconds. Leave room for discovery
# and the first write, plus time to finish the multi-packet operation.
COLD_CONNECT_TIMEOUT_SECONDS = 45.0
OPERATION_TIMEOUT_SECONDS = 50.0
DISCONNECT_TIMEOUT_SECONDS = 5.0
WRITE_ATTEMPTS = 3
GATT_CHUNK_SIZE = 20
ACK_TIMEOUT_SECONDS = 5.0
ACK_FRAME_SIZE = 10
# A successful GATT write only means the BLE packet was delivered. The GEN2
# controller needs a short processing gap before the next system/RGB command.
INTER_PACKET_DELAY_SECONDS = 0.25


def _clamp_byte(value: int) -> int:
    return max(0, min(255, int(value)))


def hexstr(data: bytes) -> str:
    return " ".join(f"{b:02X}" for b in data)


def build_packet(cmd: int, payload: bytes) -> bytes:
    """Build a Boogey Lights GEN2 BLE packet."""
    pkt = bytearray()
    pkt += HEADER
    pkt += bytes([0x01, cmd & 0xFF, len(payload) & 0xFF])
    pkt += payload
    pkt += bytes.fromhex("00 00 00 00")

    bcc = 0
    for byte in pkt:
        bcc ^= byte

    pkt += bytes([bcc])
    pkt += TAIL
    return bytes(pkt)


def system_packet(action: int) -> bytes:
    """Build a Boogey system/action packet.

    Confirmed actions:
      0x10 = controller power off / app grey-screen state
      0x11 = controller power on / restore
      0x20 = zone 1 RGB off
      0x21 = zone 1 RGB on
      0x30 = zone 2 RGB off
      0x31 = zone 2 RGB on
      0x40 = all zones RGB off
      0x41 = all zones RGB on
    """
    return build_packet(CMD_SYSTEM, bytes([action & 0xFF, 0x00, 0x00, 0x00, 0x00]))


def power_packet(on: bool) -> bytes:
    return system_packet(0x11 if on else 0x10)


def rgb_enable_action(channel: int, on: bool) -> int:
    """Return the system action used to enable/disable RGB for a zone."""
    if channel == 0:
        return 0x41 if on else 0x40
    if channel == 1:
        return 0x21 if on else 0x20
    if channel == 2:
        return 0x31 if on else 0x30
    raise ValueError(f"Unsupported Boogey RGB channel: {channel}")


def rgb_enable_packet(channel: int, on: bool) -> bytes:
    return system_packet(rgb_enable_action(channel, on))


def rgb_packet(
    *,
    channel: int,
    red: int,
    green: int,
    blue: int,
    brightness: int,
    effect: int = 1,
    speed: int = 0,
    rotation_colors: tuple[tuple[int, int, int], ...] = (),
) -> bytes:
    colors = rotation_colors or ((red, green, blue),)
    padded = colors + ((0, 0, 0),) * (3 - len(colors))
    payload = bytes([
        channel, effect, len(colors), _clamp_byte(speed), _clamp_byte(brightness),
        *(_clamp_byte(component) for color in padded for component in color),
    ])
    return build_packet(CMD_RGB, payload)


def white_enable_action(channel: int, on: bool) -> int:
    return {0: 0x70, 1: 0x50, 2: 0x60}[channel] + int(on)


def white_packet(channel: int, brightness: int, mix: int) -> bytes:
    # The app uses mode 1 for steady white. Mix is the raw hardware scale.
    return build_packet(CMD_WHITE, bytes([channel, 1, mix, brightness, 0]))


@dataclass
class BoogeyState:
    is_on: bool = False
    red: int = 255
    green: int = 0
    blue: int = 0
    brightness: int = 255
    effect: int = 1
    speed: int = 0
    rotation_colors: tuple[tuple[int, int, int], ...] = ()


class BoogeyCommunicationError(HomeAssistantError):
    """An expected transport failure that HA scripts may safely handle."""


class BoogeyConnectionError(BoogeyCommunicationError):
    """Connection failure with a stage suitable for the setup form."""

    def __init__(self, stage: str, message: str) -> None:
        super().__init__(message)
        self.stage = stage


class BoogeyCommandRejected(BoogeyCommunicationError):
    """The controller returned an unsuccessful command result."""


class BoogeyClient:
    """Command client for Boogey Lights GEN2 controllers.

    A best-effort background connection during setup reduces HomeKit
    spinning/timeouts on the first command. The connection is released after
    a short idle period so the controller is not pinned to a stale BLE session.

    System and RGB commands complete on a controller notification.
    """

    def __init__(
        self, hass: HomeAssistant, address: str, *,
        white_outputs: bool = False, password: str | None = None,
    ) -> None:
        self.hass = hass
        self.address = address
        self.white_outputs = white_outputs
        self._password = password
        self._password_rejected = False
        self._lock = asyncio.Lock()
        self._client: BleakClient | None = None
        self._idle_disconnect_task: asyncio.Task | None = None
        self._startup_connect_task: asyncio.Task | None = None
        self._last_write_monotonic: float = 0.0
        self._connected_monotonic: float = 0.0
        self._needs_disconnect = False
        self._discover_after: float | None = None
        self._master_power: bool | None = None
        self._rgb_packets: dict[int, bytes] = {}
        self._notification_buffer = bytearray()
        self._reply: tuple[int, asyncio.Future[int]] | None = None

    def async_start(self) -> None:
        """Start a best-effort background BLE connection.

        Apple Home is much less patient than Home Assistant when a command has
        to wait for BLE discovery + connect. Keep the controller connected so
        the first HomeKit command is usually a write instead of a full connect.
        """
        if self._startup_connect_task is None or self._startup_connect_task.done():
            self._startup_connect_task = self.hass.loop.create_task(
                self._startup_connect_worker()
            )

    async def _startup_connect_worker(self) -> None:
        try:
            async with self._lock:
                try:
                    await self._ensure_connected()
                except (BoogeyCommunicationError, BleakError, OSError, TimeoutError):
                    await self._disconnect(reason="startup_failure")
                    raise
            _LOGGER.info("Boogey startup BLE connection ready for %s", self.address)
        except Exception as err:  # noqa: BLE001
            # Do not fail integration setup if the controller is temporarily out
            # of range. The next command will retry.
            _LOGGER.info(
                "Boogey startup BLE preconnect failed for %s: %s", self.address, err
            )

    async def async_close(self) -> None:
        """Disconnect and cancel background tasks."""
        if self._startup_connect_task is not None:
            self._startup_connect_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._startup_connect_task
            self._startup_connect_task = None
        if self._idle_disconnect_task is not None:
            self._idle_disconnect_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._idle_disconnect_task
            self._idle_disconnect_task = None
        await self._disconnect()

    async def async_test_connection(self) -> None:
        """Verify the controller is reachable without sending light commands."""
        try:
            await self._ensure_connected()
        except BaseException:
            with contextlib.suppress(BoogeyCommunicationError):
                await self.async_close()
            raise
        await self.async_close()

    async def _get_ble_device(self, deadline: float):
        """Resolve the route, waiting for a new advertisement when reconnecting."""
        fresh_after = self._discover_after
        info = bluetooth.async_last_service_info(self.hass, self.address, connectable=True)
        if info is not None and (fresh_after is None or info.time >= fresh_after):
            return info.device, info.source, info.rssi
        if fresh_after is None:
            device = bluetooth.async_ble_device_from_address(
                self.hass, self.address, connectable=True
            )
            if device is not None:
                return device, None, None

        _LOGGER.info("Boogey %s waiting for a %sconnectable advertisement",
                     self.address, "fresh " if fresh_after is not None else "")
        # Identical payloads are normally suppressed by HA's callback matcher.
        bluetooth.async_clear_advertisement_history(self.hass, self.address)
        try:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError
            info = await bluetooth.async_process_advertisements(
                self.hass,
                lambda info: fresh_after is None or info.time >= fresh_after,
                {"address": self.address, "connectable": True},
                bluetooth.BluetoothScanningMode.ACTIVE,
                remaining,
            )
        except TimeoutError as err:
            raise BoogeyConnectionError(
                "discovery", f"Boogey controller {self.address} did not advertise through "
                "a connectable Home Assistant Bluetooth adapter or proxy in time"
            ) from err
        return info.device, info.source, info.rssi

    def _on_disconnected(self, client: BleakClient) -> None:
        if self._client is client:
            self._discover_after = time.monotonic()

    async def _ensure_connected(self, deadline: float | None = None) -> BleakClient:
        if self._password_rejected:
            raise BoogeyConnectionError(
                "password_rejected", "The controller rejected the saved password. Update it in integration options."
            )
        if deadline is None:
            deadline = time.monotonic() + COLD_CONNECT_TIMEOUT_SECONDS
        if self._needs_disconnect:
            await self._disconnect(deadline, reason="uncertain_previous_operation")
        if self._client is not None:
            if not self._client.is_connected:
                if self._discover_after is None:
                    self._discover_after = time.monotonic()
            else:
                connection_age = time.monotonic() - self._connected_monotonic
                if connection_age < MAX_CONNECTION_AGE_SECONDS:
                    _LOGGER.debug(
                        "Boogey %s reusing existing BLE connection age=%.1fs",
                        self.address, connection_age,
                    )
                    return self._client
                await self._disconnect(deadline, reason="maximum_age")

        ble_device, source, rssi = await self._get_ble_device(deadline)
        _LOGGER.info("Boogey connect address=%s source=%s rssi=%s", self.address, source, rssi)
        start = time.monotonic()
        stage = "connect"
        try:
            async with asyncio.timeout_at(deadline):
                client = await establish_connection(
                    BleakClient, ble_device, self.address,
                    disconnected_callback=self._on_disconnected,
                    max_attempts=1,
                )
                self._client = client
                self._needs_disconnect = True
                self._reset_protocol_state()
                stage = "characteristics"
                service = client.services.get_service(SERVICE_UUID)
                write = service.get_characteristic(WRITE_UUID) if service else None
                notify = service.get_characteristic(NOTIFY_UUID) if service else None
                if (
                    write is None or "write" not in write.properties or notify is None
                    or not {"notify", "indicate"}.intersection(notify.properties)
                ):
                    raise BoogeyConnectionError(
                        stage, "The connected device does not expose the expected Boogey GEN2 characteristics"
                    )

                def receive_notification(_sender, data: bytearray) -> None:
                    if self._client is client:
                        self._receive_notification(data)

                stage = "notify"
                await client.start_notify(NOTIFY_UUID, receive_notification)
                if self._password:
                    stage = "password_unconfirmed"
                    await self._authenticate(client, deadline)
        except (TimeoutError, BleakError, OSError) as err:
            self._discover_after = time.monotonic()
            if stage == "password_unconfirmed":
                raise BoogeyConnectionError(stage, "Controller password was not confirmed") from None
            raise BoogeyConnectionError(
                stage, f"Boogey {stage} failed for {self.address} via {source}: {err}"
            ) from err
        self._discover_after = None
        self._needs_disconnect = False
        self._connected_monotonic = time.monotonic()
        self._schedule_idle_disconnect()
        _LOGGER.info(
            "Boogey connected address=%s elapsed=%.2fs",
            self.address,
            time.monotonic() - start,
        )
        return client

    async def _authenticate(self, client: BleakClient, deadline: float) -> None:
        password = self._password
        if password is None or not re.fullmatch(CONTROLLER_PASSWORD_PATTERN, password):
            self._password_rejected = True
            raise BoogeyConnectionError("password_rejected", "Enter the four-digit controller password")
        packet = build_packet(CMD_PASSWORD, bytes(4) + password.encode("ascii"))
        try:
            await self._send(client, "controller authentication", packet, deadline)
        except BoogeyCommandRejected:
            self._password_rejected = True
            raise BoogeyConnectionError(
                "password_rejected", "The controller rejected the saved password. Update it in integration options."
            ) from None
        except (BoogeyCommunicationError, BleakError, OSError, TimeoutError):
            raise BoogeyConnectionError(
                "password_unconfirmed", "Controller password was not confirmed"
            ) from None

    def _reset_protocol_state(self) -> None:
        self._master_power = None
        self._rgb_packets.clear()
        self._notification_buffer.clear()

    def _receive_notification(self, data: bytearray) -> None:
        buffer = self._notification_buffer
        buffer.extend(data)
        while len(buffer) >= len(HEADER):
            offset = buffer.find(HEADER)
            if offset < 0:
                del buffer[: -(len(HEADER) - 1)]
                return
            del buffer[:offset]
            if len(buffer) < ACK_FRAME_SIZE:
                return
            if buffer[4] != 1 or buffer[8:10] != TAIL:
                del buffer[0]
                continue
            command = buffer[5]
            result = int.from_bytes(buffer[6:8], "big")
            del buffer[:ACK_FRAME_SIZE]
            _LOGGER.debug("Boogey RX command=0x%02X result=%s", command, result)
            pending = self._reply
            if pending is not None:
                expected_command, reply = pending
                if command == expected_command and not reply.done():
                    reply.set_result(result)

    async def _disconnect(
        self, deadline: float | None = None, *, reason: str = "cleanup"
    ) -> None:
        client = self._client
        self._needs_disconnect = True
        self._reset_protocol_state()
        if client is not None and client.is_connected:
            self._discover_after = time.monotonic()
            try:
                remaining = DISCONNECT_TIMEOUT_SECONDS
                if deadline is not None:
                    remaining = min(remaining, max(0.0, deadline - time.monotonic()))
                _LOGGER.info(
                    "Boogey disconnect address=%s reason=%s", self.address, reason
                )
                async with asyncio.timeout(remaining):
                    await client.disconnect()
            except (TimeoutError, BleakError, OSError) as err:
                _LOGGER.warning(
                    "Boogey disconnect incomplete address=%s reason=%s error=%s",
                    self.address,
                    reason,
                    err,
                )
                raise BoogeyCommunicationError(
                    f"Boogey disconnect failed: {err}"
                ) from err
        self._client = None
        self._connected_monotonic = 0.0
        self._needs_disconnect = False

    def _schedule_idle_disconnect(self) -> None:
        if self._idle_disconnect_task is not None:
            self._idle_disconnect_task.cancel()
        self._idle_disconnect_task = self.hass.loop.create_task(
            self._idle_disconnect_worker()
        )

    async def _idle_disconnect_worker(self) -> None:
        try:
            await asyncio.sleep(IDLE_DISCONNECT_SECONDS)
            async with self._lock:
                idle_for = time.monotonic() - max(
                    self._last_write_monotonic, self._connected_monotonic
                )
                if idle_for >= IDLE_DISCONNECT_SECONDS:
                    await self._disconnect(reason="idle")
        except asyncio.CancelledError:
            raise
        except Exception as err:  # noqa: BLE001
            _LOGGER.debug(
                "Boogey %s idle disconnect worker failed: %s", self.address, err
            )

    async def _send(
        self, client: BleakClient, label: str, packet: bytes, deadline: float
    ) -> None:
        # A reply identifies the command family, so we serialize sends and
        # reconnect after a timeout before issuing another command.
        reply = None
        command = packet[5]
        if command in (CMD_SYSTEM, CMD_RGB, CMD_PASSWORD):
            reply = asyncio.get_running_loop().create_future()
            self._reply = (command, reply)
        if command != CMD_PASSWORD:
            _LOGGER.debug(
                "Boogey TX address=%s label=%s packet=%s", self.address, label, hexstr(packet)
            )
        try:
            async with asyncio.timeout_at(deadline):
                for offset in range(0, len(packet), GATT_CHUNK_SIZE):
                    await client.write_gatt_char(
                        WRITE_UUID, packet[offset : offset + GATT_CHUNK_SIZE], response=True
                    )
                if reply is not None:
                    async with asyncio.timeout(ACK_TIMEOUT_SECONDS):
                        result = await reply
                    if result != 1:
                        raise BoogeyCommandRejected(f"Boogey rejected {label} (result {result})")
                    _LOGGER.info("Boogey controller acknowledged %s for %s", label, self.address)
        except TimeoutError as err:
            raise BoogeyCommunicationError(
                f"Boogey timed out writing or acknowledging {label}"
            ) from err
        finally:
            self._reply = None
            if reply is not None:
                reply.cancel()

        self._last_write_monotonic = time.monotonic()
        self._schedule_idle_disconnect()

    async def _send_system(self, client: BleakClient, action: int, deadline: float) -> None:
        await self._send(client, f"system action 0x{action:02X}", system_packet(action), deadline)
        if action in (0x10, 0x11):
            self._master_power = action == 0x11

    async def _send_rgb(
        self, client: BleakClient, channel: int, packet: bytes, deadline: float
    ) -> None:
        await self._send(client, f"RGB ch={channel}", packet, deadline)
        if channel == 0:
            self._rgb_packets.clear()
        else:
            self._rgb_packets.pop(0, None)
        self._rgb_packets[channel] = packet

    async def _run_transaction(
        self, label: str, operation: Callable[[BleakClient, float], Awaitable[None]]
    ) -> None:
        loop = asyncio.get_running_loop()
        deadline = loop.time() + OPERATION_TIMEOUT_SECONDS
        try:
            async with asyncio.timeout_at(deadline):
                async with self._lock:
                    last_error: Exception | None = None
                    for attempt in range(1, WRITE_ATTEMPTS + 1):
                        try:
                            client = await self._ensure_connected(
                                min(deadline, loop.time() + COLD_CONNECT_TIMEOUT_SECONDS)
                            )
                            await operation(client, deadline)
                            return
                        except asyncio.CancelledError:
                            self._discover_after = time.monotonic()
                            self._needs_disconnect = True
                            raise
                        except BoogeyCommandRejected:
                            self._reset_protocol_state()
                            raise
                        except (BoogeyCommunicationError, BleakError, OSError, TimeoutError) as err:
                            if isinstance(err, BoogeyConnectionError) and err.stage in (
                                "discovery", "characteristics", "password_rejected", "password_unconfirmed"
                            ):
                                if self._needs_disconnect:
                                    with contextlib.suppress(BoogeyCommunicationError):
                                        await self._disconnect(deadline, reason=err.stage)
                                raise
                            last_error = err
                            self._discover_after = time.monotonic()
                            self._needs_disconnect = True
                            _LOGGER.warning(
                                "Boogey %s attempt %s failed: %s", label, attempt, err
                            )
                            if attempt == WRITE_ATTEMPTS or deadline <= loop.time():
                                break
                            await self._disconnect(deadline, reason="transaction_failure")
                            await asyncio.sleep(0.25 * attempt)
                    raise BoogeyCommunicationError(
                        f"Boogey {label} failed: {last_error}"
                    ) from last_error
        except TimeoutError as err:
            raise BoogeyCommunicationError(f"Boogey {label} timed out") from err

    async def set_power(self, on: bool) -> None:
        async def operation(client: BleakClient, deadline: float) -> None:
            await self._send_system(client, 0x11 if on else 0x10, deadline)

        await self._run_transaction("POWER_ON" if on else "POWER_OFF", operation)

    async def set_rgb_enabled(self, *, channel: int, on: bool) -> None:
        async def operation(client: BleakClient, deadline: float) -> None:
            await self._send_system(client, rgb_enable_action(channel, on), deadline)

        await self._run_transaction(f"RGB enable={on} ch={channel}", operation)

    async def set_rgb(
        self,
        *,
        channel: int,
        red: int,
        green: int,
        blue: int,
        brightness: int,
        effect: int = 1,
        speed: int = 0,
    ) -> None:
        await self.update_rgb_transaction(
            channel=channel, red=red, green=green, blue=blue,
            brightness=brightness, effect=effect, speed=speed,
        )

    async def turn_on_transaction(
        self,
        *,
        channel: int,
        red: int,
        green: int,
        blue: int,
        brightness: int,
        effect: int = 1,
        speed: int = 0,
        zone_1_on: bool = False,
        zone_2_on: bool = False,
        rotation_colors: tuple[tuple[int, int, int], ...] = (),
    ) -> None:
        packet = rgb_packet(
            channel=channel, red=red, green=green, blue=blue,
            brightness=brightness, effect=effect, speed=speed,
            rotation_colors=rotation_colors,
        )

        async def operation(client: BleakClient, deadline: float) -> None:
            if self._master_power is not True:
                # Wake restores stored enable bits. Reassert the sibling's
                # intended state so only the requested zones stay lit.
                await self._send_system(client, 0x11, deadline)
                await asyncio.sleep(INTER_PACKET_DELAY_SECONDS)
                if channel in (1, 2):
                    sibling = 2 if channel == 1 else 1
                    sibling_on = zone_2_on if sibling == 2 else zone_1_on
                    await self._send_system(
                        client, rgb_enable_action(sibling, sibling_on), deadline
                    )
                    await asyncio.sleep(INTER_PACKET_DELAY_SECONDS)
            await self._send_system(client, rgb_enable_action(channel, True), deadline)
            if self._rgb_packets.get(channel) != packet:
                await asyncio.sleep(INTER_PACKET_DELAY_SECONDS)
                await self._send_rgb(client, channel, packet, deadline)

        await self._run_transaction(f"TURN_ON ch={channel}", operation)

    async def update_rgb_transaction(
        self,
        *,
        channel: int,
        red: int,
        green: int,
        blue: int,
        brightness: int,
        effect: int = 1,
        speed: int = 0,
        rotation_colors: tuple[tuple[int, int, int], ...] = (),
    ) -> None:
        packet = rgb_packet(
            channel=channel, red=red, green=green, blue=blue,
            brightness=brightness, effect=effect, speed=speed,
            rotation_colors=rotation_colors,
        )

        async def operation(client: BleakClient, deadline: float) -> None:
            await self._send_rgb(client, channel, packet, deadline)

        await self._run_transaction(f"UPDATE_RGB ch={channel}", operation)

    async def turn_off_transaction(self, *, channel: int) -> None:
        async def operation(client: BleakClient, deadline: float) -> None:
            try:
                await self._send_system(client, rgb_enable_action(channel, False), deadline)
            except BoogeyCommandRejected:
                if channel != 0:
                    raise
                await self._send_system(client, 0x10, deadline)
                return
            if self.white_outputs:
                await self._send_system(client, white_enable_action(channel, False), deadline)

        await self._run_transaction(f"TURN_OFF ch={channel}", operation)

    async def set_white_output(
        self, *, channel: int, enabled: bool, brightness: int, mix: int,
        zone_1_on: bool, zone_2_on: bool,
    ) -> None:
        async def operation(client: BleakClient, deadline: float) -> None:
            if enabled:
                if self._master_power is not True:
                    await self._send_system(client, 0x11, deadline)
                    for zone, on in ((1, zone_1_on), (2, zone_2_on)):
                        await asyncio.sleep(INTER_PACKET_DELAY_SECONDS)
                        await self._send_system(client, rgb_enable_action(zone, on), deadline)
                    await asyncio.sleep(INTER_PACKET_DELAY_SECONDS)
                await self._send(
                    client, f"white ch={channel}", white_packet(channel, brightness, mix), deadline
                )
                await asyncio.sleep(INTER_PACKET_DELAY_SECONDS)
            await self._send_system(client, white_enable_action(channel, enabled), deadline)

        await self._run_transaction(f"WHITE ch={channel} enabled={enabled}", operation)
