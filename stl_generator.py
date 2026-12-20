"""Generate custom club flight and flight-hours STL models."""

import ctypes
import csv
import math
import os
import struct
from datetime import date
from pathlib import Path
from ctypes import wintypes


FONT_PATH = Path(__file__).resolve().parent / "fonts" / "monasans-medium.ttf"
PIXELS_PER_MM = 24
FONT_SUPERSAMPLE = 4
CALENDAR_LABELS = {
    "en": {
        "months": (
            "JAN", "FEB", "MAR", "APR", "MAY", "JUN",
            "JUL", "AUG", "SEP", "OCT", "NOV", "DEC",
        ),
        "weekdays": ("SUN", "MON", "TUE", "WED", "THU", "FRI", "SAT"),
        "flights": "Flights",
        "flight-hours": "Flight Hours",
    },
    "pt": {
        "months": (
            "JAN", "FEV", "MAR", "ABR", "MAI", "JUN",
            "JUL", "AGO", "SET", "OUT", "NOV", "DEZ",
        ),
        "weekdays": ("DOM", "SEG", "TER", "QUA", "QUI", "SEX", "SÁB"),
        "flights": "Voos",
        "flight-hours": "Horas de Voo",
    },
}
# Sunday is placed at the back edge and Saturday at the front for a front-facing view.
WEEKDAY_ROW_BY_PYTHON_WEEKDAY = (5, 4, 3, 2, 1, 0, 6)

_BOX_FACES = (
    (0, 3, 2, 1),
    (4, 5, 6, 7),
    (0, 1, 5, 4),
    (3, 7, 6, 2),
    (0, 4, 7, 3),
    (1, 2, 6, 5),
)


def _add_quad(triangles, a, b, c, d):
    triangles.append((a, b, c))
    triangles.append((a, c, d))


def _add_box(triangles, x, y, z, width, depth, height):
    vertices = (
        (x, y, z),
        (x + width, y, z),
        (x + width, y + depth, z),
        (x, y + depth, z),
        (x, y, z + height),
        (x + width, y, z + height),
        (x + width, y + depth, z + height),
        (x, y + depth, z + height),
    )
    for face in _BOX_FACES:
        _add_quad(triangles, *(vertices[index] for index in face))


def _add_wedge_base(triangles, width, depth, height, bevel):
    front_bottom = (0.0, 0.0, 0.0)
    back_bottom = (0.0, depth, 0.0)
    back_top = (0.0, depth, height)
    front_top = (0.0, bevel, height)
    right_front_bottom = (width, 0.0, 0.0)
    right_back_bottom = (width, depth, 0.0)
    right_back_top = (width, depth, height)
    right_front_top = (width, bevel, height)

    _add_quad(triangles, front_bottom, back_bottom, right_back_bottom, right_front_bottom)
    _add_quad(triangles, back_bottom, back_top, right_back_top, right_back_bottom)
    _add_quad(triangles, front_bottom, right_front_bottom, right_front_top, front_top)
    _add_quad(triangles, front_top, right_front_top, right_back_top, back_top)
    _add_quad(triangles, front_bottom, front_top, back_top, back_bottom)
    _add_quad(triangles, right_front_bottom, right_back_bottom, right_back_top, right_front_top)


def _read_daily_values(path, year):
    values = {}
    with open(path, newline="", encoding="utf-8") as source:
        reader = csv.DictReader(source)
        if not reader.fieldnames or not {"date", "value"}.issubset(reader.fieldnames):
            raise ValueError(f"{path.name} must contain date and value columns")
        for row in reader:
            try:
                day = date.fromisoformat(row["date"])
                value = float(row["value"])
            except (TypeError, ValueError):
                raise ValueError(f"Invalid date or value in {path.name}: {row}") from None
            if day.year != year or not math.isfinite(value) or value < 0:
                raise ValueError(f"Out-of-range date or value in {path.name}: {row}")
            values[day] = values.get(day, 0.0) + value
    return values


def _week_column(day, year_start, first_weekday):
    return ((day - year_start).days + first_weekday) // 7


def _render_text_mask_pillow(text, max_width_mm, max_height_mm):
    try:
        from PIL import Image, ImageDraw, ImageFont
    except ImportError as error:
        raise RuntimeError(
            "Mona Sans text rendering outside Windows requires Pillow. "
            "Install the requirements from requirements.txt."
        ) from error

    font_size = round(max_height_mm * PIXELS_PER_MM * FONT_SUPERSAMPLE)
    font = ImageFont.truetype(str(FONT_PATH), font_size)
    bounds = font.getbbox(text)
    text_width = max(1, bounds[2] - bounds[0])
    text_height = max(1, bounds[3] - bounds[1])
    available_width = max_width_mm * PIXELS_PER_MM * FONT_SUPERSAMPLE - 4
    available_height = max_height_mm * PIXELS_PER_MM * FONT_SUPERSAMPLE - 4
    fit = min(1.0, available_width / text_width, available_height / text_height)
    if fit < 1:
        font_size = max(1, int(font_size * fit))
        font = ImageFont.truetype(str(FONT_PATH), font_size)
        bounds = font.getbbox(text)
        text_width = max(1, bounds[2] - bounds[0])
        text_height = max(1, bounds[3] - bounds[1])

    image = Image.new("L", (text_width + 4, text_height + 4), 0)
    ImageDraw.Draw(image).text(
        (2 - bounds[0], 2 - bounds[1]), text, font=font, fill=255
    )
    target_size = (
        max(1, round(image.width / FONT_SUPERSAMPLE)),
        max(1, round(image.height / FONT_SUPERSAMPLE)),
    )
    image = image.resize(target_size, Image.Resampling.LANCZOS).point(
        lambda value: 1 if value >= 128 else 0
    )
    return image.width, image.height, image.tobytes()


class _BitmapInfoHeader(ctypes.Structure):
    _fields_ = [
        ("biSize", wintypes.DWORD),
        ("biWidth", wintypes.LONG),
        ("biHeight", wintypes.LONG),
        ("biPlanes", wintypes.WORD),
        ("biBitCount", wintypes.WORD),
        ("biCompression", wintypes.DWORD),
        ("biSizeImage", wintypes.DWORD),
        ("biXPelsPerMeter", wintypes.LONG),
        ("biYPelsPerMeter", wintypes.LONG),
        ("biClrUsed", wintypes.DWORD),
        ("biClrImportant", wintypes.DWORD),
    ]


class _RgbQuad(ctypes.Structure):
    _fields_ = [
        ("rgbBlue", wintypes.BYTE),
        ("rgbGreen", wintypes.BYTE),
        ("rgbRed", wintypes.BYTE),
        ("rgbReserved", wintypes.BYTE),
    ]


class _BitmapInfo(ctypes.Structure):
    _fields_ = [("bmiHeader", _BitmapInfoHeader), ("bmiColors", _RgbQuad * 1)]


class _Size(ctypes.Structure):
    _fields_ = [("cx", wintypes.LONG), ("cy", wintypes.LONG)]


def _render_text_mask_windows(text, max_width_mm, max_height_mm):
    if not FONT_PATH.is_file():
        raise FileNotFoundError(f"Mona Sans font file not found: {FONT_PATH}")

    gdi = ctypes.WinDLL("gdi32.dll", use_last_error=True)
    gdi.AddFontResourceExW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, ctypes.c_void_p]
    gdi.AddFontResourceExW.restype = wintypes.INT
    gdi.RemoveFontResourceExW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, ctypes.c_void_p]
    gdi.RemoveFontResourceExW.restype = wintypes.BOOL
    gdi.CreateCompatibleDC.argtypes = [ctypes.c_void_p]
    gdi.CreateCompatibleDC.restype = ctypes.c_void_p
    gdi.DeleteDC.argtypes = [ctypes.c_void_p]
    gdi.DeleteDC.restype = wintypes.BOOL
    gdi.CreateFontW.argtypes = (
        [wintypes.INT] * 5 + [wintypes.DWORD] * 8 + [wintypes.LPCWSTR]
    )
    gdi.CreateFontW.restype = ctypes.c_void_p
    gdi.SelectObject.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
    gdi.SelectObject.restype = ctypes.c_void_p
    gdi.DeleteObject.argtypes = [ctypes.c_void_p]
    gdi.DeleteObject.restype = wintypes.BOOL
    gdi.GetTextExtentPoint32W.argtypes = [
        ctypes.c_void_p, wintypes.LPCWSTR, wintypes.INT, ctypes.POINTER(_Size)
    ]
    gdi.GetTextExtentPoint32W.restype = wintypes.BOOL
    gdi.GetTextFaceW.argtypes = [ctypes.c_void_p, wintypes.INT, wintypes.LPWSTR]
    gdi.GetTextFaceW.restype = wintypes.INT
    gdi.CreateDIBSection.argtypes = [
        ctypes.c_void_p,
        ctypes.POINTER(_BitmapInfo),
        wintypes.UINT,
        ctypes.POINTER(ctypes.c_void_p),
        ctypes.c_void_p,
        wintypes.DWORD,
    ]
    gdi.CreateDIBSection.restype = ctypes.c_void_p
    gdi.SetBkMode.argtypes = [ctypes.c_void_p, wintypes.INT]
    gdi.SetTextColor.argtypes = [ctypes.c_void_p, wintypes.DWORD]
    gdi.SetTextAlign.argtypes = [ctypes.c_void_p, wintypes.UINT]
    gdi.PatBlt.argtypes = [
        ctypes.c_void_p, wintypes.INT, wintypes.INT, wintypes.INT,
        wintypes.INT, wintypes.DWORD,
    ]
    gdi.PatBlt.restype = wintypes.BOOL
    gdi.TextOutW.argtypes = [
        ctypes.c_void_p, wintypes.INT, wintypes.INT, wintypes.LPCWSTR, wintypes.INT
    ]
    gdi.TextOutW.restype = wintypes.BOOL

    font_file = str(FONT_PATH)
    if not gdi.AddFontResourceExW(font_file, 0x10, None):
        raise ctypes.WinError(ctypes.get_last_error())

    dc = None
    font = None
    bitmap = None
    old_font = None
    old_bitmap = None
    try:
        dc = gdi.CreateCompatibleDC(None)
        if not dc:
            raise ctypes.WinError(ctypes.get_last_error())

        max_width = max(1, round(max_width_mm * PIXELS_PER_MM) - 4)
        max_height = max(1, round(max_height_mm * PIXELS_PER_MM) - 4)
        font_height = max_height
        while True:
            font = gdi.CreateFontW(
                -font_height, 0, 0, 0, 500, 0, 0, 0, 1, 0, 0, 4, 0,
                "Mona Sans Medium",
            )
            if not font:
                raise ctypes.WinError(ctypes.get_last_error())
            old_font = gdi.SelectObject(dc, font)
            text_size = _Size()
            if not gdi.GetTextExtentPoint32W(
                dc, text, len(text), ctypes.byref(text_size)
            ):
                raise ctypes.WinError(ctypes.get_last_error())
            actual_face = ctypes.create_unicode_buffer(128)
            if not gdi.GetTextFaceW(dc, len(actual_face), actual_face):
                raise ctypes.WinError(ctypes.get_last_error())
            if actual_face.value.casefold() != "mona sans medium":
                raise RuntimeError(
                    f"Windows selected {actual_face.value!r} instead of Mona Sans Medium."
                )
            if text_size.cx <= max_width and text_size.cy <= max_height:
                break
            gdi.SelectObject(dc, old_font)
            gdi.DeleteObject(font)
            font = None
            scale = min(max_width / max(1, text_size.cx), max_height / max(1, text_size.cy))
            font_height = max(1, int(font_height * scale))

        width, height = text_size.cx + 4, text_size.cy + 4
        bitmap_info = _BitmapInfo()
        bitmap_info.bmiHeader.biSize = ctypes.sizeof(_BitmapInfoHeader)
        bitmap_info.bmiHeader.biWidth = width
        bitmap_info.bmiHeader.biHeight = -height
        bitmap_info.bmiHeader.biPlanes = 1
        bitmap_info.bmiHeader.biBitCount = 32
        bitmap_info.bmiHeader.biCompression = 0
        bitmap_info.bmiHeader.biSizeImage = width * height * 4
        pixels = ctypes.c_void_p()
        bitmap = gdi.CreateDIBSection(
            dc, ctypes.byref(bitmap_info), 0, ctypes.byref(pixels), None, 0
        )
        if not bitmap or not pixels:
            raise ctypes.WinError(ctypes.get_last_error())
        old_bitmap = gdi.SelectObject(dc, bitmap)
        gdi.SetBkMode(dc, 1)
        gdi.SetTextColor(dc, 0x00FFFFFF)
        gdi.SetTextAlign(dc, 0)
        if not gdi.PatBlt(dc, 0, 0, width, height, 0x00000042):
            raise ctypes.WinError(ctypes.get_last_error())
        if not gdi.TextOutW(dc, 2, 2, text, len(text)):
            raise ctypes.WinError(ctypes.get_last_error())

        raw_pixels = ctypes.string_at(pixels, width * height * 4)
        mask = bytearray(width * height)
        for index in range(width * height):
            blue, green, red = raw_pixels[index * 4:index * 4 + 3]
            mask[index] = int(max(blue, green, red) >= 96)
        return width, height, bytes(mask)
    finally:
        if old_bitmap:
            gdi.SelectObject(dc, old_bitmap)
        if bitmap:
            gdi.DeleteObject(bitmap)
        if old_font:
            gdi.SelectObject(dc, old_font)
        if font:
            gdi.DeleteObject(font)
        if dc:
            gdi.DeleteDC(dc)
        gdi.RemoveFontResourceExW(font_file, 0x10, None)


def _render_text_mask(text, max_width_mm, max_height_mm):
    if os.name == "nt":
        return _render_text_mask_windows(text, max_width_mm, max_height_mm)
    return _render_text_mask_pillow(text, max_width_mm, max_height_mm)


def _add_top_label(triangles, text, center_x, center_y, max_width, max_height, z):
    mask_width, mask_height, pixels = _render_text_mask(
        text, max_width, max_height
    )
    pixel_size = 1 / PIXELS_PER_MM
    left = center_x - mask_width * pixel_size / 2
    bottom = center_y - mask_height * pixel_size / 2

    for row in range(mask_height):
        run_start = None
        for column in range(mask_width + 1):
            active = column < mask_width and pixels[row * mask_width + column]
            if active and run_start is None:
                run_start = column
            elif not active and run_start is not None:
                # Glyph tops face away from the front edge so labels read from the front.
                row_y = bottom + (mask_height - row - 1) * pixel_size
                _add_box(
                    triangles,
                    left + run_start * pixel_size,
                    row_y,
                    z - 0.15,
                    (column - run_start) * pixel_size,
                    pixel_size,
                    0.65,
                )
                run_start = None


def _add_slanted_text_mask(
    triangles, mask, left, bottom, base_height, bevel
):
    mask_width, mask_height, pixels = mask
    pixel_size = 1 / PIXELS_PER_MM
    face_length = math.hypot(base_height, bevel)
    # Emboss the glyphs along the outward normal of the slanted face.
    normal_y = -base_height / face_length
    normal_z = bevel / face_length

    def point(x, z, offset):
        return (
            x,
            bevel * z / base_height + normal_y * offset,
            z + normal_z * offset,
        )

    for row in range(mask_height):
        run_start = None
        for column in range(mask_width + 1):
            active = column < mask_width and pixels[row * mask_width + column]
            if active and run_start is None:
                run_start = column
            elif not active and run_start is not None:
                x0 = left + run_start * pixel_size
                x1 = left + column * pixel_size
                z1 = bottom + (mask_height - row) * pixel_size
                z0 = z1 - pixel_size
                vertices = (
                    point(x0, z0, 0),
                    point(x1, z0, 0),
                    point(x1, z1, 0),
                    point(x0, z1, 0),
                    point(x0, z0, 0.65),
                    point(x1, z0, 0.65),
                    point(x1, z1, 0.65),
                    point(x0, z1, 0.65),
                )
                for face in _BOX_FACES:
                    _add_quad(
                        triangles,
                        *(vertices[index] for index in face),
                    )
                run_start = None


def _add_slanted_front_text(
    triangles, club_name, metric, year, width, base_height, bevel
):
    name_max_height, details_max_height, line_gap = 4.4, 3.3, 0.4
    pixel_size = 1 / PIXELS_PER_MM
    block_height = name_max_height + line_gap + details_max_height
    top = (base_height + block_height) / 2

    name_mask = _render_text_mask(
        club_name, width - 8.0, name_max_height
    )
    name_height = name_mask[1] * pixel_size
    name_bottom = top - (name_max_height + name_height) / 2
    _add_slanted_text_mask(
        triangles,
        name_mask,
        (width - name_mask[0] * pixel_size) / 2,
        name_bottom,
        base_height,
        bevel,
    )

    metric_mask = _render_text_mask(
        metric, width * 0.68, details_max_height
    )
    year_mask = _render_text_mask(
        str(year), width * 0.18, details_max_height
    )
    detail_gap = 3.0
    metric_width = metric_mask[0] * pixel_size
    year_width = year_mask[0] * pixel_size
    group_width = metric_width + detail_gap + year_width
    details_top = top - name_max_height - line_gap
    details_height = max(metric_mask[1], year_mask[1]) * pixel_size
    details_bottom = details_top - (
        details_max_height + details_height
    ) / 2
    group_left = (width - group_width) / 2

    _add_slanted_text_mask(
        triangles,
        metric_mask,
        group_left,
        details_bottom + (details_height - metric_mask[1] * pixel_size) / 2,
        base_height,
        bevel,
    )
    _add_slanted_text_mask(
        triangles,
        year_mask,
        group_left + metric_width + detail_gap,
        details_bottom + (details_height - year_mask[1] * pixel_size) / 2,
        base_height,
        bevel,
    )


def _add_calendar_labels(
    triangles, year, grid_x, grid_y, x_pitch, y_pitch, base_height, bevel, language
):
    labels = CALENDAR_LABELS[language]
    year_start = date(year, 1, 1)
    first_weekday = (year_start.weekday() + 1) % 7
    month_center_y = bevel + (grid_y - bevel) / 2

    for month_index, label in enumerate(labels["months"], start=1):
        month_start = date(year, month_index, 1)
        next_month = (
            date(year + 1, 1, 1)
            if month_index == 12
            else date(year, month_index + 1, 1)
        )
        start_column = _week_column(month_start, year_start, first_weekday)
        end_column = (
            _week_column(date(year, 12, 31), year_start, first_weekday) + 1
            if month_index == 12
            else _week_column(next_month, year_start, first_weekday)
        )
        span = (end_column - start_column) * x_pitch
        _add_top_label(
            triangles,
            label,
            grid_x + (start_column + end_column) * x_pitch / 2,
            month_center_y,
            span - 0.8,
            min(4.0, grid_y - bevel - 1.0),
            base_height,
        )

    weekday_max_width = grid_x - 1.6
    for day_index, label in enumerate(labels["weekdays"]):
        row_from_front = len(labels["weekdays"]) - day_index - 1
        _add_top_label(
            triangles,
            label,
            grid_x / 2,
            grid_y + (row_from_front + 0.5) * y_pitch,
            weekday_max_width,
            min(3.4, y_pitch - 0.5),
            base_height,
        )


def _write_binary_stl(path, triangles):
    temporary_path = path.with_name(f".{path.name}.tmp")
    try:
        with open(temporary_path, "wb") as target:
            header = b"Club Skyline custom model"
            target.write(header.ljust(80, b"\0"))
            target.write(struct.pack("<I", len(triangles)))
            for a, b, c in triangles:
                ab = tuple(b[i] - a[i] for i in range(3))
                ac = tuple(c[i] - a[i] for i in range(3))
                normal = (
                    ab[1] * ac[2] - ab[2] * ac[1],
                    ab[2] * ac[0] - ab[0] * ac[2],
                    ab[0] * ac[1] - ab[1] * ac[0],
                )
                magnitude = math.sqrt(sum(component * component for component in normal))
                if magnitude == 0:
                    raise ValueError("Cannot write an STL containing a degenerate triangle.")
                normal = tuple(component / magnitude for component in normal)
                target.write(struct.pack("<12fH", *normal, *a, *b, *c, 0))
        temporary_path.replace(path)
    finally:
        if temporary_path.exists():
            temporary_path.unlink()


def generate_skyline_stls(
    slug, year, paths, club_name, language="en", show_base_text=True
):
    if language not in CALENDAR_LABELS:
        raise ValueError("language must be 'en' or 'pt'")
    if show_base_text and not club_name.strip():
        raise ValueError("club_name is required when base text is enabled")

    datasets = (
        ("flights_per_day", "flights"),
        ("hours_per_day", "flight-hours"),
    )
    year_start = date(year, 1, 1)
    first_weekday = (year_start.weekday() + 1) % 7
    week_count = _week_column(date(year, 12, 31), year_start, first_weekday) + 1
    x_pitch, y_pitch = 2.5, 2.5
    weekday_gutter, right_margin = 11.0, 3.0
    width = weekday_gutter + week_count * x_pitch + right_margin
    depth, base_height, bevel = 32.5, 10.0, 8.0
    column_width, column_depth = 2.0, 2.0
    grid_width, grid_depth = week_count * x_pitch, 7 * y_pitch
    grid_x = weekday_gutter
    grid_y = bevel + ((depth - bevel) - grid_depth) / 2
    output_dir = Path(paths["flights_per_day"]).parent

    prepared_datasets = [
        (output_suffix, _read_daily_values(paths[source_key], year))
        for source_key, output_suffix in datasets
    ]
    for output_suffix, daily_values in prepared_datasets:
        max_value = max(daily_values.values(), default=0.0)
        triangles = []
        _add_wedge_base(triangles, width, depth, base_height, bevel)
        if show_base_text:
            _add_slanted_front_text(
                triangles,
                club_name.strip(),
                CALENDAR_LABELS[language][output_suffix],
                year,
                width,
                base_height,
                bevel,
            )
        if max_value:
            for day, value in daily_values.items():
                if value <= 0:
                    continue
                day_offset = (day - date(year, 1, 1)).days
                week_index = (day_offset + first_weekday) // 7
                day_index = WEEKDAY_ROW_BY_PYTHON_WEEKDAY[day.weekday()]
                column_height = 2.5 + math.sqrt(value / max_value) * 22.5
                _add_box(
                    triangles,
                    grid_x + week_index * x_pitch,
                    grid_y + day_index * y_pitch,
                    base_height - 0.2,
                    column_width,
                    column_depth,
                    column_height + 0.2,
                )
        _add_calendar_labels(
            triangles,
            year,
            grid_x,
            grid_y,
            x_pitch,
            y_pitch,
            base_height,
            bevel,
            language,
        )
        output_path = output_dir / f"{slug}-{output_suffix}-{year}.stl"
        _write_binary_stl(output_path, triangles)
        print(f"Created {output_path}")
