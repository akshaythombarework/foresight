"""Helper functions for saving and validating Step 4 crash and black-spot sources."""

from __future__ import annotations

import csv
from pathlib import Path
from typing import Any

from src.config import PROJECT_ROOT

VALIDATION_DIR = PROJECT_ROOT / "validation"

BLACKSPOT_COLUMNS = [
    "name",
    "source_url",
    "source_name",
    "stated_length_if_any",
    "notes_short",
    "in_corridor_guess",
]

RAW_FINDINGS_COLUMNS = [
    "source_url",
    "source_name",
    "publish_date",
    "event_date",
    "place_phrase",
    "severity",
    "fatalities",
    "injured",
    "notes_short",
]

VALID_SEVERITIES = {"fatal", "injury", "unknown"}
VALID_CORRIDOR_GUESS = {"yes", "no", "unknown"}


def save_blackspot_names(
    rows: list[dict[str, Any]],
    output_path: Path | None = None,
) -> Path:
    """Validate and save black-spot rows to validation/blackspot_names.csv."""
    path = output_path or (VALIDATION_DIR / "blackspot_names.csv")
    path.parent.mkdir(parents=True, exist_ok=True)

    seen_keys: set[tuple[str, str]] = set()
    cleaned_rows: list[dict[str, str]] = []
    for row in rows:
        name = str(row.get("name", "")).strip()
        url = str(row.get("source_url", "")).strip()
        guess = str(row.get("in_corridor_guess", "unknown")).strip().lower()
        if not name or not url:
            raise ValueError(f"Black-spot row missing name or source_url: {row}")
        if guess not in VALID_CORRIDOR_GUESS:
            raise ValueError(f"Invalid in_corridor_guess '{guess}' for '{name}'.")
        key = (name.lower(), url)
        if key in seen_keys:
            continue
        seen_keys.add(key)
        cleaned_rows.append(
            {
                "name": name,
                "source_url": url,
                "source_name": str(row.get("source_name", "")).strip(),
                "stated_length_if_any": str(row.get("stated_length_if_any", "")).strip(),
                "notes_short": str(row.get("notes_short", "")).strip(),
                "in_corridor_guess": guess,
            }
        )

    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=BLACKSPOT_COLUMNS)
        writer.writeheader()
        writer.writerows(cleaned_rows)
    return path


def save_raw_findings(
    rows: list[dict[str, Any]],
    output_path: Path | None = None,
) -> Path:
    """Validate and save news crash findings to validation/raw_findings.csv."""
    path = output_path or (VALIDATION_DIR / "raw_findings.csv")
    path.parent.mkdir(parents=True, exist_ok=True)

    seen_urls: set[str] = set()
    cleaned_rows: list[dict[str, str]] = []
    for row in rows:
        url = str(row.get("source_url", "")).strip()
        place = str(row.get("place_phrase", "")).strip()
        sev = str(row.get("severity", "unknown")).strip().lower()
        event_date = str(row.get("event_date", "")).strip()
        if not url or not place:
            raise ValueError(f"Crash row missing source_url or place_phrase: {row}")
        if sev not in VALID_SEVERITIES:
            raise ValueError(f"Invalid severity '{sev}' for '{place}'.")
        if event_date and not (
            event_date[:4].isdigit() and 2022 <= int(event_date[:4]) <= 2026
        ):
            raise ValueError(
                f"Event date '{event_date}' is outside 2022–2026 for '{place}'."
            )
        if url in seen_urls:
            continue
        seen_urls.add(url)

        fatalities = str(row.get("fatalities", "")).strip()
        injured = str(row.get("injured", "")).strip()
        for num_str, col_name in ((fatalities, "fatalities"), (injured, "injured")):
            if num_str and not num_str.isdigit():
                raise ValueError(
                    f"{col_name} must be a non-negative integer or empty, got '{num_str}'."
                )

        cleaned_rows.append(
            {
                "source_url": url,
                "source_name": str(row.get("source_name", "")).strip(),
                "publish_date": str(row.get("publish_date", "")).strip(),
                "event_date": event_date,
                "place_phrase": place,
                "severity": sev,
                "fatalities": fatalities,
                "injured": injured,
                "notes_short": str(row.get("notes_short", "")).strip(),
            }
        )

    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=RAW_FINDINGS_COLUMNS)
        writer.writeheader()
        writer.writerows(cleaned_rows)
    return path
