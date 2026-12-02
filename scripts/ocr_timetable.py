"""Local, opt-in OCR-to-CSV helper for cropped mosque timetable images.

The caller supplies the expected dates and physical column names. This tool
never updates Home Assistant or treats OCR results as approved source values.
"""

import argparse
import csv
import io
import re
import subprocess
import sys
from datetime import date, timedelta
from pathlib import Path
from statistics import median

MAX_IMAGE_BYTES = 4 * 1024 * 1024
MAX_TSV_BYTES = 2 * 1024 * 1024
MAX_PIXELS = 16_000_000
TIME = re.compile(r"(?:[01][0-9]|2[0-3]):[0-5][0-9]")
TSV_FIELDS = (
    "level",
    "page_num",
    "block_num",
    "par_num",
    "line_num",
    "word_num",
    "left",
    "top",
    "width",
    "height",
    "conf",
    "text",
)


def table_csv(
    tsv: str,
    headers: list[str],
    first_date: date,
    row_count: int,
    *,
    day_only: bool = False,
    confidence: int = 90,
) -> str:
    """Require a complete rectangular table of independently recognised cells."""
    if (
        not 2 <= len(headers) <= 32
        or headers[0] != "Date"
        or len(set(headers)) != len(headers)
        or any(
            not name.strip() or name != name.strip() or len(name) > 256
            for name in headers
        )
        or not 1 <= row_count <= 366
        or not 80 <= confidence <= 100
    ):
        raise ValueError("Invalid columns, row count or confidence threshold")
    if len(tsv.encode("utf-8")) > MAX_TSV_BYTES:
        raise ValueError("OCR output exceeds its size limit")
    reader = csv.DictReader(io.StringIO(tsv), delimiter="\t", quoting=csv.QUOTE_NONE)
    if tuple(reader.fieldnames or ()) != TSV_FIELDS:
        raise ValueError("Unrecognised OCR output")
    words = []
    for record in reader:
        if None in record or any(value is None for value in record.values()):
            raise ValueError("Malformed OCR output")
        if record["level"] != "5":
            continue
        token = record["text"].strip()
        if not token:
            continue
        x, y, w, h = (int(record[key]) for key in ("left", "top", "width", "height"))
        score = float(record["conf"])
        if not score >= confidence or score > 100:
            raise ValueError("Low-confidence OCR cell; recrop or transcribe manually")
        if record["page_num"] != "1" or min(x, y) < 0 or min(w, h) <= 0:
            raise ValueError("Invalid OCR cell geometry")
        words.append((x + w / 2, y + h / 2, h, token))
        if len(words) > row_count * len(headers):
            raise ValueError("Unexpected extra cells; crop to timetable data rows")
    if len(words) != row_count * len(headers):
        raise ValueError("Missing or extra OCR cells; no values inferred")

    # Group by visual vertical centres, not Tesseract's paragraph/line order.
    tolerance = median(word[2] for word in words) * 0.45
    rows = []
    for word in sorted(words, key=lambda item: item[1]):
        if not rows or word[1] - rows[-1][0][1] > tolerance:
            rows.append([])
        rows[-1].append(word)
    if len(rows) != row_count or any(len(row) != len(headers) for row in rows):
        raise ValueError("OCR rows do not form the expected rectangular grid")
    rows = [sorted(row) for row in rows]
    centres = [word[0] for word in rows[0]]
    spacing = min(b - a for a, b in zip(centres, centres[1:]))
    if spacing <= 0:
        raise ValueError("OCR columns overlap")

    output = io.StringIO(newline="")
    writer = csv.writer(output, lineterminator="\n")
    writer.writerow(headers)
    for offset, row in enumerate(rows):
        if any(
            abs(word[0] - centre) > spacing * 0.30 for word, centre in zip(row, centres)
        ):
            raise ValueError("OCR columns are not consistently aligned")
        expected = first_date + timedelta(days=offset)
        observed = row[0][3]
        if day_only:
            if (
                not re.fullmatch(r"[0-9]{1,2}", observed)
                or int(observed) != expected.day
            ):
                raise ValueError("OCR day does not match the supplied date range")
        elif observed != expected.isoformat():
            raise ValueError("OCR date does not match the supplied date range")
        cells = []
        for word in row[1:]:
            token = word[3]
            if token in {"-", "—"}:
                cells.append("")
            elif TIME.fullmatch(token):
                cells.append(token)
            else:
                raise ValueError(
                    "OCR cell is not a 24-hour HH:MM time or explicit dash"
                )
        writer.writerow([expected.isoformat(), *cells])
    return output.getvalue()


def image_tsv(path: Path) -> str:
    """Decode a bounded local image and invoke Tesseract without a shell."""
    from PIL import Image

    with path.open("rb") as stream:
        content = stream.read(MAX_IMAGE_BYTES + 1)
    if not content or len(content) > MAX_IMAGE_BYTES:
        raise ValueError("Image must be nonempty and no larger than 4 MiB")
    try:
        with Image.open(io.BytesIO(content), formats=["PNG", "JPEG"]) as image:
            if (
                image.width * image.height > MAX_PIXELS
                or getattr(image, "n_frames", 1) != 1
            ):
                raise ValueError(
                    "Image exceeds 16 megapixels or contains multiple frames"
                )
            # Re-encode pixels only; no original metadata is passed to the OCR engine.
            buffer = io.BytesIO()
            image.convert("RGB").save(buffer, format="PNG")
    except Image.DecompressionBombError as err:
        raise ValueError("Image exceeds safe decoding limits") from err
    result = subprocess.run(
        ["tesseract", "stdin", "stdout", "-l", "eng", "--psm", "6", "tsv"],
        input=buffer.getvalue(),
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        timeout=30,
        check=False,
    )
    if result.returncode or len(result.stdout) > MAX_TSV_BYTES:
        raise ValueError("OCR failed or exceeded its output limit")
    return result.stdout.decode("utf-8")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("image", type=Path)
    parser.add_argument(
        "--columns", required=True, help="Comma-separated names, Date first"
    )
    parser.add_argument("--first-date", required=True, type=date.fromisoformat)
    parser.add_argument("--rows", required=True, type=int)
    parser.add_argument("--day-only", action="store_true")
    args = parser.parse_args()
    try:
        result = table_csv(
            image_tsv(args.image),
            args.columns.split(","),
            args.first_date,
            args.rows,
            day_only=args.day_only,
        )
    except ImportError, OSError, ValueError, OverflowError, subprocess.TimeoutExpired:
        print(
            "OCR rejected the image or the local engine is unavailable. "
            "Check Pillow/Tesseract, crop, dates, columns and image quality. "
            "No CSV was generated.",
            file=sys.stderr,
        )
        return 1
    print(result, end="")
    print(
        "Unverified OCR: check every cell against the publication before import.",
        file=sys.stderr,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
