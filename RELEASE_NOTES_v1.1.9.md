# Boogey Lights 1.1.9

- Validate new GEN2 setups by checking the expected Bluetooth characteristics and subscribing to notifications without changing the lights. Manual setup can skip this test for an offline controller.
- Wait for a fresh, connectable advertisement before reconnecting. Bluetooth logs identify the candidate adapter or proxy and distinguish discovery, connection, and notification failures.

Update from Home Assistant Marketplace, or HACS on older Home Assistant versions, then restart Home Assistant.
