"""Setup verification script for ForeSight Roads."""

from __future__ import annotations

import importlib
import importlib.metadata
from pathlib import Path
import re
import sys

REQUIRED_PACKAGES: list[tuple[str, str]] = [
    ("geopandas", "geopandas"),
    ("shapely", "shapely"),
    ("pyproj", "pyproj"),
    ("pandas", "pandas"),
    ("numpy", "numpy"),
    ("pyarrow", "pyarrow"),
    ("osmnx", "osmnx"),
    ("duckdb", "duckdb"),
    ("overturemaps", "overturemaps"),
    ("folium", "folium"),
    ("jinja2", "jinja2"),
    ("pyyaml", "yaml"),
    ("scikit-learn", "sklearn"),
    ("scipy", "scipy"),
    ("requests", "requests"),
    ("matplotlib", "matplotlib"),
]

# Bounding boxes near Bhubaneswar, Odisha: (west, south, east, north)
BHUBANESWAR_BBOX_1KM = (85.8380, 20.2850, 85.8476, 20.2940)
BHUBANESWAR_BBOX_500M = (85.8400, 20.2870, 85.8448, 20.2915)


def check_python_version() -> tuple[bool, str]:
    """Verify that Python is version 3.11 or newer."""
    v = sys.version_info
    version_str = f"{v.major}.{v.minor}.{v.micro}"
    if v >= (3, 11):
        return True, f"PASS: Python version - {version_str}"
    return (
        False,
        f"FAIL: Python version - found {version_str}, but Python 3.11 or newer is required",
    )


def check_libraries() -> tuple[bool, str]:
    """Import all required packages and report their installed versions."""
    versions: list[str] = []
    failures: list[str] = []

    for dist_name, import_name in REQUIRED_PACKAGES:
        try:
            mod = importlib.import_module(import_name)
            ver = getattr(mod, "__version__", None)
            if not ver:
                ver = importlib.metadata.version(dist_name)
            versions.append(f"{dist_name}=={ver}")
        except Exception as exc:
            failures.append(f"{dist_name} ({exc})")

    if failures:
        return (
            False,
            f"FAIL: Required libraries - could not import {', '.join(failures)}",
        )
    return True, f"PASS: Required libraries - {', '.join(versions)}"


def check_overpass_api() -> tuple[bool, str]:
    """Check internet reachability to the OSM Overpass API with a tiny query."""
    try:
        import time
        import requests

        west, south, east, north = BHUBANESWAR_BBOX_1KM
        query = f"[out:json][timeout:15];node({south},{west},{north},{east});out 1;"
        headers = dict(requests.utils.default_headers())
        headers["User-Agent"] = "ForeSight-Roads/0.1 (setup-check)"
        endpoints = [
            "https://overpass-api.de/api/interpreter",
            "https://ovp.dresel.systems/api-as/interpreter",
        ]

        last_error: Exception | None = None
        for url in endpoints:
            for attempt in range(2):
                try:
                    response = requests.get(
                        url,
                        params={"data": query},
                        headers=headers,
                        timeout=30,
                    )
                    if response.status_code in (429, 502, 503, 504):
                        last_error = requests.HTTPError(
                            f"{response.status_code} from {url}"
                        )
                        if attempt == 0:
                            time.sleep(2)
                            continue
                        break
                    response.raise_for_status()
                    payload = response.json()
                    elements = payload.get("elements", [])
                    if not elements:
                        last_error = RuntimeError(f"no nodes returned from {url}")
                        break
                    node_id = elements[0].get("id")
                    return (
                        True,
                        f"PASS: Overpass API reachability - reachable via {url} (fetched sample node {node_id})",
                    )
                except (requests.RequestException, ValueError) as exc:
                    last_error = exc
                    if attempt == 0:
                        time.sleep(2)

        return (
            False,
            f"FAIL: Overpass API reachability - could not reach Overpass API ({last_error})",
        )
    except Exception as exc:
        return (
            False,
            f"FAIL: Overpass API reachability - could not reach Overpass API ({exc})",
        )


def check_osmnx_network() -> tuple[bool, str]:
    """Download a ~1 km road network near Bhubaneswar using osmnx."""
    try:
        import osmnx as ox

        osmnx_cache = Path(__file__).resolve().parent / "data" / "cache" / "osmnx"
        osmnx_cache.mkdir(parents=True, exist_ok=True)
        ox.settings.cache_folder = str(osmnx_cache)
        ox.settings.requests_timeout = 30

        endpoints = [
            ("https://overpass-api.de/api", True),
            ("https://ovp.dresel.systems/api-as", False),
        ]

        graph = None
        last_error: Exception | None = None
        for url, rate_limit in endpoints:
            try:
                ox.settings.overpass_url = url
                ox.settings.overpass_rate_limit = rate_limit
                graph = ox.graph_from_bbox(
                    bbox=BHUBANESWAR_BBOX_1KM,
                    network_type="drive",
                )
                break
            except Exception as exc:
                last_error = exc

        if graph is None:
            return (
                False,
                f"FAIL: osmnx road network - failed to download road network ({last_error})",
            )

        edge_count = graph.number_of_edges()
        if edge_count <= 0:
            return (
                False,
                "FAIL: osmnx road network - query succeeded, but 0 road edges were found",
            )
        return (
            True,
            f"PASS: osmnx road network - downloaded {edge_count} road edges near Bhubaneswar",
        )
    except Exception as exc:
        return (
            False,
            f"FAIL: osmnx road network - failed to download road network ({exc})",
        )


def _get_latest_overture_release() -> str:
    """Resolve the current Overture Maps release version from docs.overturemaps.org."""
    import overturemaps.core
    import requests

    try:
        resp = requests.get(
            "https://docs.overturemaps.org/release/latest/",
            timeout=20,
            allow_redirects=True,
        )
        resp.raise_for_status()
        matches = re.findall(r"20\d{2}-\d{2}-\d{2}\.\d+", resp.text)
        if matches:
            return sorted(set(matches))[-1]
    except Exception:
        pass

    return overturemaps.core.get_latest_release()


def check_overture_buildings() -> tuple[bool, str]:
    """Download building footprints for a ~500 m box near Bhubaneswar via overturemaps."""
    try:
        import overturemaps

        release = _get_latest_overture_release()
        gdf = overturemaps.geodataframe(
            "building",
            bbox=BHUBANESWAR_BBOX_500M,
            release=release,
            connect_timeout=20,
            request_timeout=30,
        )
        building_count = len(gdf)
        if building_count <= 0:
            return (
                False,
                f"FAIL: Overture Maps buildings - release {release} queried, but 0 buildings were found",
            )
        return (
            True,
            f"PASS: Overture Maps buildings - downloaded {building_count} building footprints (release {release}) near Bhubaneswar",
        )
    except Exception as exc:
        return (
            False,
            f"FAIL: Overture Maps buildings - failed to download buildings ({exc})",
        )


def check_cache_write_permission() -> tuple[bool, str]:
    """Create and delete a test file inside data/cache/."""
    try:
        cache_dir = Path(__file__).resolve().parent / "data" / "cache"
        cache_dir.mkdir(parents=True, exist_ok=True)
        test_file = cache_dir / ".write_check.tmp"
        test_file.write_text("foresight-write-test", encoding="utf-8")
        content = test_file.read_text(encoding="utf-8")
        test_file.unlink()
        if content != "foresight-write-test":
            return (
                False,
                "FAIL: Write permission (data/cache) - test file content did not match",
            )
        return (
            True,
            "PASS: Write permission (data/cache) - created and deleted test file successfully",
        )
    except Exception as exc:
        return (
            False,
            f"FAIL: Write permission (data/cache) - could not write/delete in data/cache/ ({exc})",
        )


def main() -> int:
    """Run all six setup checks independently and print a summary."""
    checks = [
        check_python_version,
        check_libraries,
        check_overpass_api,
        check_osmnx_network,
        check_overture_buildings,
        check_cache_write_permission,
    ]

    passed = 0
    for check_fn in checks:
        try:
            ok, message = check_fn()
        except Exception as exc:
            ok = False
            message = f"FAIL: {check_fn.__name__} - unexpected error ({exc})"
        print(message, flush=True)
        if ok:
            passed += 1

    total = len(checks)
    print(f"Summary: {passed}/{total} checks passed.", flush=True)
    return 0 if passed == total else 1


if __name__ == "__main__":
    raise SystemExit(main())
