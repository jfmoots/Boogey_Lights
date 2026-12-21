# Release history

The latest published release is **v1.1.10**, matching `custom_components/boogey_lights/manifest.json`.

For current installation, controls, connection timing, and state semantics, use the [README](README.md). These notes describe each release at the time it was written; later releases supersede earlier behavior and timing. In particular, current controller acknowledgments confirm command acceptance, not measured light output.

| Version | Changes |
| --- | --- |
| [v1.1.10](RELEASE_NOTES_v1.1.10.md) | Optional four-digit controller password in setup and options. |
| [v1.1.9](RELEASE_NOTES_v1.1.9.md) | GEN2 setup validation and fresh-advertisement reconnects. |
| [v1.1.8](RELEASE_NOTES_v1.1.8.md) | RGB acknowledgments, effect speed, custom rotation, and optional white controls. |
| [v1.1.7](RELEASE_NOTES_v1.1.7.md) | Power/zone acknowledgments, native All OFF, and fewer warm-ON writes. |
| [v1.1.6](RELEASE_NOTES_v1.1.6.md) | 45-second cold-command budget and 50-second operation deadline; includes unreleased 1.1.5 work. |
| [v1.1.5](RELEASE_NOTES_v1.1.5.md) | Failure containment, confirmation diagnostics, and optional shutdown recovery; shipped with 1.1.6. |
| [v1.1.4](RELEASE_NOTES_v1.1.4.md) | Three-minute connection-age refresh and serialized zone startup. |
| [v1.1.3](RELEASE_NOTES_v1.1.3.md) | Five-minute idle release and bounded advertisement recovery. |
| [v1.1.2](RELEASE_NOTES_v1.1.2.md) | Initial idle-release policy (later extended in 1.1.3). |
| [v1.1.1](RELEASE_NOTES_v1.1.1.md) | Controller pacing and All entity semantics. |
| [v1.1.0](RELEASE_NOTES_v1.1.0.md) | Shared commanded state and serialized controller operations. |
| [v1.0.0](RELEASE_NOTES_v1.0.0.md) | Initial GEN2 RGB integration and HomeKit Bridge support. |

Published downloads and release metadata are available on [GitHub Releases](https://github.com/jfmoots/Boogey_Lights/releases). Version 1.1.5's changes were first published with v1.1.6.
