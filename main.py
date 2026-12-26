#!/usr/bin/env python3
"""club-skyline - WeGlide club flights -> CSVs for generating 3D skylines.

Usage:
  Windows (save the key once; input will be hidden):
    python .\\main.py --save-api-key
    python .\\main.py 973 --year 2026
  Alternative using an environment variable:
    $env:WEGLIDE_API_KEY = "<your-api-key>"
    python .\\main.py 973 --year 2026
  macOS/Linux:
    WEGLIDE_API_KEY="<your-api-key>" python main.py 973 --year 2026
  python main.py https://www.weglide.org/club/973 --year 2026
  python main.py 973 --year 2026 --dump raw.json   # Raw JSON for inspecting fields

Outputs (one value per day of the year, including days with zero):
  outputs/<club-slug>-<year>-flights.csv           one flight per row
  outputs/<club-slug>-<year>-flights-per-day.csv   date,value (flights per day)
  outputs/<club-slug>-<year>-hours-per-day.csv     date,value (hours per day)
  --dump raw.json saves raw JSON to outputs/<club-slug>-<year>-raw.json

After writing the CSVs, the script can optionally generate two custom STL models
with a wedge-shaped base, raised daily columns, and Portuguese calendar labels.

NOTE: API parameter and field names are based on partial documentation and need
verification. Check https://api.weglide.org/docs (GET /v1/flight) and adjust
constants marked TO CONFIRM. The API limit is 60 requests per key per day.
"""
import argparse, csv, ctypes, getpass, json, math, os, re, sys, unicodedata, urllib.parse, urllib.request
from urllib.error import HTTPError, URLError
from ctypes import wintypes
from collections import defaultdict
from datetime import date, datetime, timedelta
from pathlib import Path

from stl_generator import generate_skyline_stls

BASE = "https://api.weglide.org"
CREDENTIAL_TARGET = "club-skyline/WEGLIDE_API_KEY"
OUTPUT_DIR = Path(__file__).resolve().parent / "outputs"
CLUB_INDEX_PATH = OUTPUT_DIR / "club-index.json"
FLIGHT_PATH = "/v1/flight"             # TO CONFIRM
P_CLUB = "club_id_in"                  # TO CONFIRM: club filter
P_FROM, P_TO = "date_from", "date_to"  # TO CONFIRM: date filters (YYYY-MM-DD)
P_SKIP, P_LIMIT = "skip", "limit"      # TO CONFIRM: pagination
PAGE = 100
MAX_REQUESTS = 60                      # API daily limit per key


class _FileTime(ctypes.Structure):
    _fields_ = [("dwLowDateTime", wintypes.DWORD), ("dwHighDateTime", wintypes.DWORD)]


class _Credential(ctypes.Structure):
    _fields_ = [
        ("Flags", wintypes.DWORD),
        ("Type", wintypes.DWORD),
        ("TargetName", wintypes.LPWSTR),
        ("Comment", wintypes.LPWSTR),
        ("LastWritten", _FileTime),
        ("CredentialBlobSize", wintypes.DWORD),
        ("CredentialBlob", ctypes.POINTER(ctypes.c_ubyte)),
        ("Persist", wintypes.DWORD),
        ("AttributeCount", wintypes.DWORD),
        ("Attributes", ctypes.c_void_p),
        ("TargetAlias", wintypes.LPWSTR),
        ("UserName", wintypes.LPWSTR),
    ]


def windows_api_key():
    if os.name != "nt":
        return None

    advapi = ctypes.WinDLL("Advapi32.dll", use_last_error=True)
    credential = ctypes.POINTER(_Credential)()
    advapi.CredReadW.argtypes = [
        wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD,
        ctypes.POINTER(ctypes.POINTER(_Credential)),
    ]
    advapi.CredReadW.restype = wintypes.BOOL
    advapi.CredFree.argtypes = [ctypes.c_void_p]
    advapi.CredFree.restype = None

    if not advapi.CredReadW(CREDENTIAL_TARGET, 1, 0, ctypes.byref(credential)):
        error = ctypes.get_last_error()
        if error == 1168:  # ERROR_NOT_FOUND
            return None
        raise ctypes.WinError(error)

    try:
        blob = ctypes.string_at(
            credential.contents.CredentialBlob,
            credential.contents.CredentialBlobSize,
        )
        return blob.decode("utf-8")
    finally:
        advapi.CredFree(credential)


def save_windows_api_key():
    if os.name != "nt":
        sys.exit("Windows Credential Manager is only available on Windows.")

    key = getpass.getpass("WeGlide API key (input will be hidden): ").strip()
    if not key:
        sys.exit("The API key cannot be empty.")
    blob = key.encode("utf-8")
    if len(blob) > 2560:
        sys.exit("The key exceeds the Windows Credential Manager size limit.")

    advapi = ctypes.WinDLL("Advapi32.dll", use_last_error=True)
    advapi.CredWriteW.argtypes = [ctypes.POINTER(_Credential), wintypes.DWORD]
    advapi.CredWriteW.restype = wintypes.BOOL
    blob_buffer = ctypes.create_string_buffer(blob)
    credential = _Credential()
    credential.Type = 1  # CRED_TYPE_GENERIC
    credential.TargetName = CREDENTIAL_TARGET
    credential.CredentialBlobSize = len(blob)
    credential.CredentialBlob = ctypes.cast(
        blob_buffer, ctypes.POINTER(ctypes.c_ubyte)
    )
    credential.Persist = 2  # CRED_PERSIST_LOCAL_MACHINE
    credential.UserName = "WeGlide"

    if not advapi.CredWriteW(ctypes.byref(credential), 0):
        raise ctypes.WinError(ctypes.get_last_error())
    print("API key saved in Windows Credential Manager.")


def get_api_key():
    key = windows_api_key()
    if key:
        return key
    return os.environ.get("WEGLIDE_API_KEY")


def g(d, *path, default=""):
    for k in path:
        if not isinstance(d, dict):
            return default
        d = d.get(k)
        if d is None:
            return default
    return d


def club_id_from(arg):
    m = re.search(r"(\d+)\s*/?$", arg)
    if not m:
        sys.exit("Provide a club ID or URL, e.g. 973 or https://www.weglide.org/club/973")
    return int(m.group(1))


def club_slug(name):
    normalized = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode("ascii")
    slug = re.sub(r"[^a-z0-9]+", "-", normalized.lower()).strip("-")
    if not slug:
        sys.exit("The registered club name cannot be converted into a filename.")
    return slug


def club_csv_paths(slug, year):
    return {
        "flights": OUTPUT_DIR / f"{slug}-{year}-flights.csv",
        "flights_per_day": OUTPUT_DIR / f"{slug}-{year}-flights-per-day.csv",
        "hours_per_day": OUTPUT_DIR / f"{slug}-{year}-hours-per-day.csv",
    }


def legacy_club_csv_paths(slug):
    return {
        "flights": OUTPUT_DIR / f"{slug}-flights.csv",
        "flights_per_day": OUTPUT_DIR / f"{slug}-flights-per-day.csv",
        "hours_per_day": OUTPUT_DIR / f"{slug}-hours-per-day.csv",
    }


def load_club_index():
    if not CLUB_INDEX_PATH.is_file():
        return {}
    try:
        with open(CLUB_INDEX_PATH, encoding="utf-8") as fh:
            index = json.load(fh)
    except json.JSONDecodeError as error:
        sys.exit(f"Could not read {CLUB_INDEX_PATH}: {error}")
    if not isinstance(index, dict):
        sys.exit(f"Invalid club index in {CLUB_INDEX_PATH}.")
    return index


def save_club_index(index):
    temp_path = CLUB_INDEX_PATH.with_suffix(".tmp")
    with open(temp_path, "w", encoding="utf-8") as fh:
        json.dump(index, fh, ensure_ascii=False, indent=2)
    temp_path.replace(CLUB_INDEX_PATH)


def unique_club_slug(name, club_id, index):
    base = club_slug(name)
    current = index.get(str(club_id))
    current_slug = current.get("slug") if isinstance(current, dict) else None
    used = {
        entry.get("slug")
        for existing_id, entry in index.items()
        if existing_id != str(club_id) and isinstance(entry, dict)
    }
    slug = base
    suffix = 1
    while slug in used or (
        slug != current_slug
        and (
            any(path.exists() for path in legacy_club_csv_paths(slug).values())
            or any(OUTPUT_DIR.glob(f"{slug}-????-flights.csv"))
        )
    ):
        suffix += 1
        slug = f"{base}-{club_id}" if suffix == 2 else f"{base}-{club_id}-{suffix}"
    return slug


class WeGlideRateLimitError(Exception):
    pass


def request_json(url, key):
    req = urllib.request.Request(url, headers={"X-API-Key": key, "Accept": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=60) as response:
            return json.load(response)
    except HTTPError as error:
        body = error.read().decode("utf-8", errors="replace").casefold()
        rate_limit_indicators = (
            "rate limit",
            "rate-limit",
            "too many requests",
            "daily quota",
            "daily limit",
            "quota exceeded",
        )
        if error.code == 429 or any(term in body for term in rate_limit_indicators):
            raise WeGlideRateLimitError from None
        raise


def fetch(params, key):
    url = f"{BASE}{FLIGHT_PATH}?{urllib.parse.urlencode(params)}"
    return request_json(url, key)


def fetch_club_name(club_id, key):
    club = request_json(f"{BASE}/v1/club/{club_id}", key)
    name = g(club, "name")
    return str(name).strip() if name else ""


def parse_dt(s):
    try:
        return datetime.fromisoformat(str(s).replace("Z", "+00:00"))
    except Exception:
        return None


def flight_hours(f):
    a, b = parse_dt(g(f, "takeoff_time")), parse_dt(g(f, "landing_time"))
    return round((b - a).total_seconds() / 3600, 2) if a and b else 0.0


def flight_distance_km(f):
    value = g(f, "contest", "distance", default="")
    try:
        distance = float(value)
    except (TypeError, ValueError):
        return 0.0
    return round(distance, 2) if math.isfinite(distance) and distance >= 0 else 0.0


def write_series(name, series, year, fmt):
    d, end = date(year, 1, 1), date(year, 12, 31)
    with open(OUTPUT_DIR / name, "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["date", "value"])
        while d <= end:
            w.writerow([d.isoformat(), fmt(series.get(d.isoformat(), 0))])
            d += timedelta(days=1)


def club_name_from_flights(flights):
    names = set()
    for flight in flights:
        name = str(g(flight, "club", "name")).strip()
        if name:
            names.add(name)
    if len(names) > 1:
        sys.exit("Multiple club names found in the flight records; check the club filter.")
    return names.pop() if names else ""


def cached_years(entry, club):
    years = set()
    stored_years = entry.get("years", [])
    if not isinstance(stored_years, list):
        sys.exit(f"Invalid cached years for club {club} in {CLUB_INDEX_PATH}.")
    for value in stored_years:
        try:
            years.add(int(value))
        except (TypeError, ValueError):
            sys.exit(f"Invalid cached year for club {club} in {CLUB_INDEX_PATH}.")
    for key in ("year", "legacy_year"):
        if key in entry:
            try:
                years.add(int(entry[key]))
            except (TypeError, ValueError):
                sys.exit(f"Invalid cached year for club {club} in {CLUB_INDEX_PATH}.")
    return years


def cached_club_csv_paths(slug, year, entry):
    legacy_year = entry.get("legacy_year", entry.get("year"))
    try:
        uses_legacy_paths = int(legacy_year) == year
    except (TypeError, ValueError):
        uses_legacy_paths = False
    legacy_paths = legacy_club_csv_paths(slug)
    if uses_legacy_paths and any(path.is_file() for path in legacy_paths.values()):
        return legacy_paths
    return club_csv_paths(slug, year)


def choose_existing_csv_action(club, year, entry):
    if entry is None:
        return "download", None

    if not isinstance(entry, dict):
        sys.exit(f"Invalid club metadata for club {club} in {CLUB_INDEX_PATH}.")
    name = entry.get("name")
    slug = entry.get("slug")
    if not isinstance(name, str) or not name.strip():
        sys.exit(f"Invalid club name for club {club} in {CLUB_INDEX_PATH}.")
    if not isinstance(slug, str) or not re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", slug):
        sys.exit(f"Invalid club slug for club {club} in {CLUB_INDEX_PATH}.")
    available_years = cached_years(entry, club)
    paths = cached_club_csv_paths(slug, year, entry)
    existing = [path for path in paths.values() if path.is_file()]
    have_daily_csvs = (
        paths["flights_per_day"].is_file() and paths["hours_per_day"].is_file()
    )
    if not existing:
        other_years = sorted(
            cached_year
            for cached_year in available_years - {year}
            if any(
                path.is_file()
                for path in cached_club_csv_paths(slug, cached_year, entry).values()
            )
        )
        if other_years:
            years_text = ", ".join(str(cached_year) for cached_year in other_years)
            print(f"Saved CSVs found for {name} (club {club}, year(s) {years_text}).")
            print(f"No saved CSVs found for {year}; downloading will keep other years.")
            print(f"1) Download CSVs for {year} (uses WeGlide API requests)")
            print("2) Cancel")
            try:
                answer = input("Choose an option [1/2]: ").strip()
            except EOFError:
                return "cancel", None
            return ("download", None) if answer == "1" else ("cancel", None)
        return "download", None

    print(f"Saved CSVs found for {name} (club {club}, year {year}).")
    missing = [path.name for path in paths.values() if not path.is_file()]
    if missing:
        print(f"Missing files: {', '.join(missing)}")
    print(f"1) Download CSVs again for {year} (uses WeGlide API requests)")
    if have_daily_csvs:
        print(f"2) Generate STL files from saved CSVs for {year} (no API requests)")
    else:
        print("2) STL generation is unavailable because daily CSVs are missing")
    print("3) Cancel")
    try:
        answer = input("Choose an option [1/2/3]: ").strip()
    except EOFError:
        return "cancel", None
    if answer == "1":
        return "download", None
    if answer == "2" and have_daily_csvs:
        return "stl", entry
    return "cancel", None


def prompt_for_skyline_stls(
    slug, club_name, year, paths, language, show_base_text
):
    try:
        answer = input("Generate the flight and flight-hours STL skylines now? [y/N]: ")
    except EOFError:
        print("No interactive input available; skipping STL generation.", file=sys.stderr)
        return
    if answer.strip().lower() in {"y", "yes"}:
        generate_skyline_stls(
            slug,
            year,
            paths,
            club_name,
            language=language,
            show_base_text=show_base_text,
        )


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("club", nargs="?", help="club ID or URL weglide.org/club/<n>")
    ap.add_argument("--year", type=int, default=datetime.now().year)
    ap.add_argument(
        "--language",
        choices=("en", "pt"),
        default="en",
        help="STL month, weekday, and base text language (default: en)",
    )
    ap.add_argument(
        "--no-base-text",
        action="store_true",
        help="omit the club name, metric, and year from the base",
    )
    ap.add_argument(
        "--dump",
        metavar="FILENAME",
        help="save raw API JSON as <club-slug>-<year>-<filename> in outputs",
    )
    ap.add_argument(
        "--save-api-key",
        action="store_true",
        help="save the API key in Windows Credential Manager",
    )
    a = ap.parse_args()
    if a.save_api_key:
        save_windows_api_key()
        return
    if not a.club:
        ap.error("provide a club ID or use --save-api-key")
    club = club_id_from(a.club)
    if a.dump and Path(a.dump).name != a.dump:
        ap.error("--dump accepts only a filename; output is written to outputs")

    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    index = load_club_index()
    entry = index.get(str(club))
    action, selected_entry = choose_existing_csv_action(club, a.year, entry)
    if action == "cancel":
        print("Cancelled; saved files were left unchanged.")
        return
    if action == "stl":
        paths = cached_club_csv_paths(
            selected_entry["slug"], a.year, selected_entry
        )
        generate_skyline_stls(
            selected_entry["slug"],
            a.year,
            paths,
            selected_entry["name"],
            language=a.language,
            show_base_text=not a.no_base_text,
        )
        return

    key = get_api_key()
    if not key:
        sys.exit(
            "API key not found. On Windows, run "
            "'python .\\main.py --save-api-key' to save it in Credential "
            "Manager, or set WEGLIDE_API_KEY in the environment."
        )

    flights, skip = [], 0
    try:
        for n in range(MAX_REQUESTS):
            page = fetch({P_CLUB: club, P_FROM: f"{a.year}-01-01", P_TO: f"{a.year}-12-31",
                          P_SKIP: skip, P_LIMIT: PAGE}, key)
            if n == 0:
                # Stop if the club filter appears to have been ignored; do not scan the entire database.
                if any(g(f, "club", "id") not in ("", club) for f in page):
                    sys.exit("The API appears to have ignored the club filter. Check the parameters in /docs.")
            flights += page
            print(f"page {n + 1}: {len(page)} flights", file=sys.stderr)
            if len(page) < PAGE:
                break
            skip += PAGE
        else:
            print(
                f"Reached the local limit of {MAX_REQUESTS} requests; results may be incomplete.",
                file=sys.stderr,
            )
    except WeGlideRateLimitError:
        print(
            "WeGlide's daily API limit was reached. No new CSV files were saved; "
            "existing files were left unchanged. Try again after the quota resets.",
            file=sys.stderr,
        )
        return
    except (URLError, TimeoutError) as error:
        reason = getattr(error, "reason", error)
        print(
            f"Could not connect to WeGlide ({reason}). No new CSV files were saved; "
            "existing files were left unchanged. Check your internet connection and "
            "try again.",
            file=sys.stderr,
        )
        return

    club_name = club_name_from_flights(flights)
    if not club_name and entry:
        club_name = str(entry.get("name", "")).strip()
    if not club_name:
        try:
            club_name = fetch_club_name(club, key)
        except WeGlideRateLimitError:
            print(
                "WeGlide's daily API limit was reached while retrieving the club name. "
                "No new CSV files were saved; existing files were left unchanged.",
                file=sys.stderr,
            )
            return
        except (URLError, TimeoutError) as error:
            reason = getattr(error, "reason", error)
            print(
                f"Could not connect to WeGlide while retrieving the club name ({reason}). "
                "No new CSV files were saved; existing files were left unchanged. "
                "Check your internet connection and try again.",
                file=sys.stderr,
            )
            return
    if not club_name:
        sys.exit(f"WeGlide did not return a name for club {club}.")

    slug = unique_club_slug(club_name, club, index)
    paths = club_csv_paths(slug, a.year)
    if a.dump:
        with open(
            OUTPUT_DIR / f"{slug}-{a.year}-{a.dump}", "w", encoding="utf-8"
        ) as fh:
            json.dump(flights, fh, ensure_ascii=False, indent=2)

    rows, per_flights, per_hours = [], defaultdict(int), defaultdict(float)
    for f in flights:
        day = str(g(f, "scoring_date") or g(f, "takeoff_time"))[:10]
        if not day.startswith(str(a.year)):
            continue
        h = flight_hours(f)
        distance_km = flight_distance_km(f)
        per_flights[day] += 1
        per_hours[day] += h
        rows.append({"id": g(f, "id"), "date": day, "takeoff": g(f, "takeoff_time"),
                     "landing": g(f, "landing_time"), "aircraft": g(f, "aircraft", "name"),
                     "airport": g(f, "takeoff_airport", "name"), "pilot": g(f, "user", "name"),
                     "hours": h, "distance_km": distance_km})

    for rank_field, value_field in (("duration_rank", "hours"), ("distance_rank", "distance_km")):
        ranked_ids = [
            row["id"]
            for row in sorted(rows, key=lambda row: (row[value_field], row["id"]), reverse=True)
        ]
        rank_by_id = {flight_id: rank for rank, flight_id in enumerate(ranked_ids, start=1)}
        for row in rows:
            row[rank_field] = rank_by_id[row["id"]]

    write_series(paths["flights_per_day"].name, per_flights, a.year, int)
    write_series(paths["hours_per_day"].name, per_hours, a.year, lambda v: round(v, 2))
    with open(paths["flights"], "w", newline="", encoding="utf-8") as fh:
        fieldnames = [
            "id", "date", "takeoff", "landing", "aircraft", "airport", "pilot",
            "hours", "distance_km", "duration_rank", "distance_rank",
        ]
        w = csv.DictWriter(fh, fieldnames=fieldnames)
        w.writeheader()
        w.writerows(rows)

    previous_entry = entry if isinstance(entry, dict) else {}
    years = cached_years(previous_entry, club) if previous_entry else set()
    years.add(a.year)
    updated_entry = {
        "name": club_name,
        "slug": slug,
        "years": sorted(years),
    }
    legacy_year = previous_entry.get(
        "legacy_year", previous_entry.get("year")
    )
    if legacy_year is not None and int(legacy_year) != a.year and any(
        path.is_file() for path in legacy_club_csv_paths(slug).values()
    ):
        updated_entry["legacy_year"] = int(legacy_year)
    index[str(club)] = updated_entry
    save_club_index(index)
    print(f"{len(rows)} flights across {len(per_flights)} days -> {paths['flights_per_day']}, "
          f"{paths['hours_per_day']}, {paths['flights']}",
          file=sys.stderr)
    prompt_for_skyline_stls(
        slug,
        club_name,
        a.year,
        paths,
        a.language,
        not a.no_base_text,
    )


if __name__ == "__main__":
    main()