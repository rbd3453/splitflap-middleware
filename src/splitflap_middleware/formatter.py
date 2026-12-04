from __future__ import annotations

import unicodedata
from datetime import datetime

DEFAULT_CHARACTER_SET = " ABCDEFGHIJKLMNOPQRSTUVWXYZ$&#0123456789:.-?!"

_TYPOGRAPHIC_REPLACEMENTS = str.maketrans(
    {
        "\u2013": "-",
        "\u2014": "-",
        "\u2212": "-",
        "\u2026": "...",
        "\u00a0": " ",
        "\u2018": " ",
        "\u2019": " ",
        "\u201c": " ",
        "\u201d": " ",
        "\u00b0": "",
    }
)

_WEATHER_ABBREVIATIONS = (
    ("THUNDERSTORM", "T-STORM"),
    ("PARTLY CLOUDY", "PT CLDY"),
    ("MOSTLY CLOUDY", "MST CLDY"),
    ("MOSTLY CLEAR", "MST CLR"),
    ("RAIN SHOWERS", "SHOWERS"),
    ("SNOW SHOWERS", "SNOW"),
    ("OVERCAST", "OVRCST"),
    ("DRIZZLE", "DRIZL"),
)


def sanitize_text(text: str, character_set: str = DEFAULT_CHARACTER_SET) -> str:
    """Normalize and sanitize text to characters supported by the 45-char drum."""
    if not text:
        return ""
    cleaned = text.translate(_TYPOGRAPHIC_REPLACEMENTS)
    normalized = unicodedata.normalize("NFKD", cleaned)
    ascii_folded = "".join(ch for ch in normalized if unicodedata.category(ch) != "Mn")
    upper = ascii_folded.upper()
    allowed = set(character_set)
    return "".join(ch if ch in allowed else " " for ch in upper)


def _wrap_line(line: str, cols: int) -> list[str]:
    words = line.split()
    if not words:
        return [""]

    wrapped: list[str] = []
    current = ""
    for word in words:
        if len(word) > cols:
            if current:
                wrapped.append(current)
                current = ""
            for idx in range(0, len(word), cols):
                chunk = word[idx : idx + cols]
                if len(chunk) == cols:
                    wrapped.append(chunk)
                else:
                    current = chunk
            continue

        candidate = word if not current else f"{current} {word}"
        if len(candidate) <= cols:
            current = candidate
        else:
            wrapped.append(current)
            current = word

    if current:
        wrapped.append(current)
    return wrapped


def format_to_grid(
    text: str,
    rows: int = 1,
    cols: int = 3,
    character_set: str = DEFAULT_CHARACTER_SET,
) -> str:
    """Format text into an exact rows * cols string using the board character set."""
    rows = max(1, rows)
    cols = max(1, cols)

    if rows == 1:
        single = text.replace("\r\n", " ").replace("\r", " ").replace("\n", " ")
        sanitized = sanitize_text(single, character_set=character_set)
        return sanitized[:cols].ljust(cols, " ")

    normalized_lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    grid_rows: list[str] = []
    for raw_line in normalized_lines:
        sanitized_line = sanitize_text(raw_line, character_set=character_set)
        for wrapped_row in _wrap_line(sanitized_line, cols):
            grid_rows.append(wrapped_row[:cols].ljust(cols, " "))
            if len(grid_rows) >= rows:
                return "".join(grid_rows[:rows])

    while len(grid_rows) < rows:
        grid_rows.append(" " * cols)
    return "".join(grid_rows[:rows])


def format_weather(
    temp: float | int,
    condition: str,
    rows: int,
    cols: int,
    unit: str = "F",
    character_set: str = DEFAULT_CHARACTER_SET,
) -> str:
    """Format weather output cleanly for 1x3 and wider split-flap boards."""
    rounded = round(temp)
    temp_unit = f"{rounded}{unit.upper()}"
    total = max(1, rows) * max(1, cols)

    if total <= 3:
        compact = temp_unit if len(temp_unit) <= 3 else str(rounded)[:3]
        return format_to_grid(compact, rows, cols, character_set=character_set)

    cond_upper = sanitize_text(condition, character_set=character_set).strip()
    full_text = f"{temp_unit} {cond_upper}".strip()

    if rows == 1 and len(full_text) > cols:
        shortened = cond_upper
        for long_term, abbr in _WEATHER_ABBREVIATIONS:
            shortened = shortened.replace(long_term, abbr)
        candidate = f"{temp_unit} {shortened}".strip()
        if len(candidate) <= cols:
            full_text = candidate
        else:
            full_text = candidate[:cols]
    elif rows >= 2 and len(full_text) > cols:
        full_text = f"{temp_unit}\n{cond_upper}"

    return format_to_grid(full_text, rows, cols, character_set=character_set)


def format_clock(
    dt: datetime,
    rows: int,
    cols: int,
    use_24h: bool = False,
    character_set: str = DEFAULT_CHARACTER_SET,
) -> str:
    """Format local time for 1x3 and wider split-flap boards."""
    total = max(1, rows) * max(1, cols)
    if total <= 3:
        if use_24h:
            text = f"{dt.hour:02d}H"
        else:
            hour12 = dt.hour % 12 or 12
            ampm = "P" if dt.hour >= 12 else "A"
            if hour12 >= 10:
                text = f"{hour12}{ampm}"
            else:
                text = f"{hour12}{dt.minute:02d}"
        return format_to_grid(text, rows, cols, character_set=character_set)

    if use_24h:
        text = dt.strftime("%H:%M")
    else:
        hour12 = dt.hour % 12 or 12
        ampm = "PM" if dt.hour >= 12 else "AM"
        candidate = f"{hour12}:{dt.minute:02d} {ampm}"
        if rows == 1 and len(candidate) > cols:
            compact_ampm = "P" if dt.hour >= 12 else "A"
            short = f"{hour12}:{dt.minute:02d}{compact_ampm}"
            text = short if len(short) <= cols else f"{hour12}:{dt.minute:02d}"
        else:
            text = candidate

    return format_to_grid(text, rows, cols, character_set=character_set)


def format_sports(
    away_abbr: str,
    away_score: str | int,
    home_abbr: str,
    home_score: str | int,
    rows: int,
    cols: int,
    focus_team: str | None = None,
    character_set: str = DEFAULT_CHARACTER_SET,
) -> str:
    """Format live or final sports score for 1x3 and wider boards."""
    total = max(1, rows) * max(1, cols)
    away = sanitize_text(away_abbr, character_set=character_set).strip()
    home = sanitize_text(home_abbr, character_set=character_set).strip()

    if total <= 3:
        score_pair = f"{away_score}-{home_score}"
        if len(score_pair) <= 3:
            return format_to_grid(score_pair, rows, cols, character_set=character_set)
        team = sanitize_text(focus_team or home or away, character_set=character_set).strip()
        return format_to_grid(team[:3], rows, cols, character_set=character_set)

    single_line = f"{away} {away_score} {home} {home_score}".strip()
    if rows >= 2 and len(single_line) > cols:
        two_lines = f"{away} {away_score}\n{home} {home_score}"
        return format_to_grid(two_lines, rows, cols, character_set=character_set)
    return format_to_grid(single_line, rows, cols, character_set=character_set)


def format_flight(
    airline_code: str,
    callsign: str,
    details: str,
    rows: int,
    cols: int,
    character_set: str = DEFAULT_CHARACTER_SET,
) -> str:
    """Format nearby flight callsign/airline for 1x3 and wider boards."""
    total = max(1, rows) * max(1, cols)
    if total <= 3:
        code = sanitize_text(airline_code or callsign, character_set=character_set).strip()
        return format_to_grid(code[:3], rows, cols, character_set=character_set)

    text = f"{callsign} {details}".strip() if details else callsign
    return format_to_grid(text, rows, cols, character_set=character_set)
