"""Safety and geometry checks for the offline timetable OCR helper."""

from datetime import date

import pytest

from scripts.ocr_timetable import TSV_FIELDS, table_csv


def tsv(rows):
    """Build synthetic Tesseract word records with visible cell coordinates."""
    lines = ["\t".join(TSV_FIELDS)]
    for row_number, row in enumerate(rows):
        for column_number, (token, score) in enumerate(row):
            fields = [
                5,
                1,
                1,
                1,
                row_number + 1,
                column_number + 1,
                20 + column_number * 100,
                20 + row_number * 40,
                60,
                20,
                score,
                token,
            ]
            lines.append("\t".join(map(str, fields)))
    return "\n".join(lines)


HEADERS = ["Date", "fajr_begin", "isha_start"]
FIRST = date(2027, 1, 1)
ROWS = [
    [("2027-01-01", 99), ("06:10", 98), ("18:15", 99)],
    [("2027-01-02", 98), ("06:11", 97), ("-", 99)],
]


def test_recognises_explicit_dates_and_missing_marker():
    assert table_csv(tsv(ROWS), HEADERS, FIRST, 2) == (
        "Date,fajr_begin,isha_start\n2027-01-01,06:10,18:15\n"
        "2027-01-02,06:11,\n"
    )


def test_day_numbers_require_explicit_date_range():
    rows = [[("1", 99), *ROWS[0][1:]], [("2", 99), *ROWS[1][1:]]]
    assert "2027-01-02,06:11," in table_csv(tsv(rows), HEADERS, FIRST, 2, day_only=True)
    with pytest.raises(ValueError, match="date range"):
        table_csv(tsv(rows), HEADERS, date(2027, 1, 2), 2, day_only=True)


@pytest.mark.parametrize(
    ("rows", "message"),
    [
        ([ROWS[0]], "Missing or extra"),
        ([ROWS[0], ROWS[1][:-1]], "Missing or extra"),
        ([ROWS[0], [ROWS[1][0], ("06:11", 60), ROWS[1][2]]], "Low-confidence"),
        ([ROWS[0], [ROWS[1][0], ("26:11", 99), ROWS[1][2]]], "24-hour"),
        ([ROWS[0], [("2027-01-03", 99), *ROWS[1][1:]]], "date range"),
        ([ROWS[0], [ROWS[1][0], ("O6:11", 99), ROWS[1][2]]], "24-hour"),
    ],
)
def test_rejects_unreliable_recognition(rows, message):
    with pytest.raises(ValueError, match=message):
        table_csv(tsv(rows), HEADERS, FIRST, 2)


def test_rejects_shifted_columns():
    data = tsv(ROWS).replace(
        "\t120\t60\t60\t20\t97\t06:11",
        "\t165\t60\t60\t20\t97\t06:11",
    )
    with pytest.raises(ValueError, match="aligned"):
        table_csv(data, HEADERS, FIRST, 2)


def test_rejects_malformed_output_and_invalid_headers():
    with pytest.raises(ValueError, match="Unrecognised"):
        table_csv("invalid", HEADERS, FIRST, 2)
    with pytest.raises(ValueError, match="Invalid columns"):
        table_csv(tsv(ROWS), ["Date", "Date"], FIRST, 2)
