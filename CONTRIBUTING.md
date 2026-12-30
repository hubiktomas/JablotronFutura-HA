# Contributing to Jablotron Futura for Home Assistant

Contributions, bug reports, and improvements for the Home Assistant integration (`custom_components/jablotron_futura/`) are welcome!

## Local Development

The test suite runs standalone with Python 3.12+ (no Home Assistant installation required):

```bash
python -m unittest discover -s tests -v
```

Run linting with [Ruff](https://docs.astral.sh/ruff/):

```bash
pip install ruff
ruff check custom_components tests
```

## Guidelines

- Keep `requirements: []` in `manifest.json` (zero-dependency pure-Python `asyncio` Modbus client) so the integration never breaks across Home Assistant Core `pymodbus` upgrades.
- Follow Jablotron Futura **FU_DOC_TCP_CS40 (v4.00)** and **UTI-INV-485 Modbus (v1.13)** protocol rules: never split composite registers (`uint32`, `uint16[3]`) across separate reads, always use FC 16 for multi-register writes, read UTI-INV-485 config HR 16..31 only as an atomic 16-register block, and respect Futura's 1-socket limit.
- Do not commit personal IPs, access codes, diagnostics, or house-specific YAML — keep everything in this repository universal.
- Keep `strings.json`, `translations/en.json`, and `translations/cs.json` in sync and Hassfest-valid.
- Add or update unit tests in `tests/` for every bug fix or new feature.
