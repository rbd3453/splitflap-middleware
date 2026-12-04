from __future__ import annotations

from datetime import datetime

from splitflap_middleware.formatter import (
    DEFAULT_CHARACTER_SET,
    format_clock,
    format_flight,
    format_sports,
    format_to_grid,
    format_weather,
    sanitize_text,
)


def test_default_character_set_is_45_chars_starting_with_space() -> None:
    assert len(DEFAULT_CHARACTER_SET) == 45
    assert DEFAULT_CHARACTER_SET[0] == " "


def test_sanitize_text_normalizes_and_strips_unsupported_chars() -> None:
    raw = "Café — 72°F… “Hello” [ok]!"
    cleaned = sanitize_text(raw)
    assert cleaned == "CAFE - 72F...  HELLO   OK !"
    assert all(ch in DEFAULT_CHARACTER_SET for ch in cleaned)


def test_format_to_grid_1x3_1x8_and_2x6() -> None:
    assert format_to_grid("hi", 1, 3) == "HI "
    assert format_to_grid("abcdef", 1, 3) == "ABC"
    assert format_to_grid("hello\nworld", 1, 8) == "HELLO WO"
    assert format_to_grid("hello world", 2, 6) == "HELLO WORLD "
    assert format_to_grid("hi\nbye", 2, 6) == "HI    BYE   "
    assert format_to_grid("abcdefghij", 2, 6) == "ABCDEFGHIJ  "


def test_provider_format_helpers_across_sizes() -> None:
    assert format_weather(72.4, "Clear", 1, 3) == "72F"
    # Check exact formatting for 1x8 and 2x6 weather
    w_1x8 = format_weather(72.4, "Clear", 1, 8)
    assert len(w_1x8) == 8
    assert w_1x8 == "72F CLEA"

    w_2x6 = format_weather(72.4, "Sunny", 2, 6)
    assert len(w_2x6) == 12
    assert w_2x6 == "72F   SUNNY "

    pm_10 = datetime(2026, 6, 1, 22, 28)
    am_9 = datetime(2026, 6, 1, 9, 30)
    assert format_clock(pm_10, 1, 3) == "10P"
    assert format_clock(am_9, 1, 3) == "930"
    assert format_clock(pm_10, 1, 3, use_24h=True) == "22H"
    assert format_clock(pm_10, 1, 8) == "10:28 PM"
    assert format_clock(pm_10, 1, 8, use_24h=True) == "22:28   "

    assert format_sports("KC", 3, "BUF", 2, 1, 3) == "3-2"
    assert format_sports("KC", 24, "BUF", 20, 1, 3, focus_team="KC") == "KC "
    assert format_sports("KC", 24, "BUF", 20, 2, 6) == "KC 24 BUF 20"

    assert format_flight("DAL", "DAL737", "ORD", 1, 3) == "DAL"
    assert format_flight("DAL", "DAL737", "ORD", 2, 6) == "DAL737ORD   "
