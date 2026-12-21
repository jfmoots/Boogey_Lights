# Boogey Lights 1.1.10

> Historical release notes. Later versions may supersede this behavior. See the [current guide](README.md) and [release history](CHANGELOG.md).

- Add optional support for the four-digit password set in the Boogey Lights GEN2 app.
- Enter it during setup or under the integration's Configure options. Home Assistant signs in on each new connection before sending light commands. Rejected credentials are reported without logging the password.
- Leave the replacement field blank to keep a saved password, or use the forget option to remove it from Home Assistant.

A controller password is optional. This update does not change passwords on the controller itself. Update through Home Assistant Marketplace, or HACS on older Home Assistant versions, and restart Home Assistant.
