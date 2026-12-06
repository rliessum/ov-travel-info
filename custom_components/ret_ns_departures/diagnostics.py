"""Diagnostics support for RET & NS Departures."""
from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from homeassistant.components.diagnostics import REDACTED, async_redact_data
from homeassistant.core import HomeAssistant

from .const import CONF_NS_API_KEY
from .coordinator import RETNSConfigEntry

TO_REDACT = {CONF_NS_API_KEY}


def _format_exception(
    exc: BaseException | None, secrets: Iterable[Any]
) -> str | None:
    """Format an exception without repr() request headers and scrub secret values."""
    if exc is None:
        return None
    message = str(exc)
    text = f"{type(exc).__name__}: {message}" if message else type(exc).__name__
    for secret in secrets:
        if isinstance(secret, str) and secret:
            text = text.replace(secret, REDACTED)
    return text


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: RETNSConfigEntry  # pylint: disable=unused-argument
) -> dict[str, Any]:
    """Return diagnostics for a config entry, without the API key or image."""
    coordinator = entry.runtime_data
    data = dict(coordinator.data or {})
    image = data.pop("train_image", None)
    secrets = [
        source.get(key)
        for source in (entry.data, entry.options)
        for key in TO_REDACT
    ]

    return {
        "entry": {
            "data": async_redact_data(dict(entry.data), TO_REDACT),
            "options": async_redact_data(dict(entry.options), TO_REDACT),
        },
        "coordinator": {
            "last_update_success": coordinator.last_update_success,
            "last_exception": _format_exception(coordinator.last_exception, secrets),
            "update_interval": str(coordinator.update_interval),
            "train_image_bytes": len(image) if image else 0,
            "data": data,
        },
    }
