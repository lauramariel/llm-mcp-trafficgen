"""Debug logging of complete HTTP requests and responses, for --verbose.

Secrets in headers are masked so the output is safe to share."""
from __future__ import annotations

import json
import logging
from typing import Any, Mapping

logger = logging.getLogger("trafficgen.wire")

_SECRET_MARKERS = ("authorization", "key", "token", "secret", "cookie")


def enabled() -> bool:
    return logger.isEnabledFor(logging.DEBUG)


def _mask(headers: Mapping[str, str]) -> dict[str, str]:
    return {k: ("***" if any(m in k.lower() for m in _SECRET_MARKERS) else v) for k, v in headers.items()}


def _pretty(text: str) -> str:
    try:
        return json.dumps(json.loads(text), indent=2, ensure_ascii=False)
    except (ValueError, TypeError):
        return text


def log_request(label: str, url: str, headers: Mapping[str, str], body: Any) -> None:
    if enabled():
        logger.debug(
            ">>> %s request POST %s\nheaders: %s\nbody:\n%s",
            label,
            url,
            json.dumps(_mask(headers)),
            json.dumps(body, indent=2, ensure_ascii=False),
        )


def log_response(label: str, status: int, headers: Mapping[str, str], text: str) -> None:
    if enabled():
        logger.debug(
            "<<< %s response HTTP %d\nheaders: %s\nbody:\n%s",
            label,
            status,
            json.dumps(_mask(dict(headers))),
            _pretty(text) if text else "(empty)",
        )
