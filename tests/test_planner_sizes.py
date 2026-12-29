"""What Python's own regexes, floats and integers guaranteed about task sizes and durations.

The Swift that reads and writes them (TaskSize.swift) is hand-written, so these pin the answers at
each branch and boundary: which characters count as a digit, a letter or a space, how halves round,
how a sum of decimals is added up, and what happens to numbers of any length.
"""

import re

import pytest
from hypothesis import given, strategies as st

from todoist_cli import planner
from todoist_cli.engine import EngineError

E_ACUTE = "e\N{COMBINING ACUTE ACCENT}"
ARABIC_30 = "\N{ARABIC-INDIC DIGIT THREE}\N{ARABIC-INDIC DIGIT ZERO}"
FULLWIDTH_15 = "\N{FULLWIDTH DIGIT ONE}\N{FULLWIDTH DIGIT FIVE}"
MATH_BOLD_2 = "\N{MATHEMATICAL BOLD DIGIT TWO}"
RUNNER = "\N{RUNNER}\N{EMOJI MODIFIER FITZPATRICK TYPE-4}"
FLAG = "\N{REGIONAL INDICATOR SYMBOL LETTER G}\N{REGIONAL INDICATOR SYMBOL LETTER B}"

# Letters outside ASCII that ignoring case makes equal to one of A-Z.
LETTERS_LIKE_ASCII = ["\N{LATIN SMALL LETTER LONG S}", "\N{KELVIN SIGN}",
                      "\N{LATIN CAPITAL LETTER I WITH DOT ABOVE}", "\N{LATIN SMALL LETTER DOTLESS I}"]


class TestTitleSize:
    @pytest.mark.parametrize("title, minutes", [
        ("0.5m", 0), ("1.5m", 2), ("2.5m", 2), ("3.5m", 4), ("1h0.5m", 60), ("1h1.5m", 62),
        ("0.49m", 0), ("0.51m", 1), ("0.025h", 2), ("0.075h", 4),
    ])
    def test_halves_round_to_the_even_minute(self, title, minutes):
        assert planner.title_size_minutes(title) == minutes

    @pytest.mark.parametrize("title, minutes", [
        # Added one after the other, these come to just over or just under the half.
        ("0.1m2.2m0.2m", 2), ("0.2m2.1m0.2m", 2), ("0.3m2.3m0.9m", 4), ("0.3m2.9m0.3m", 4), ("0.6m0.7m0.2m", 2),
    ])
    def test_a_sum_of_decimals_keeps_what_each_addition_loses(self, title, minutes):
        assert planner.title_size_minutes(title) == minutes

    @pytest.mark.parametrize("title, minutes", [
        ("30M", 30), ("2H", 120), ("1H30m", 90), ("30m1h", 90), ("1h1h1h", 180), ("0m", 0),
        ("1h 30m", 30),        # a gap starts a new run
        ("1h-30m", 30),
        ("1h30mx", 60),        # the second token isn't one, so the run is the first
        ("1h30", 60),
        ("5m 7", 5),
    ])
    def test_runs(self, title, minutes):
        assert planner.title_size_minutes(title) == minutes

    @pytest.mark.parametrize("title", [
        "", "30", "m", "h30", "30 m", "30s", "30min", "2hrs", "1.h", "1.5", "1.5.h", "v2h", "x1.5h", ".5h",
        "1.2.3h", "x1h30x", "30.m",
    ])
    def test_not_a_size(self, title):
        assert planner.title_size_minutes(title) is None

    @pytest.mark.parametrize("title, minutes", [("2h_", 120), ("2h2", 120), ("2h.", 120), ("[2h]", 120), ("1,5h", 300)])
    def test_only_a_letter_after_it_spoils_a_size(self, title, minutes):
        assert planner.title_size_minutes(title) == minutes

    def test_an_underscore_before_it_does_not(self):
        assert planner.title_size_minutes("_2h") == 120

    @pytest.mark.parametrize("before", ["\N{LATIN SMALL LETTER E WITH ACUTE}", "\N{CJK UNIFIED IDEOGRAPH-65E5}",
                                        "\N{SUPERSCRIPT TWO}", "\N{VULGAR FRACTION ONE HALF}", "\N{ROMAN NUMERAL FIVE}"])
    def test_any_letter_or_number_before_it_does(self, before):
        assert planner.title_size_minutes(f"{before}2h") is None

    @pytest.mark.parametrize("before", ["\N{COMBINING ACUTE ACCENT}", RUNNER, FLAG, "\N{EN DASH}", "\r"])
    def test_marks_and_emoji_before_it_are_not_letters(self, before):
        assert planner.title_size_minutes(f"a{before}2h") == 120

    @pytest.mark.parametrize("after", ["\N{COMBINING ACUTE ACCENT}", "\N{LATIN SMALL LETTER E WITH ACUTE}",
                                       "\N{CYRILLIC SMALL LETTER A}", RUNNER])
    def test_only_ascii_like_letters_after_it_count(self, after):
        assert planner.title_size_minutes(f"2h{after}") == 120

    @pytest.mark.parametrize("letter", LETTERS_LIKE_ASCII + ["a", "z", "A", "Z"])
    def test_letters_equal_to_ascii_ones_spoil_a_size(self, letter):
        assert planner.title_size_minutes(f"2h{letter}") is None
        assert planner.title_size_minutes(f"5m then 2h{letter}") == 5

    @pytest.mark.parametrize("after", ["@", "[", "`", "{"])  # next to A, Z, a and z in ASCII
    def test_characters_beside_the_letters_do_not(self, after):
        assert planner.title_size_minutes(f"2h{after}") == 120

    @pytest.mark.parametrize("title, minutes", [
        (f"{ARABIC_30}m", 30), (f"{FULLWIDTH_15}m", 15), (f"{MATH_BOLD_2}h", 120), (f"{MATH_BOLD_2}.5h", 150),
        (f"1.{FULLWIDTH_15}h", 69), (f"1{ARABIC_30}m", 130),
    ])
    def test_digits_of_any_script(self, title, minutes):
        assert planner.title_size_minutes(title) == minutes


class TestLongNumbers:
    @pytest.mark.parametrize("digits", [15, 16, 17, 18, 19, 20, 25, 100, 307])
    def test_a_long_run_of_digits_is_the_nearest_float(self, digits):
        number = ("123456789" * 40)[:digits]
        assert planner.title_size_minutes(f"{number}m") == int(float(number))
        assert planner.title_size_minutes(f"{number}h") == int(float(number) * 60)

    @pytest.mark.parametrize("number", [2**53 + 1, 2**60, 2**63 - 1, 2**63, 2**64, 2**64 + 2**12])
    def test_around_the_sizes_of_machine_integers(self, number):
        got = planner.title_size_minutes(f"{number}m")
        assert got == int(float(number)) and type(got) is int

    @pytest.mark.parametrize("title", ["9" * 309 + "m", "9" * 5000 + "h", "9" * 308 + "h", ("9" * 308 + "m") * 2])
    def test_too_large_for_a_float(self, title):
        with pytest.raises(OverflowError, match="^cannot convert float infinity to integer$"):
            planner.title_size_minutes(title)
        with pytest.raises(OverflowError, match="^cannot convert float infinity to integer$"):
            planner.explicit_size({"content": title})
        assert planner.title_size_minutes("5m") == 5

    def test_leading_zeros_and_long_decimals(self):
        assert planner.title_size_minutes("0" * 5000 + "7m") == 7
        assert planner.title_size_minutes("1." + "3" * 5000 + "h") == 80

    @pytest.mark.parametrize("digits", [309, 5000])
    def test_a_hint_too_large_to_read_is_still_replaced(self, digits):
        assert planner.with_size_hint(f"Write {'9' * digits}h now", 15) == "Write 15m now"


class TestWithSizeHint:
    @pytest.mark.parametrize("title, expected", [
        (f"{RUNNER} run 30m {FLAG}", f"{RUNNER} run 45m {FLAG}"),
        (f"{RUNNER}30m{FLAG}", f"{RUNNER}45m{FLAG}"),
        (f"Caf{E_ACUTE} 1h30m caf{E_ACUTE}", f"Caf{E_ACUTE} 45m caf{E_ACUTE}"),
        (f"Caf{E_ACUTE}2h", f"Caf{E_ACUTE}45m"),
        (f"2h\N{COMBINING ACUTE ACCENT} on", "45m\N{COMBINING ACUTE ACCENT} on"),
        ("a\r\n2h\r\nb", "a\r\n45m\r\nb"),
        (f"Read {ARABIC_30}m", "Read 45m"),
        ("_2h", "_45m"),
        ("5m walk, 2h drive", "5m walk, 45m drive"),
        (" 2h ", " 45m "),       # only a title without a hint is trimmed
        ("1h30m2h", "45m"),
    ])
    def test_replaces_only_the_last_run(self, title, expected):
        assert planner.with_size_hint(title, 45) == expected

    @pytest.mark.parametrize("letter", LETTERS_LIKE_ASCII)
    def test_appends_when_a_letter_follows_the_number(self, letter):
        assert planner.with_size_hint(f"2h{letter}", 45) == f"2h{letter} [45m]"

    @pytest.mark.parametrize("title, expected", [
        ("  Call  ", "Call [1h05m]"),
        ("\t\n ", "[1h05m]"),
        ("\x1c\x85Call\N{NO-BREAK SPACE}\N{IDEOGRAPHIC SPACE}\x1f", "Call [1h05m]"),
        ("\N{ZERO WIDTH SPACE}Call\N{ZERO WIDTH SPACE}", "\N{ZERO WIDTH SPACE}Call\N{ZERO WIDTH SPACE} [1h05m]"),
        ("Call \N{COMBINING ACUTE ACCENT}", "Call \N{COMBINING ACUTE ACCENT} [1h05m]"),
    ])
    def test_trims_the_title_it_appends_to(self, title, expected):
        assert planner.with_size_hint(title, 65) == expected

    @pytest.mark.parametrize("minutes", [0, -5])
    def test_nothing_left_is_written_as_zero(self, minutes):
        assert planner.with_size_hint("Call 2h", minutes) == "Call 0m"


class ContentUnread(dict):
    def get(self, key, default=None):
        assert key != "content", "a task with a duration must not have its title read"
        return super().get(key, default)


class TestExplicitSize:
    @pytest.mark.parametrize("amount, unit, expected", [
        (45, "minute", 45), ("30", "minute", 30), (30.7, "minute", 30), ("2", "day", 2880), (1.9, "day", 1440),
        (3, None, 3), (3, "Day", 3), (-2, "day", -2880), (-7, "minute", -7),
        ("0", "minute", 0), (0.5, "day", 0),  # not falsy, though it comes to 0
    ])
    def test_a_duration_wins_and_the_title_is_not_read(self, amount, unit, expected):
        task = ContentUnread(content="Call 2h", duration={"amount": amount, "unit": unit})
        assert planner.explicit_size(task) == expected

    def test_a_duration_without_a_unit_is_minutes(self):
        assert planner.explicit_size({"content": "Call 2h", "duration": {"amount": 20}}) == 20

    @pytest.mark.parametrize("duration", [None, {}, {"amount": None}, {"amount": 0, "unit": "day"}, {"amount": ""}])
    def test_an_empty_duration_leaves_it_to_the_title(self, duration):
        assert planner.explicit_size({"content": "Call 2h", "duration": duration}) == 120
        assert planner.explicit_size({"content": "Call", "duration": duration}) is None

    def test_no_duration_and_no_title(self):
        assert planner.explicit_size({}) is None
        assert planner.explicit_size({"content": "Call 1.5h"}) == 90

    def test_an_amount_that_is_not_a_number(self):
        with pytest.raises(ValueError, match="invalid literal"):
            planner.explicit_size({"duration": {"amount": "soon"}})

    def test_the_largest_amounts_are_exact(self):
        largest = 2**63 - 1
        assert planner.explicit_size({"duration": {"amount": largest}}) == largest
        assert planner.explicit_size({"duration": {"amount": largest // 1440, "unit": "day"}}) == largest // 1440 * 1440


class TestFormatMinutes:
    @pytest.mark.parametrize("minutes, expected", [
        (59, "59m"), (61, "1h01m"), (69, "1h09m"), (70, "1h10m"), (119, "1h59m"), (120, "2h"), (1500, "25h"),
        (-1, "0m"), (-60, "0m"), (-(2**63), "0m"), (2**63 - 1, "153722867280912930h07m"),
    ])
    def test_boundaries(self, minutes, expected):
        assert planner.format_minutes(minutes) == expected

    @given(st.integers(1, 10**9))
    def test_reads_back(self, minutes):
        assert planner.parse_minutes(planner.format_minutes(minutes)) == minutes


class TestParseMinutes:
    @pytest.mark.parametrize("text, expected", [
        ("0h", 0), ("0h0m", 0), ("1H5M", 65), ("0090m", 90), ("1h90m", 150), (" 30m\n", 30), ("\x1c0\N{NO-BREAK SPACE}", 0),
        (f"{ARABIC_30}m", 30), (f"{MATH_BOLD_2}h{FULLWIDTH_15}m", 135), ("0" * 4299 + "5m", 5),
    ])
    def test_reads(self, text, expected):
        assert planner.parse_minutes(text) == expected

    @pytest.mark.parametrize("text", [
        "", "  ", "00", "5", "h", "m", "hm", "h5m", "1h5", "1hm", "30m1h", "1h1h", "1m1m", "1h30m5", "1h 30m", "30 m",
        "1.5h", "-5m", "+5m", "30mx", "x30m", "\N{ARABIC-INDIC DIGIT ZERO}", "\N{SUPERSCRIPT TWO}m",
        "5\N{COMBINING ACUTE ACCENT}m", "5m\N{COMBINING ACUTE ACCENT}",
        "  it's \"half\" \\ an\thour \n", "a\\b", "it's", "caf" + E_ACUTE, "\N{ZERO WIDTH SPACE}5m", "\x00",
    ])
    def test_refuses_and_quotes_the_text_without_its_outer_spaces(self, text):
        with pytest.raises(ValueError, match=f"^{re.escape(f'can\'t parse duration: {text.strip()!r}')}$"):
            planner.parse_minutes(text)

    @pytest.mark.parametrize("text", ["9" * 4301 + "m", "0" * 4300 + "5h", "1h" + "0" * 4301 + "m"])
    def test_more_digits_than_python_reads(self, text):
        with pytest.raises(ValueError):
            planner.parse_minutes(text)

    def test_the_largest_length_is_exact(self):
        assert planner.parse_minutes(f"{2**63 - 1}m") == 2**63 - 1
        assert planner.parse_minutes("153722867280912930h7m") == 2**63 - 1


class TestPast64Bits:
    """Python's integers had no limit. Swift's do, and going past it is an error, never a crash or a wrong answer."""

    @pytest.mark.parametrize("minutes", [2**63, 2**64 + 5, -(2**63) - 1, 10**30])
    def test_minutes_to_write(self, minutes):
        with pytest.raises(EngineError, match="'minutes' is missing, out of range"):
            planner.format_minutes(minutes)
        with pytest.raises(EngineError, match="'minutes' is missing, out of range"):
            planner.with_size_hint("Call 2h", minutes)

    @pytest.mark.parametrize("amount, unit", [(2**63, "minute"), (2**64 + 5, "minute"), (2**63 // 1440 + 1, "day"),
                                              (-(2**63) // 1440 - 1, "day"), (2**62, "day")])
    def test_a_duration(self, amount, unit):
        with pytest.raises(EngineError, match="'amount' is missing, out of range"):
            planner.explicit_size({"duration": {"amount": amount, "unit": unit}})

    @pytest.mark.parametrize("text", [
        f"{2**63}m", f"{2**64 + 5}m", "9" * 100 + "h",
        f"{2**63 // 60 + 1}h",       # the hours alone
        f"{2**64 // 60 + 1}h1m",     # the hours, wrapping round to a small number
        "153722867280912930h8m",     # only with the minutes
        "9223372036854775810m",      # only at the last digit's place
    ])
    def test_a_length_to_read(self, text):
        with pytest.raises(ValueError, match=f"^can't parse duration: '{text}'$"):
            planner.parse_minutes(text)

    def test_the_engine_still_answers_after_a_number_no_float_holds(self):
        with pytest.raises(EngineError):
            planner.format_minutes(10**400)
        assert planner.format_minutes(90) == "1h30m"


def test_half_an_emoji_is_an_engine_error():
    # A lone surrogate can be in a Python string but not in the JSON the engine reads.
    with pytest.raises(EngineError):
        planner.title_size_minutes("\ud83d 2h")
    assert planner.title_size_minutes("2h") == 120
