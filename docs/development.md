# Development and validation

See the [current guide](../README.md) for behavior and the [hardware validation guide](stabilization-validation.md) for supervised controller tests.

## Offline regression tests

Run from the repository root with Python 3.11 or later. These tests use minimal Home Assistant/Bluetooth stubs and simulated state; they do not connect to a controller.

```sh
python3 -m venv .venv
. .venv/bin/activate
python -m pip install Jinja2 PyYAML
python -m unittest discover -s tests -p 'test_*.py'
```

The suite covers command framing and acknowledgments, connection reuse and refresh, setup connection checks, shared RGB state, bounded failures and cancellation, and the shutdown package's simulated outcomes.

## Home Assistant runtime check

Use a separate environment with a Python version supported by the pinned Home Assistant release:

```sh
python3 -m venv .venv-ha
. .venv-ha/bin/activate
python -m pip install -r tests/requirements-ha.txt
python tests/ha_runtime_check.py
```

The requirements currently pin Home Assistant **2026.9.4**. This is a test environment, not a declaration of the minimum supported Home Assistant version.

The runtime check validates the example recovery package against the real Home Assistant script schema and executes simulated recovery scenarios. It does not validate controller radio behavior or the entire integration on every Home Assistant version. Keep it separate from the stub-based unit-test process.

## Hardware acceptance

Use [the supervised test procedure](stabilization-validation.md) after changes affecting controller behavior. Record the integration and Home Assistant versions, controller model, Bluetooth adapter/proxy setup, reconnect failures, and observed shutdown result. Automated success alone does not establish Bluetooth reliability or physical darkness.
