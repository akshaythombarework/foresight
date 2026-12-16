"""Overpass API endpoint selection and osmnx cache configuration."""

from __future__ import annotations

from typing import Callable, TypeVar

import osmnx as ox
import requests

from src.config import CACHE_DIR

T = TypeVar("T")

OVERPASS_ENDPOINTS: list[tuple[str, bool]] = [
    ("https://overpass-api.de/api", True),
    ("https://ovp.dresel.systems/api-as", False),
]


def _endpoint_healthy(base_url: str, timeout: int = 10) -> bool:
    """Check whether an Overpass endpoint answers a tiny JSON query."""
    query = "[out:json][timeout:10];node(20.285,85.838,20.294,85.8476);out 1;"
    headers = dict(requests.utils.default_headers())
    headers["User-Agent"] = "ForeSight-Roads/0.1"
    try:
        resp = requests.get(
            f"{base_url.rstrip('/')}/interpreter",
            params={"data": query},
            headers=headers,
            timeout=timeout,
        )
        if resp.status_code != 200:
            return False
        payload = resp.json()
        return bool(payload.get("elements"))
    except (requests.RequestException, ValueError):
        return False


def configure_overpass(
    cache_subdir: str = "osmnx",
    timeout: int = 30,
    prefer_mirror: bool = False,
) -> str:
    """Configure osmnx caching and choose a working Overpass API endpoint.

    Returns the selected Overpass base URL.
    """
    cache_path = CACHE_DIR / cache_subdir
    cache_path.mkdir(parents=True, exist_ok=True)

    ox.settings.use_cache = True
    ox.settings.cache_folder = str(cache_path)
    ox.settings.requests_timeout = timeout

    candidates = (
        list(reversed(OVERPASS_ENDPOINTS)) if prefer_mirror else OVERPASS_ENDPOINTS
    )
    for base_url, rate_limit in candidates:
        if _endpoint_healthy(base_url):
            ox.settings.overpass_url = base_url
            ox.settings.overpass_rate_limit = rate_limit
            return base_url

    # Fall back to the Asia mirror settings even if the probe timed out.
    fallback_url, rate_limit = OVERPASS_ENDPOINTS[-1]
    ox.settings.overpass_url = fallback_url
    ox.settings.overpass_rate_limit = rate_limit
    return fallback_url


def call_with_overpass_fallback(fn: Callable[..., T], *args, **kwargs) -> T:
    """Run an osmnx download function, switching Overpass mirrors on server/network failure."""
    last_exc: Exception | None = None
    start_url = ox.settings.overpass_url
    ordered = sorted(
        OVERPASS_ENDPOINTS,
        key=lambda item: 0 if item[0] == start_url else 1,
    )
    for base_url, rate_limit in ordered:
        if base_url != start_url and not _endpoint_healthy(base_url, timeout=6):
            continue
        ox.settings.overpass_url = base_url
        ox.settings.overpass_rate_limit = rate_limit
        try:
            return fn(*args, **kwargs)
        except Exception as exc:
            if exc.__class__.__name__ == "InsufficientResponseError" or (
                isinstance(exc, ValueError) and "Found no graph nodes" in str(exc)
            ):
                # Empty OSM query result for a rural/corner tile is valid, not a server error.
                raise
            last_exc = exc
    if last_exc is not None:
        raise last_exc
    raise RuntimeError("No healthy Overpass endpoint responded.")
