# Club Skyline

`main.py` downloads a club's WeGlide flight records and creates CSV files for
daily summaries and per-flight analysis.

The project is split into two Python files: `main.py` handles WeGlide, CSVs, and the
interactive menu; `stl_generator.py` builds the custom STL models from saved daily CSVs.

## Requirements

- Python 3.7 or later
- A WeGlide API key
- Mona Sans Medium font (bundled in `fonts/`)

STL label rendering uses Windows GDI on Windows and needs no extra package there.
On macOS or Linux, install Pillow for font rendering:

```console
python -m pip install -r requirements.txt
```

## Store the API key on Windows

From PowerShell in the project directory, run:

```powershell
python .\main.py --save-api-key
```

Enter the API key at the hidden prompt. It is saved in Windows Credential Manager
for the current Windows user and is not written into the source code.

Alternatively, set `WEGLIDE_API_KEY` in the process environment before running the
script:

```powershell
$env:WEGLIDE_API_KEY = "your-api-key"
```

## Run

Pass a club ID or a WeGlide club URL:

```powershell
python .\main.py 973 --year 2026
python .\main.py https://www.weglide.org/club/973 --year 2026
```

To also save the raw API response as `outputs/<club-slug>-<year>-raw.json`:

```powershell
python .\main.py 973 --year 2026 --dump raw.json
```

## Output files

All generated files are written to the `outputs/` directory next to the script.
CSV and STL filenames begin with a lowercase, hyphenated slug of the registered
club name (for example, `cvv-cta`).

- `<club-slug>-<year>-flights.csv`: one row per flight, with its ID, date, takeoff and
  landing times, aircraft, airport, pilot name, duration in hours, and scored
  distance in kilometers. The CSV also includes `duration_rank` and
  `distance_rank` for ranking flights.
- `<club-slug>-<year>-flights-per-day.csv`: one row per calendar day, with the number of flights.
- `<club-slug>-<year>-hours-per-day.csv`: one row per calendar day, with total flight hours.
- `<club-slug>-<year>-raw.json` (optional): raw flight records returned by the API when
  `--dump` is used.
- `club-index.json`: maps WeGlide club IDs to names, slugs, and years with saved CSVs.

The daily CSVs include every day of the selected year, including days with zero
flights.

## Optional STL generation

After writing the CSV files, the script asks whether to generate two STL skylines.
Answer `y` or `yes` to continue; pressing Enter or answering `n` keeps the CSV files
and skips STL generation.

On later runs, if CSVs for the requested club and year are already present, the script
displays a menu to download them again from WeGlide, generate STL files from those
saved daily CSVs without making API requests, or cancel. Each club and year has its own
CSV set, so downloading another year keeps the existing files. If the club has CSVs for
other years but not the requested year, the menu identifies those years and offers to
download the requested year. Older CSVs without a year in their filenames remain
available for their recorded year until that year is downloaded again.

`stl_generator.py` creates the STL models from the saved daily CSVs; it does not
require the separate `gh-skyline` repository or Go. Each model has a wedge-shaped
base and raised daily columns. By default, the top calendar labels and the club name,
metric, and year on the slanted front face are in English. The name is taken from the
club's registered WeGlide name and appears larger, above the metric and year on one
line. Base metrics use title case: `Flights`/`Flight Hours` in English and
`Voos`/`Horas de Voo` in Portuguese. Use `--language pt` for Portuguese month,
weekday, and base labels, or `--no-base-text` to leave the slanted face blank while
keeping the calendar labels. For example:

```powershell
python .\main.py 973 --year 2026 --language pt
python .\main.py 973 --year 2026 --no-base-text
```

Viewed from the front, weekday rows run from Sunday at the back edge to Saturday at
the front. The calendar uses 2.5 mm cells and only the week columns needed for the
selected year, keeping the model close to the size of a single-year `gh-skyline`.
The font is bundled at `fonts/monasans-medium.ttf` under
the SIL Open Font License; see `fonts/OFL.txt` and `fonts/NOTICE`. The two files are:

- `<club-slug>-flights-<year>.stl`
- `<club-slug>-flight-hours-<year>.stl`

They are saved in `outputs/`. STL is a single-material format, so the model geometry
does not preserve the colors shown in the reference image; color can be assigned in
the slicer. Previously generated STL files with the `-relief-base` suffix are left
untouched.

## API request limit

The script requests up to 100 records per page and stops after 60 requests. The
WeGlide API's daily quota may be shared with other requests using the same key.
If WeGlide reports that the daily rate limit has been reached, the script prints a
warning and leaves any previously saved CSVs unchanged. Try downloading again after
the quota resets, or choose the saved CSVs to generate STL files without API calls.
If the connection to WeGlide fails during a download, the script also leaves the
previous CSVs unchanged; check the internet connection and select the download
option again to retry.
