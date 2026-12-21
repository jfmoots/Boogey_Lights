# Boogey Lights 1.1.7

> Historical release notes. Later versions may supersede this behavior. See the [current guide](README.md) and [release history](CHANGELOG.md).

- Wait for a GEN2 controller acknowledgment before reporting a successful power or zone command. Retry a missing acknowledgment on a fresh Bluetooth connection.
- Use the native All Zones OFF command. Fall back to master power off if the controller explicitly rejects it.
- Avoid re-sending master power or unchanged RGB settings during a warm ON. On wake, restore the other zone's intended state.
- Send RGB updates in 20-byte chunks, matching the GEN2 app. OFF supersedes queued updates for the affected zones.

An acknowledgment confirms command acceptance. The integration still estimates the physical light state from the commands it sends. RGB settings use Bluetooth write confirmation.

Update from Home Assistant Marketplace, or from HACS on older Home Assistant versions, then restart Home Assistant to load the update.
