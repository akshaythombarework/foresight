"""Geocode crash findings and black-spot names against NH-16 road segments."""

from __future__ import annotations

from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from validation.geocode_events import build_review_file


def main() -> int:
    """Run geocoding and write candidate review rows."""
    print("Geocoding and snapping reference crashes and black spots...")
    review_path, stats = build_review_file()
    print(f"Wrote candidate review file to {review_path}.")
    print(
        f"Crashes: {stats['crash_total']} total | "
        f"Grade A={stats['crash_A']}, Grade B={stats['crash_B']}, "
        f"Grade C={stats['crash_C']}, Ambiguous={stats['crash_ambiguous']}, "
        f"Unresolved={stats['crash_unresolved']}"
    )
    print(
        f"Black spots: {stats['blackspot_total']} total | "
        f"Resolved on corridor={stats['blackspot_resolved']}, "
        f"Outside/unresolved={stats['blackspot_unresolved']}"
    )
    print("\nReference set geocoding finished.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
