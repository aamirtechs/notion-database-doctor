"""Notion database audit CLI.

Reads a Notion database CSV export (Export, then
CSV, from a table, board, or list view, one row per
page) and audits it for the database rot Notion
itself never reports in one place: blank and
placeholder page titles, duplicate titles that break
relations and search, duplicate full rows from a
double import, open pages past their due date, open
pages with no assignee, stale open pages nobody has
edited in weeks, status and select values filed as
Done, done, and DONE, invalid emails, URLs, and
dates, words mixed into a numeric column, columns
that are entirely blank or hold one repeated value,
and a done checkbox that disagrees with the status.

A Notion schema is user-defined, so there are no
fixed column names to lean on. Header aliases detect
the fields that carry workflow meaning (title,
status, assignee, due date, created, last edited,
done checkbox, unique id), the first column is the
title column when no alias matches (or name another
one with --primary), and every column type is also
detected by sampling its values: email, url, date,
number, checkbox, multi-select, select, text, or
blank. A column that is mostly email addresses is
judged as an email column, a column that is mostly
dates as a date column, and so on, so the minority
values that break the pattern stand out.

Notion export quirks are handled as Notion writes
them: a date property with an end date exports as a
range such as "2026-12-20 to 2026-12-30" (the arrow
form Notion itself uses is accepted too) and the
range end is the due date; multi-select values are
comma joined inside one cell and are split back into
tags before variant checks; person columns export as
comma joined names; a checkbox exports as Yes or No
(true and false and tick marks are accepted too);
relation and rollup columns export as page titles or
plain values and are audited as the text or number
columns they read as.

Checks that cannot apply to this export, because a
field or a column type is absent, are named as
skipped in the report, so a narrow export never
reads as a clean full audit.

Each problem is a finding with a page label (the
title, or the row number when it is blank, or
"database" for a whole-file finding), a check code,
a severity (error or warning), and a message. Errors
are contradictions and badly recorded values;
warnings are patterns worth investigating. By
default the run exits 1 when any error is found;
--strict also fails on warnings, and --fail-on never
makes the run report only.

A bad row is reported as a finding and skipped, so
one bad row never crashes the run.

Zero dependencies, Python 3.9 or newer, standard
library only.

Usage:
    python3 notion_database_doctor.py examples/sample.csv --as-of 2026-12-27
    python3 notion_database_doctor.py database.csv --json --check
    python3 notion_database_doctor.py database.csv --primary Name --stale-days 14
    cat database.csv | python3 notion_database_doctor.py -
"""

import argparse
import csv
import io
import json
import re
import sys
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from urllib.parse import urlparse

__version__ = "1.0.0"
VERSION = __version__

DEFAULT_STALE_DAYS = 30
DEFAULT_BLANK_WARN = 50
DEFAULT_LONG_TEXT = 1000
DEFAULT_MAX_EXAMPLES = 5
# A date more than this many days after the audit
# date, or before this year, is almost always a typo
# (a swapped century, a year typed as 2046 for 2026).
FAR_FUTURE_DAYS = 3650
FAR_PAST_YEAR = 1950
# An open page at least this many days past its due
# date is flagged again as long overdue, on top of
# the overdue error.
LONG_OVERDUE_DAYS = 30
# A select-like column has at most this many distinct
# values, and distinct values stay a small share of
# the filled cells, the way a select property
# behaves. Long values are notes, not select options.
SELECT_MAX_DISTINCT = 12
SELECT_MAX_SHARE = 0.5
SELECT_MAX_LENGTH = 60

PLACEHOLDER_TITLES = ("untitled", "newpage", "newtask",
                      "none", "na", "test", "testing",
                      "tbd", "placeholder", "xxx",
                      "page", "task")

# Status classification. Notion status and select
# options are custom, so labels are classified by the
# words they carry. A label matching neither set is
# unknown and treated as open, never guessed done.
# Negated done words are checked first, so "Not done"
# reads as open. Archived and cancelled pages count
# as closed, the way a Notion board treats them.
STATUS_OPEN_WORDS = ("not done", "incomplete",
                     "unfinished", "in progress",
                     "doing", "to do", "todo",
                     "not started", "backlog", "new",
                     "open", "in review", "review",
                     "waiting", "blocked", "stuck",
                     "pending", "on hold", "paused",
                     "planned", "ready", "active")
STATUS_DONE_WORDS = ("done", "complete",
                     "completed", "finished",
                     "closed", "shipped", "resolved",
                     "archived", "launched",
                     "cancelled", "canceled",
                     "rejected", "delivered",
                     "published")
STUCK_WORDS = ("stuck", "blocked")

# Assignee values that mean nobody. Notion exports an
# empty person property as a blank cell, but re-saved
# files and imports write these words instead.
NO_PERSON = ("", "unassigned", "none", "-",
             "anonymous", "n/a", "na")

TRUE_WORDS = ("true", "yes", "y", "1", "checked", "x",
              "\u2713", "\u2714", "\u2611")
FALSE_WORDS = ("false", "no", "n", "0", "unchecked",
               "\u2610")

EMAIL_RE = re.compile(
    r"^[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}$")
# A plain number Notion would store as a number:
# optional sign, digits, optional decimal part.
PLAIN_NUMBER_RE = re.compile(r"^[+-]?(\d+(\.\d+)?|\.\d+)$")
# A number wearing formatting: currency symbols,
# thousands commas, a trailing percent, or accounting
# parentheses. Numeric in intent, text in the export.
FORMATTED_NUMBER_RE = re.compile(
    r"^\(?[$\u20ac\u00a3\u00a5]?\s*[+-]?\d{1,3}(,\d{3})+(\.\d+)?\)?%?$"
    r"|^\(?[$\u20ac\u00a3\u00a5]\s*[+-]?\d+(\.\d+)?\)?%?$"
    r"|^\(?[+-]?\d+(\.\d+)?%\)?$")
LEADING_ZERO_RE = re.compile(r"^0\d+$")
# Date-shaped text: digit groups split by a date
# separator, or a month name next to a day and year.
DATE_SHAPED_RE = re.compile(
    r"^\d{1,4}[-/.]\d{1,2}[-/.]\d{1,4}"
    r"([ T]\d{1,2}:\d{2}(:\d{2})?)?$"
    r"|^\d{1,2}[- ]?[A-Za-z]{3,9}[- ,]+\d{2,4}$"
    r"|^[A-Za-z]{3,9}[- ]+\d{1,2},?\s+\d{2,4}$"
    r"|^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}")
MONTH_WORDS = ("jan", "feb", "mar", "apr", "may", "jun",
               "jul", "aug", "sep", "oct", "nov", "dec",
               "january", "february", "march", "april",
               "june", "july", "august", "september",
               "october", "november", "december")
# A Notion date range joins start and end with an
# arrow; re-saved files write "to" or a spaced hyphen.
RANGE_SPLIT_RE = re.compile(
    r"\s*(?:\u2192|->)\s*|\s+to\s+|\s+-\s+",
    flags=re.IGNORECASE)

TIMESTAMP_FORMATS = (
    "%Y-%m-%dT%H:%M:%S",
    "%Y-%m-%d %H:%M:%S",
    "%Y-%m-%d %H:%M",
    "%Y-%m-%d",
    "%d/%b/%y %I:%M %p",
    "%d/%b/%Y %I:%M %p",
    "%d/%b/%y %H:%M",
    "%d/%b/%Y %H:%M",
    "%d/%b/%y",
    "%d/%b/%Y",
    "%d %b %Y %H:%M",
    "%d %b %Y",
    "%b %d %Y %I:%M %p",
    "%b %d %Y %H:%M",
    "%b %d %Y",
    "%B %d %Y %I:%M %p",
    "%B %d %Y",
    "%d %B %Y",
    "%b %d",
    "%d %b",
    "%Y/%m/%d %H:%M",
    "%Y/%m/%d",
    "%d/%m/%Y %H:%M",
    "%m/%d/%Y %H:%M",
    "%d/%m/%Y",
    "%m/%d/%Y",
    "%d-%m-%Y",
    "%m-%d-%Y",
    "%d.%m.%Y",
    "%Y.%m.%d",
)

# Canonical field -> accepted header spellings.
# Headers are matched case-insensitively after
# underscores, hyphens, slashes, colons, and
# parentheses are folded to spaces and repeated
# spaces collapsed, so "Last edited time",
# "last_edited", and "LAST-EDITED" all match. The
# plain "date" spelling is read as the due date,
# which is what a Date property on a task database
# holds. A field may match several columns at once;
# the first non-empty scalar value wins.
FIELD_HEADERS = {
    "title": ("name", "title", "page", "page title",
              "task", "task name", "item", "item name"),
    "status": ("status", "state", "stage",
               "task status"),
    "assignee": ("assignee", "assignees", "owner",
                 "person", "people", "assigned to",
                 "responsible", "assigned"),
    "due": ("due date", "due", "deadline", "date",
            "due on", "target date", "end date",
            "ship date"),
    "created": ("created", "created time",
                "created at", "date created",
                "creation date", "created on",
                "created by date"),
    "edited": ("last edited", "last edited time",
               "last edited at", "updated",
               "updated at", "date updated",
               "last updated", "last modified",
               "modified", "modified at"),
    "completed": ("completed", "completed at",
                  "date completed", "completion date",
                  "done date", "date done",
                  "finished date", "closed date",
                  "date closed"),
    "done_box": ("done", "complete", "is done", "finished", "checkbox"),
    "page_id": ("id", "unique id", "page id",
                "task id", "item id", "notion id"),
}

# Checks switched off when a field or a column type
# is absent, named for the skipped-checks note in
# the report.
SKIPPED_BY_FIELD = (
    ("status", "status checks (no Status column)"),
    ("assignee", "unassigned checks (no Assignee "
                 "or Owner column)"),
    ("due", "overdue and due date checks (no Due "
            "Date or Date column)"),
    ("edited", "stale checks (no Last Edited "
               "column)"),
    ("created", "created date checks (no Created "
                "column)"),
    ("done_box", "done checkbox checks (no Done "
                 "checkbox column)"),
    ("page_id", "unique id checks (no ID column)"),
)
SKIPPED_BY_TYPE = {
    "email": "invalid email checks (no email-shaped "
             "column)",
    "url": "broken URL checks (no URL-shaped column)",
    "number": "text-in-numeric-column checks "
              "(no numeric column)",
    "select": "select case and near-duplicate checks "
              "(no select-like column)",
    "multi-select": "multi-select tag checks "
                    "(no multi-select column)",
}


class Finding:
    """One audit finding for one page.

    record is the page title (or the row number when
    it is blank, or "database" for a whole-file
    finding); code is the check code, for example
    "overdue-open".
    """

    def __init__(self, record, code, severity, message,
                 line=None):
        self.record = record
        self.code = code
        self.severity = severity
        self.message = message
        self.line = line

    def as_dict(self):
        """Return the finding as a plain dict."""
        return {"record": self.record, "code": self.code,
                "severity": self.severity,
                "message": self.message}

    def __str__(self):
        return "%s [%s] %s: %s" % (self.severity.upper(),
                                   self.code, self.record,
                                   self.message)


def parse_timestamp(text):
    """Parse a timestamp string into an aware datetime, or None.

    Accepts ISO 8601 with or without a timezone (a
    trailing Z is handled) plus the date forms
    Notion exports and spreadsheet round trips
    produce, such as December 27, 2026 and
    27/12/2026. A naive timestamp is read as UTC.
    Returns None for an empty string or a value that
    matches no known format, so callers can report
    it instead of crashing.
    """
    if text is None:
        return None
    text = text.strip()
    if not text:
        return None
    candidate = text.replace(",", " ")
    candidate = " ".join(candidate.split())
    iso_candidate = text
    if iso_candidate.endswith(("Z", "z")):
        iso_candidate = iso_candidate[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(iso_candidate)
    except ValueError:
        parsed = None
    if parsed is None:
        for fmt in TIMESTAMP_FORMATS:
            try:
                parsed = datetime.strptime(candidate, fmt)
                break
            except ValueError:
                continue
    if parsed is None:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed


def parse_date_range(text):
    """Parse a date cell into (start, end), or None.

    A Notion date property with an end date exports
    as a range: the arrow form Notion writes, or
    "2026-12-20 to 2026-12-30", or a spaced hyphen
    from a re-saved file. A single date reads as
    start and end on that day. When only the end
    carries a year, the start borrows it, stepping
    back a year when that would put the start after
    the end, so "Dec 28 to Jan 4, 2027" starts in
    2026. Returns None for an empty string or a
    value that does not parse.
    """
    if text is None:
        return None
    cleaned = " ".join(text.strip().split())
    if not cleaned:
        return None
    parts = RANGE_SPLIT_RE.split(cleaned)
    parts = [part.strip() for part in parts if part.strip()]
    if len(parts) == 1:
        single = parse_timestamp(parts[0])
        if single is None:
            return None
        return (single, single)
    if len(parts) != 2:
        return None
    start = parse_timestamp(parts[0])
    end = parse_timestamp(parts[1])
    if end is None:
        return None
    if start is None:
        start = parse_timestamp(
            "%s %d" % (parts[0], end.year))
        if start is None:
            return None
        if start > end:
            try:
                start = start.replace(year=end.year - 1)
            except ValueError:
                return None
    elif not re.search(r"\d{4}", parts[0]):
        # A yearless start parsed into year 1900 by
        # the month day formats; move it to the end
        # year, or the year before across New Year.
        try:
            start = start.replace(year=end.year)
        except ValueError:
            return None
        if start > end:
            try:
                start = start.replace(year=end.year - 1)
            except ValueError:
                return None
    return (start, end)


def normalize_header(name):
    """Normalize a header cell for alias matching."""
    cleaned = name.strip().lower().lstrip("\ufeff")
    for char in "_-()/:.?":
        cleaned = cleaned.replace(char, " ")
    return " ".join(cleaned.split())


def normalize_value(text):
    """Normalize a value for duplicate comparison.

    Lowercases and drops every character that is not
    a letter or digit, so "Apollo Website",
    "APOLLO WEBSITE!", and "apollo-website" all
    normalize the same way.
    """
    if text is None:
        return ""
    return "".join(char for char in text.strip().lower()
                   if char.isalnum())


def is_placeholder_title(text):
    """Return True when a title is a bare placeholder."""
    return normalize_value(text) in PLACEHOLDER_TITLES


def _clean_label(text):
    """Lowercase a label and fold separators to spaces."""
    if text is None:
        return ""
    return " ".join(text.strip().lower()
                    .replace("-", " ")
                    .replace("_", " ").split())


def classify_status(text):
    """Classify a status label as open, done, or unknown.

    Custom labels are matched on the words they
    carry, so "In progress", "Blocked", and "Done"
    classify the way a human would read them. A
    blank label is "missing"; anything else
    unrecognised is "unknown" and treated as open,
    because a custom Notion status option is an open
    option unless it is a done one.
    """
    cleaned = _clean_label(text)
    if not cleaned:
        return "missing"
    for word in STATUS_OPEN_WORDS:
        if word in cleaned:
            return "open"
    for word in STATUS_DONE_WORDS:
        if word in cleaned:
            return "done"
    return "unknown"


def is_stuck_status(text):
    """Return True when a status label reads stuck or blocked."""
    cleaned = _clean_label(text)
    return any(word in cleaned for word in STUCK_WORDS)


def split_list_cell(text):
    """Split a comma joined cell into values.

    Multi-select tags and person names are comma
    joined in one cell in a Notion export.
    Semicolons split too, for exports that were
    re-saved by hand.
    """
    if text is None:
        return []
    return [item.strip()
            for item in re.split(r"[;,]", text)
            if item.strip()]


def person_is_missing(text):
    """Return True when an assignee value is nobody."""
    if text is None:
        return True
    people = split_list_cell(text)
    if not people:
        return True
    return all(person.strip().lower() in NO_PERSON
               for person in people)


def is_valid_email(text):
    """Return True for a plainly valid email address."""
    return bool(EMAIL_RE.match(text.strip()))


def is_valid_url(text):
    """Return True for a plainly valid web address.

    A scheme of http or https and a host with a dot
    and a real-looking top level domain. Anything
    else (a missing scheme, spaces, a bare word) is
    a broken link waiting to be clicked.
    """
    cleaned = text.strip()
    if not cleaned or " " in cleaned:
        return False
    parsed = urlparse(cleaned)
    if parsed.scheme not in ("http", "https"):
        return False
    host = parsed.netloc.split("@")[-1].split(":")[0]
    if "." not in host:
        return False
    tld = host.rsplit(".", 1)[-1]
    return len(tld) >= 2 and tld.isalpha()


def looks_like_url(text):
    """Return True when a value aims to be a web address."""
    cleaned = text.strip().lower()
    return ("://" in cleaned
            or cleaned.startswith(("www.", "http", "ftp."))
            or bool(re.match(
                r"^[a-z0-9-]+(\.[a-z0-9-]+)+(/\S*)?$",
                cleaned)))


def looks_like_date(text):
    """Return True when a value aims to be a date or range."""
    cleaned = text.strip()
    if parse_date_range(cleaned) is not None:
        return True
    if DATE_SHAPED_RE.match(cleaned):
        return True
    lowered = cleaned.lower()
    return (any(word in lowered for word in MONTH_WORDS)
            and any(char.isdigit() for char in cleaned))


def date_format_family(text):
    """Name the format family a date value is written in.

    Two families in one column (ISO dates next to
    slash dates, say) mean the column was filled from
    more than one source and sorts and filters will
    misread half of it. A range reads by its start.
    """
    cleaned = text.strip()
    parts = RANGE_SPLIT_RE.split(cleaned)
    if parts:
        cleaned = parts[0].strip()
    if re.match(r"^\d{4}-\d{2}-\d{2}", cleaned):
        return "ISO (YYYY-MM-DD)"
    if "/" in cleaned:
        return "slash (D/M/YYYY or M/D/YYYY)"
    if re.match(r"^\d{1,2}\.\d{1,2}\.\d{2,4}", cleaned) \
            or re.match(r"^\d{4}\.\d{1,2}\.\d{1,2}", cleaned):
        return "dotted"
    if any(word in cleaned.lower() for word in MONTH_WORDS):
        return "month name"
    if re.match(r"^\d{1,2}-\d{1,2}-\d{2,4}", cleaned):
        return "dashed (D-M-YYYY or M-D-YYYY)"
    return "other"


def is_plain_number(text):
    """Return True for a bare number with no formatting."""
    return bool(PLAIN_NUMBER_RE.match(text.strip()))


def is_formatted_number(text):
    """Return True for a number wearing text formatting.

    Currency symbols, thousands commas, a trailing
    percent, or accounting parentheses: numeric in
    intent, but text in the export, so rollups and
    sorts treat it as a string.
    """
    cleaned = text.strip()
    if is_plain_number(cleaned):
        return False
    return bool(FORMATTED_NUMBER_RE.match(cleaned))


def parse_checkbox(text):
    """Parse a checkbox cell, returning True, False, or None.

    Notion exports a checkbox property as Yes or No.
    True and false, checked and unchecked, and tick
    marks from re-saved files are accepted too. None
    means the value reads as neither.
    """
    cleaned = text.strip().lower()
    if cleaned in TRUE_WORDS:
        return True
    if cleaned in FALSE_WORDS:
        return False
    return None


def looks_like_multi_select(values):
    """Return True when filled values read as tag lists.

    At least half the filled cells hold a comma, and
    every comma joined token is short, the way a
    multi-select property exports. A notes column
    with commas inside long sentences does not
    qualify.
    """
    filled = [value.strip() for value in values
              if value.strip()]
    if len(filled) < 4:
        return False
    joined = [value for value in filled if "," in value]
    if len(joined) * 2 < len(filled):
        return False
    for value in filled:
        if len(value) > 120:
            return False
        for token in split_list_cell(value):
            if len(token) > 40 or len(token.split()) > 4:
                return False
    return True


def value_shape(text):
    """Classify one filled cell by its shape.

    Returns one of email, url, date, number,
    checkbox, or text. A value that aims at a shape
    but misses it (an email with no dot in the
    domain, a date with month 13) still counts
    toward that shape, so a column of mostly good
    values with a few broken ones detects as that
    type and the broken ones become findings.
    """
    cleaned = text.strip()
    if not cleaned:
        return "blank"
    if "@" in cleaned and " " not in cleaned:
        return "email"
    if is_plain_number(cleaned) \
            or is_formatted_number(cleaned):
        return "number"
    if looks_like_date(cleaned):
        return "date"
    if looks_like_url(cleaned):
        return "url"
    if parse_checkbox(cleaned) is not None:
        return "checkbox"
    return "text"


def detect_column_type(values):
    """Detect a column type by sampling its filled values.

    The first typed shape covering at least half the
    filled cells wins. Failing that, a column of
    short comma joined tag lists reads as
    multi-select, a column with few distinct short
    values reads as a select property, and anything
    else is text. An all-blank column is "blank".
    """
    filled = [value.strip() for value in values
              if value.strip()]
    if not filled:
        return "blank"
    shapes = Counter(value_shape(value) for value in filled)
    for kind in ("email", "url", "date", "number",
                 "checkbox"):
        if shapes.get(kind, 0) * 2 >= len(filled) \
                and shapes.get(kind, 0) >= 1:
            # A lone 1 or 0 in a text column is not
            # a checkbox column; demand company for
            # the ambiguous one character spellings.
            if kind == "checkbox" and len(filled) < 3 \
                    and all(value.lower() in
                            ("1", "0", "x", "y", "n")
                            for value in filled):
                continue
            return kind
    if looks_like_multi_select(filled):
        return "multi-select"
    distinct = set(filled)
    longest = max(len(value) for value in filled)
    if len(distinct) <= SELECT_MAX_DISTINCT \
            and len(distinct) <= SELECT_MAX_SHARE * len(filled) \
            and longest <= SELECT_MAX_LENGTH \
            and len(filled) >= 4:
        return "select"
    return "text"


def default_opts():
    """Return the default audit options."""
    return {
        "primary": None,
        "stale_days": DEFAULT_STALE_DAYS,
        "blank_warn": DEFAULT_BLANK_WARN,
        "long_text": DEFAULT_LONG_TEXT,
        "max_examples": DEFAULT_MAX_EXAMPLES,
        "delimiter": ",",
        "verbose": False,
    }


def _field_columns(header):
    """Map canonical fields to column indexes for a header row."""
    normalized = [normalize_header(name) for name in header]
    columns = {}
    for field, spellings in FIELD_HEADERS.items():
        indexes = []
        for spelling in spellings:
            indexes.extend(
                index for index, name in enumerate(normalized)
                if name == spelling)
        if indexes:
            columns[field] = sorted(set(indexes))
    return columns, normalized


def parse_csv_text(text, as_of, opts=None):
    """Parse CSV text and return (records, findings)."""
    if opts is None:
        opts = default_opts()
    reader = csv.reader(
        io.StringIO(text),
        delimiter=opts["delimiter"]
    )
    return _parse_reader(reader, "<text>", as_of, opts)


def parse_csv(path, as_of, opts=None):
    """Parse a Notion database CSV export.

    Returns (records, findings). Rows with the wrong
    number of fields are reported and skipped, never
    a crash. A UTF-8 BOM header is handled. The path
    "-" reads from stdin. The title column is the
    --primary column when named, else the first
    column matching a title alias, else the first
    column.
    """
    if opts is None:
        opts = default_opts()
    encoding = opts.get("encoding")
    if path == "-" and encoding is None:
        reader = csv.reader(
            sys.stdin,
            delimiter=opts["delimiter"]
        )
        return _parse_reader(reader, "stdin", as_of, opts)
    try:
        if path == "-":
            if not hasattr(sys.stdin, "buffer"):
                raise ValueError("--encoding needs binary stdin")
            handle = io.TextIOWrapper(
                sys.stdin.buffer,
                encoding=encoding,
                newline=""
            )
        else:
            handle = open(
                path,
                newline="",
                encoding="utf-8-sig" if encoding is None else encoding
            )
    except LookupError as exc:
        raise ValueError(
            "invalid --encoding %r: %s" % (encoding, exc)
        ) from exc
    except OSError as exc:
        raise ValueError("cannot read %s: %s" % (path, exc))
    try:
        source = "stdin" if path == "-" else path
        reader = csv.reader(
            handle,
            delimiter=opts["delimiter"]
        )
        return _parse_reader(reader, source, as_of, opts)
    finally:
        if path == "-":
            handle.detach()
        else:
            handle.close()


def _parse_reader(reader, source, as_of, opts):
    """Parse rows from a csv reader into records and findings."""
    if opts is None:
        opts = default_opts()
    findings = []
    records = []
    try:
        header = next(reader)
    except StopIteration:
        raise ValueError("%s is empty, no header row found"
                         % source)
    except csv.Error as exc:
        raise ValueError("%s is not a readable CSV file: %s"
                         % (source, exc))
    header = [name.strip().lstrip("\ufeff")
              for name in header]
    if not header or all(not name for name in header):
        raise ValueError(
            "%s has no header row, so it does not look "
            "like a Notion database export" % source)
    columns, _ = _field_columns(header)
    if opts.get("primary"):
        wanted = normalize_header(opts["primary"])
        matches = [index for index, name in enumerate(header)
                   if normalize_header(name) == wanted]
        if not matches:
            raise ValueError(
                "%s has no column named %r for --primary "
                "(columns are: %s)"
                % (source, opts["primary"],
                   ", ".join(name or "(blank)"
                             for name in header)))
        title_index = matches[0]
    elif "title" in columns:
        title_index = columns["title"][0]
    else:
        title_index = 0
    # Header hygiene: a duplicated or blank column
    # name makes every downstream mapping guesswork.
    seen_headers = {}
    for index, name in enumerate(header):
        if not name:
            findings.append(Finding(
                "database", "blank-column-name", "warning",
                "column %d has a blank name, so imports "
                "and scripts cannot address it by name"
                % (index + 1)))
            continue
        key = normalize_header(name)
        if key in seen_headers:
            findings.append(Finding(
                "database", "duplicate-column-name",
                "error",
                "column name %r appears more than once "
                "(columns %d and %d), so imports mapping "
                "by name will silently pick one"
                % (name, seen_headers[key] + 1, index + 1)))
        else:
            seen_headers[key] = index

    def cell(row, field):
        """First non-empty scalar value across repeats."""
        for index in columns.get(field, []):
            value = row[index].strip()
            if value:
                return value
        return ""

    for line_number, row in enumerate(reader, start=2):
        if not row:
            continue
        if len(row) != len(header):
            findings.append(Finding(
                "row %d" % line_number, "malformed-row",
                "error",
                "row has %d fields but the header has %d, "
                "so the row was skipped"
                % (len(row), len(header)),
                line=line_number))
            continue
        title = row[title_index].strip()
        label = title or "row %d" % line_number
        record = {
            "label": label,
            "title": title,
            "title_index": title_index,
            "headers": header,
            "values": row,
            "line": line_number,
            "status": cell(row, "status"),
            "assignee": cell(row, "assignee"),
            "due_raw": cell(row, "due"),
            "created_raw": cell(row, "created"),
            "edited_raw": cell(row, "edited"),
            "completed_raw": cell(row, "completed"),
            "done_box_raw": cell(row, "done_box"),
            "page_id": cell(row, "page_id"),
        }
        record["status_class"] = classify_status(
            record["status"])
        for field in FIELD_HEADERS:
            record["has_%s_column" % field] = \
                field in columns
        records.append(record)
    return records, findings


def column_values(records, index):
    """Return every cell in one column, in row order."""
    return [record["values"][index] for record in records]


def _parsed_range(raw):
    """Parse a raw date cell into (start, end) or (None, None)."""
    if not raw:
        return (None, None)
    parsed = parse_date_range(raw)
    if parsed is None:
        return (None, None)
    return parsed


def audit(records, as_of, opts=None):
    """Audit parsed records and return findings."""
    if opts is None:
        opts = default_opts()
    findings = []
    if not records:
        return findings
    header = records[0]["headers"]
    title_index = records[0]["title_index"]
    title_name = header[title_index] or "title"
    columns, _ = _field_columns(header)
    types = [detect_column_type(column_values(records, index))
             for index in range(len(header))]
    skipped = []
    for field, note in SKIPPED_BY_FIELD:
        if field not in columns:
            skipped.append(note)
    for kind, note in SKIPPED_BY_TYPE.items():
        if kind not in types:
            skipped.append(note)
    for record in records:
        record["column_types"] = types
        record["skipped_checks"] = skipped

    def add(record, code, severity, message):
        findings.append(Finding(record["label"], code,
                                severity, message,
                                line=record["line"]))

    def add_base(code, severity, message):
        findings.append(Finding("database", code, severity,
                                message))

    # Resolve each page's workflow state once: due
    # range end, created, last edited, done checkbox,
    # and whether the page counts as done. A page is
    # done when its status reads as done; with no
    # status column, a ticked done checkbox decides;
    # with neither, a completed date decides; with
    # none of the three, every page reads as open.
    for record in records:
        due_start, due_end = _parsed_range(record["due_raw"])
        record["due_start"] = due_start
        record["due"] = due_end
        record["created"] = _parsed_range(
            record["created_raw"])[0]
        record["edited"] = _parsed_range(
            record["edited_raw"])[0]
        record["completed"] = _parsed_range(
            record["completed_raw"])[0]
        record["done_box"] = parse_checkbox(
            record["done_box_raw"]) \
            if record["done_box_raw"] else None
        if record["has_status_column"]:
            record["is_done"] = \
                record["status_class"] == "done"
        elif record["has_done_box_column"]:
            record["is_done"] = record["done_box"] is True
        elif record["has_completed_column"]:
            record["is_done"] = \
                record["completed"] is not None
        else:
            record["is_done"] = False

    # Title checks. The title is the page's name in
    # relations, search, and every linked view, so a
    # blank, placeholder, or duplicated one breaks
    # all three. Placeholder titles are warned once
    # each and kept out of the duplicate check, so a
    # database full of Untitled pages does not also
    # draw a duplicate error per page.
    first_title = {}
    for record in records:
        title = record["title"]
        if not title:
            if all(not value.strip()
                   for value in record["values"]):
                add(record, "empty-page", "warning",
                    "page is blank in every column, so "
                    "it inflates counts and exports as "
                    "a ghost row")
            else:
                add(record, "blank-title", "error",
                    "title column %r is blank, so the "
                    "page has no name in relations, "
                    "search, or linked views"
                    % title_name)
            continue
        if is_placeholder_title(title):
            add(record, "placeholder-title", "warning",
                "title %r is a bare placeholder, so "
                "the page cannot be told apart from "
                "unfinished work" % title)
            continue
        if LEADING_ZERO_RE.match(title):
            add(record, "title-leading-zero", "warning",
                "title %r is a number with leading "
                "zeros stored as text, so a "
                "spreadsheet round trip will strip "
                "the zeros and break lookups" % title)
        key = " ".join(title.lower().split())
        original = first_title.get(key)
        if original is None:
            first_title[key] = record
        else:
            add(record, "duplicate-title", "error",
                "title %r duplicates row %d, so "
                "relations and search cannot tell "
                "the two pages apart"
                % (title, original["line"]))

    # Duplicate full rows: every cell identical to an
    # earlier page, the classic double import.
    first_row = {}
    for record in records:
        key = tuple(value.strip()
                    for value in record["values"])
        if all(not value for value in key):
            continue
        original = first_row.get(key)
        if original is None:
            first_row[key] = record
        else:
            add(record, "duplicate-row", "error",
                "row is identical in every column to "
                "row %d, so the page was imported or "
                "pasted twice" % original["line"])

    # Unique id checks, when an ID property exported.
    if records[0]["has_page_id_column"]:
        first_id = {}
        for record in records:
            page_id = record["page_id"]
            if not page_id:
                if record["title"]:
                    add(record, "blank-id", "warning",
                        "page has no unique id, so "
                        "imports and syncs cannot "
                        "match it to the same page "
                        "twice")
                continue
            original = first_id.get(page_id)
            if original is None:
                first_id[page_id] = record
            else:
                add(record, "duplicate-id", "error",
                    "unique id %r duplicates row %d, "
                    "so a sync keyed on the id will "
                    "merge two pages into one"
                    % (page_id, original["line"]))

    # Per-page workflow checks.
    for record in records:
        if not record["title"] and all(
                not value.strip()
                for value in record["values"]):
            continue
        is_open = not record["is_done"]
        created = record["created"]
        edited = record["edited"]
        due = record["due"]

        if record["has_status_column"] \
                and record["status_class"] == "missing":
            add(record, "missing-status", "warning",
                "page has no status, so it reads as "
                "open in every board view")
        if is_open and is_stuck_status(record["status"]):
            add(record, "stuck-open", "warning",
                "page sits at status %r, so it is "
                "blocked work that needs an unblock "
                "decision, not another week"
                % record["status"])

        # Done checkbox against status. Only judged
        # when both columns exist and the status is
        # set, so a missing status is one warning,
        # not two.
        if record["has_status_column"] \
                and record["has_done_box_column"] \
                and record["status_class"] != "missing" \
                and record["done_box"] is not None:
            if record["done_box"] and is_open:
                add(record, "done-checkbox-open-status",
                    "warning",
                    "done checkbox is ticked but "
                    "status %r is still open, so the "
                    "checkbox view and the board view "
                    "disagree" % record["status"])
            if not record["done_box"] \
                    and record["is_done"]:
                add(record, "done-status-unchecked-box",
                    "warning",
                    "status %r reads as done but the "
                    "done checkbox is unticked, so "
                    "the checkbox view and the board "
                    "view disagree" % record["status"])

        # Date order contradictions.
        if record["due_start"] is not None \
                and due is not None \
                and due.date() < record["due_start"].date():
            add(record, "date-range-end-before-start",
                "error",
                "due date range ends %s, before it "
                "starts %s, so the schedule reads "
                "backwards"
                % (due.strftime("%Y-%m-%d"),
                   record["due_start"].strftime(
                       "%Y-%m-%d")))
        if created is not None and edited is not None \
                and edited < created:
            add(record, "edited-before-created", "error",
                "last edited %s is before created %s, "
                "so the page was changed before it "
                "existed"
                % (edited.strftime("%Y-%m-%d %H:%M"),
                   created.strftime("%Y-%m-%d %H:%M")))
        for label, moment in (("created", created),
                              ("last edited", edited)):
            if moment is not None and moment > as_of:
                add(record, "future-date", "error",
                    "%s date %s is after the audit "
                    "date %s"
                    % (label,
                       moment.strftime("%Y-%m-%d %H:%M"),
                       as_of.strftime("%Y-%m-%d %H:%M")))
        if created is not None and due is not None \
                and due.date() < created.date():
            add(record, "due-before-created", "warning",
                "due date %s is before created %s, "
                "so the page was overdue the day it "
                "was created"
                % (due.strftime("%Y-%m-%d"),
                   created.strftime("%Y-%m-%d")))

        # Open page hygiene.
        if is_open and due is not None and due < as_of:
            days = max(1, (as_of.date() - due.date()).days)
            add(record, "overdue-open", "error",
                "page was due %s and is still open, "
                "%d %s overdue"
                % (due.strftime("%Y-%m-%d"), days,
                   "day" if days == 1 else "days"))
            if days >= LONG_OVERDUE_DAYS:
                add(record, "long-overdue-open", "warning",
                    "open page is %d days past its "
                    "due date, at least %d, so it "
                    "needs a decision rather than "
                    "another week"
                    % (days, LONG_OVERDUE_DAYS))
        if record["is_done"] and due is not None \
                and due.date() > as_of.date():
            add(record, "done-future-due", "warning",
                "page is done but its due date %s is "
                "still in the future, so the plan "
                "was never updated to match the "
                "finish" % due.strftime("%Y-%m-%d"))
        if is_open:
            last_touch = edited or created
            if last_touch is not None \
                    and (as_of - last_touch).days \
                    >= opts["stale_days"]:
                add(record, "stale-open", "warning",
                    "open page has not been edited "
                    "since %s, at least %d days "
                    "before the audit date"
                    % (last_touch.strftime("%Y-%m-%d"),
                       opts["stale_days"]))
            if record["has_assignee_column"] \
                    and person_is_missing(
                        record["assignee"]):
                add(record, "unassigned-open", "warning",
                    "open page has no assignee, so "
                    "nobody owns the next step")
            if record["has_due_column"] \
                    and not record["due_raw"]:
                add(record, "missing-due-date", "warning",
                    "open page has no due date, so "
                    "nothing forces a decision on it")

    # Per-cell checks, driven by the detected type of
    # each column. Blank cells are judged by the
    # column blank rate below, not one by one. The
    # created and last edited columns skip the
    # far-future warning because the future-date
    # error above already covers them.
    created_indexes = set(columns.get("created", []))
    edited_indexes = set(columns.get("edited", []))
    for record in records:
        whitespace_columns = []
        for index, raw in enumerate(record["values"]):
            name = header[index] or "column %d" % (index + 1)
            value = raw.strip()
            if raw != value and value:
                whitespace_columns.append(name)
            if not value:
                continue
            kind = types[index]
            if kind == "email" and not is_valid_email(value):
                add(record, "invalid-email", "error",
                    "%s value %r is not a valid email "
                    "address, so mail merges and "
                    "notifications will bounce or skip "
                    "this page" % (name, value))
            elif kind == "url" and not is_valid_url(value):
                add(record, "invalid-url", "error",
                    "%s value %r is not a valid web "
                    "address, so the link is broken "
                    "for anyone who clicks it"
                    % (name, value))
            elif kind == "date":
                parsed_range = parse_date_range(value)
                if parsed_range is None:
                    add(record, "invalid-date", "error",
                        "%s value %r is not a readable "
                        "date, so date filters and "
                        "calendars will skip this page"
                        % (name, value))
                else:
                    parsed = parsed_range[1]
                    if parsed > as_of + timedelta(
                            days=FAR_FUTURE_DAYS) \
                            and index not in created_indexes \
                            and index not in edited_indexes:
                        add(record, "far-future-date",
                            "warning",
                            "%s date %s is more than "
                            "%d years after the audit "
                            "date, which is almost "
                            "always a mistyped year"
                            % (name,
                               parsed.strftime("%Y-%m-%d"),
                               FAR_FUTURE_DAYS // 365))
                    elif parsed_range[0].year < FAR_PAST_YEAR:
                        add(record, "far-past-date",
                            "warning",
                            "%s date %s is before %d, "
                            "which is almost always a "
                            "mistyped year"
                            % (name,
                               parsed_range[0].strftime(
                                   "%Y-%m-%d"),
                               FAR_PAST_YEAR))
            elif kind == "number":
                if is_formatted_number(value):
                    add(record, "formatted-number",
                        "warning",
                        "%s value %r is a number "
                        "wearing text formatting "
                        "(currency symbol, thousands "
                        "commas, or percent), so "
                        "rollups and sorts treat it "
                        "as text" % (name, value))
                elif not is_plain_number(value):
                    add(record, "text-in-numeric", "error",
                        "%s value %r is text in a "
                        "numeric column, so sums, "
                        "averages, and rollups will "
                        "skip or misread this page"
                        % (name, value))
            elif kind == "multi-select":
                tokens = split_list_cell(value)
                folded = [token.lower() for token in tokens]
                repeated = sorted(
                    token for token, count
                    in Counter(folded).items() if count > 1)
                if repeated:
                    add(record, "duplicate-tag", "warning",
                        "%s repeats the tag %s in one "
                        "cell, so tag counts double "
                        "count this page"
                        % (name, " and ".join(
                            repr(token)
                            for token in repeated)))
            if len(value) > opts["long_text"]:
                add(record, "very-long-text", "warning",
                    "%s cell holds %d characters, over "
                    "the %d character limit, which "
                    "usually means a pasted document "
                    "or email thread landed in one "
                    "page"
                    % (name, len(value), opts["long_text"]))
        if whitespace_columns:
            add(record, "whitespace-value", "warning",
                "value in %s has leading or trailing "
                "whitespace, so exact-match filters "
                "and lookups miss this page"
                % ", ".join(repr(name)
                            for name in whitespace_columns))

    # Whole-column checks.
    total = len(records)
    status_indexes = set(columns.get("status", []))
    for index, name in enumerate(header):
        label = name or "column %d" % (index + 1)
        values = column_values(records, index)
        filled = [value.strip() for value in values
                  if value.strip()]
        blank = total - len(filled)
        if not filled:
            add_base("blank-column", "warning",
                     "column %r is blank in every page, "
                     "so it is either dead schema or a "
                     "property nobody fills in" % label)
            continue
        blank_share = 100.0 * blank / total
        if blank and blank_share >= opts["blank_warn"] \
                and index != title_index:
            add_base("high-blank-rate", "warning",
                     "column %r is blank in %d of %d "
                     "pages (%d%%, at or over the %d%% "
                     "limit), so reports built on it "
                     "describe a minority of the "
                     "database"
                     % (label, blank, total,
                        round(blank_share),
                        opts["blank_warn"]))
        distinct = Counter(filled)
        if len(distinct) == 1 and len(filled) >= 3:
            add_base("single-value-column", "warning",
                     "column %r holds the single value "
                     "%r in all %d filled pages, so it "
                     "separates nothing and may be a "
                     "stuck default"
                     % (label, filled[0], len(filled)))
        kind = types[index]
        if kind == "date":
            families = Counter(
                date_format_family(value) for value in filled
                if parse_date_range(value) is not None)
            if len(families) > 1:
                add_base("mixed-date-formats", "warning",
                         "column %r mixes date formats "
                         "(%s), so the column was "
                         "filled from more than one "
                         "source and text sorts "
                         "misorder it"
                         % (label, ", ".join(
                             "%s x%d" % item for item in
                             sorted(families.items()))))
        if kind == "checkbox":
            forms = set()
            for value in filled:
                lowered = value.lower()
                if lowered in ("yes", "no"):
                    forms.add("yes/no")
                elif lowered in ("true", "false"):
                    forms.add("true/false")
                elif lowered in ("checked", "unchecked"):
                    forms.add("checked/unchecked")
                elif lowered in ("1", "0"):
                    forms.add("1/0")
                elif lowered in ("\u2713", "\u2714",
                                 "\u2611", "\u2610"):
                    forms.add("tick marks")
            if len(forms) > 1:
                add_base("mixed-checkbox-values",
                         "warning",
                         "column %r mixes checkbox "
                         "spellings (%s), so filters "
                         "written for one spelling "
                         "miss the others"
                         % (label, ", ".join(sorted(forms))))
        # Select variant checks run on select-like
        # columns, on the status column even when it
        # holds too many options to read as select,
        # and on multi-select columns token by token.
        if kind == "multi-select":
            option_values = []
            for value in filled:
                option_values.extend(split_list_cell(value))
            _variant_checks(add_base, label, option_values)
        elif kind == "select" or index in status_indexes:
            _variant_checks(add_base, label,
                            list(distinct))
    return findings


def _variant_checks(add_base, label, option_values):
    """Flag case variants and near-duplicates in one option set."""
    distinct = set(option_values)
    by_lower = defaultdict(set)
    for value in distinct:
        by_lower[value.lower()].add(value)
    for key in sorted(by_lower):
        variants = sorted(by_lower[key])
        if len(variants) > 1:
            add_base("select-case-variants", "warning",
                     "column %r holds %s, values that "
                     "differ only by case, so grouped "
                     "views split one option into "
                     "several"
                     % (label, " and ".join(
                         repr(v) for v in variants)))
    by_folded = defaultdict(set)
    for value in distinct:
        by_folded[normalize_value(value)].add(value)
    for key in sorted(by_folded):
        variants = sorted(by_folded[key])
        lowered = {v.lower() for v in variants}
        if len(variants) > 1 and len(lowered) > 1:
            add_base("select-near-duplicates", "warning",
                     "column %r holds %s, values that "
                     "differ only by whitespace or "
                     "punctuation, so grouped views "
                     "split one option into several"
                     % (label, " and ".join(
                         repr(v) for v in variants)))


def risk_level(score):
    """Return the risk level for a per-page risk score."""
    if score >= 20:
        return "HIGH"
    if score >= 6:
        return "MEDIUM"
    return "LOW"


def summarize(records, findings, as_of, opts=None):
    """Return the summary counts for records and findings."""
    if opts is None:
        opts = default_opts()
    errors = [item for item in findings
              if item.severity == "error"]
    warnings = [item for item in findings
                if item.severity == "warning"]
    by_line = defaultdict(lambda: [0, 0])
    for item in findings:
        if item.line is None:
            continue
        if item.severity == "error":
            by_line[item.line][0] += 1
        else:
            by_line[item.line][1] += 1

    per_record = []
    for record in records:
        record_errors, record_warnings = by_line[record["line"]]
        score = 10 * record_errors + 3 * record_warnings
        per_record.append({
            "record": record["label"],
            "errors": record_errors,
            "warnings": record_warnings,
            "score": score,
            "risk": risk_level(score),
        })
    per_record.sort(key=lambda entry: (-entry["score"],
                                       entry["record"]))

    header = records[0]["headers"] if records else []
    title_index = (records[0]["title_index"]
                   if records else 0)
    types = (records[0].get("column_types")
             if records else None)
    if types is None:
        types = [detect_column_type(
            column_values(records, index))
            for index in range(len(header))]
    per_column = []
    for index, name in enumerate(header):
        values = column_values(records, index)
        filled = [value.strip() for value in values
                  if value.strip()]
        blank = len(values) - len(filled)
        per_column.append({
            "column": name or "column %d" % (index + 1),
            "type": types[index],
            "primary": index == title_index,
            "filled": len(filled),
            "blank": blank,
            "blank_percent": (round(100.0 * blank / len(values))
                              if values else 0),
            "distinct": len(set(filled)),
        })

    def count_code(code):
        return sum(1 for item in findings if item.code == code)

    skipped = (records[0].get("skipped_checks", [])
               if records else [])
    denom = max(len(records), 1)
    health = max(
        0, 100 - (100 * len(errors)
                  + 20 * len(warnings)) // denom)
    by_code = Counter(item.code for item in findings)
    open_pages = sum(1 for record in records
                     if not record.get("is_done"))
    return {
        "records": len(records),
        "pages": len(records),
        "columns": len(header),
        "primary_column": (header[title_index]
                           if header else ""),
        "title_column": (header[title_index]
                         if header else ""),
        "open_pages": open_pages,
        "done_pages": len(records) - open_pages,
        "findings": len(findings),
        "errors": len(errors),
        "warnings": len(warnings),
        "health_score": health,
        "duplicate_titles": count_code("duplicate-title"),
        "blank_titles": count_code("blank-title"),
        "duplicate_rows": count_code("duplicate-row"),
        "overdue_open": count_code("overdue-open"),
        "unassigned_open": count_code("unassigned-open"),
        "stale_open": count_code("stale-open"),
        "invalid_emails": count_code("invalid-email"),
        "invalid_urls": count_code("invalid-url"),
        "invalid_dates": count_code("invalid-date"),
        "text_in_numeric": count_code("text-in-numeric"),
        "blank_columns": count_code("blank-column"),
        "skipped_checks": skipped,
        "findings_by_code": dict(sorted(
            by_code.items(),
            key=lambda item: (-item[1], item[0]))),
        "per_column": per_column,
        "per_record": per_record,
    }


def render_text(summary, findings, opts, as_of):
    """Render the text report."""
    lines = []
    lines.append("notion-database-doctor %s" % VERSION)
    lines.append("Pages: %d  Columns: %d  "
                 "Title column: %s"
                 % (summary["pages"], summary["columns"],
                    summary["title_column"] or "-"))
    lines.append(
        "Audit date: %s  Stale after: %d days  "
        "Blank warning at: %d%%"
        % (as_of.strftime("%Y-%m-%d %H:%M"),
           opts["stale_days"], opts["blank_warn"]))
    lines.append("Health score: %d/100"
                 % summary["health_score"])
    lines.append("Errors: %d  Warnings: %d  "
                 "Open pages: %d  Done pages: %d"
                 % (summary["errors"],
                    summary["warnings"],
                    summary["open_pages"],
                    summary["done_pages"]))
    lines.append("Duplicate titles: %d  Blank titles: %d  "
                 "Duplicate rows: %d"
                 % (summary["duplicate_titles"],
                    summary["blank_titles"],
                    summary["duplicate_rows"]))
    lines.append("Overdue open: %d  Unassigned open: %d  "
                 "Stale open: %d"
                 % (summary["overdue_open"],
                    summary["unassigned_open"],
                    summary["stale_open"]))
    lines.append("Invalid emails: %d  Invalid URLs: %d  "
                 "Invalid dates: %d  Text in numeric: %d"
                 % (summary["invalid_emails"],
                    summary["invalid_urls"],
                    summary["invalid_dates"],
                    summary["text_in_numeric"]))
    if summary["skipped_checks"]:
        lines.append("Skipped checks (no matching column): %s"
                     % "; ".join(summary["skipped_checks"]))
    if summary["per_column"]:
        lines.append("")
        lines.append("Columns:")
        lines.append("%-24s %-13s %7s %6s %9s %9s"
                     % ("column", "type", "filled",
                        "blank", "blank %", "distinct"))
        for entry in summary["per_column"]:
            name = entry["column"]
            if entry["primary"]:
                name += " *"
            lines.append("%-24s %-13s %7d %6d %8d%% %9d"
                         % (name[:24], entry["type"],
                            entry["filled"], entry["blank"],
                            entry["blank_percent"],
                            entry["distinct"]))
        lines.append("(* = title column)")
    lines.append("")
    lines.append("Per-page health table (riskiest first):")
    lines.append("%-32s %6s %8s %5s %-6s"
                 % ("page", "errors", "warnings",
                    "score", "risk"))
    for entry in summary["per_record"]:
        lines.append("%-32s %6d %8d %5d %-6s"
                     % (entry["record"][:32],
                        entry["errors"], entry["warnings"],
                        entry["score"], entry["risk"]))
    if findings:
        lines.append("")
        lines.append("Findings by code:")
        for code, count in \
                summary["findings_by_code"].items():
            lines.append("  %s x%d" % (code, count))
        lines.append("")
        lines.append("Findings:")
        grouped = defaultdict(list)
        for item in findings:
            grouped[(item.severity, item.code)].append(item)
        for (severity, code), group in sorted(
                grouped.items(),
                key=lambda kv: (
                    0 if kv[0][0] == "error" else 1,
                    -len(kv[1]), kv[0][1])):
            lines.append("[%s] %s x%d"
                         % (severity.upper(), code,
                            len(group)))
            if opts["verbose"]:
                shown = group
            else:
                shown = group[:opts["max_examples"]]
            for item in shown:
                lines.append("  %s: %s"
                             % (item.record, item.message))
            if len(group) > len(shown):
                lines.append(
                    "  ... and %d more (use --verbose)"
                    % (len(group) - len(shown)))
    else:
        lines.append("")
        lines.append("No findings. This export is clean.")
    return "\n".join(lines) + "\n"


def render_json(summary, findings, as_of):
    """Render the JSON report."""
    report = {
        "tool": "notion-database-doctor",
        "version": VERSION,
        "as_of": as_of.strftime("%Y-%m-%dT%H:%M:%S"),
        "summary": summary,
        "findings": [item.as_dict() for item in findings],
    }
    return json.dumps(report, indent=2) + "\n"


def render_csv(findings):
    """Render findings as CSV, one finding per row."""
    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\n")
    writer.writerow(["record", "code", "severity", "message"])
    for item in findings:
        writer.writerow([item.record, item.code,
                         item.severity, item.message])
    return buffer.getvalue()


def parse_as_of(text):
    """Parse an --as-of date into an aware datetime, or None."""
    if text is None:
        return datetime.now(timezone.utc)
    return parse_timestamp(text)

def single_character(value):
    if len(value) != 1:
        raise argparse.ArgumentTypeError(
            "delimiter must be exactly one character"
        )
    return value


def build_parser():
    """Build the command line parser."""
    parser = argparse.ArgumentParser(
        prog="notion-database-doctor",
        description="Audit a Notion database CSV export "
                    "for duplicate and blank page "
                    "titles, overdue, unassigned, and "
                    "stale open pages, invalid emails, "
                    "URLs and dates, and status values "
                    "that differ only by case or "
                    "punctuation.")
    parser.add_argument("csv_file",
                        help="Notion database CSV to audit, "
                        "or - to read from stdin")
    parser.add_argument(
        "--encoding", metavar="NAME",
        help="input encoding, e.g. latin-1 or windows-1252 "
        "(default for files: UTF-8 with optional BOM)")
    parser.add_argument(
        "--primary", default=None,
        help="name of the title column "
        "(default: the Name or Title column, else "
        "the first column)")
    parser.add_argument(
        "--stale-days", type=int,
        default=DEFAULT_STALE_DAYS,
        help="an open page not edited for at least "
        "this many days is stale (default: 30)")
    parser.add_argument(
        "--blank-warn", type=int,
        default=DEFAULT_BLANK_WARN,
        help="warn when a column is blank in at least "
        "this percent of pages (default: 50)")
    parser.add_argument(
        "--long-text", type=int,
        default=DEFAULT_LONG_TEXT,
        help="warn when a cell holds more than this "
        "many characters (default: 1000)")
    parser.add_argument(
        "--as-of", default=None,
        help="date to judge overdue, stale, and "
        "far-off dates against, for example "
        "2026-12-27 (default: now)")
    parser.add_argument(
        "--format", choices=["text", "json", "csv"],
        default=None,
        help="report format; csv is one finding per "
        "row (default: text)")
    parser.add_argument("--json", action="store_true",
                        help="emit JSON instead of text")
    parser.add_argument("--check", action="store_true",
                        help="exit 1 if any error is found")
    parser.add_argument(
        "--strict", action="store_true",
        help="also exit 1 on warnings")
    parser.add_argument(
        "--fail-on", choices=["error", "warning",
                              "never"],
        default="error",
        help="severity that makes the run exit 1 "
        "(default: error; never is report only)")
    parser.add_argument(
        "--verbose", action="store_true",
        help="show every finding, not just examples")
    parser.add_argument(
        "--max-examples", type=int,
        default=DEFAULT_MAX_EXAMPLES,
        help="findings shown per code in the text "
        "report (default: 5)")
    parser.add_argument("--out", default=None,
                        help="write the report to a file")
    parser.add_argument("--version", action="version",
                        version="notion-database-doctor "
                        + VERSION)
    parser.add_argument(
        "--delimiter",
        type=single_character,
        default=",",
        metavar="CHAR",
        help="CSV field delimiter (default: comma)")
    return parser


def main(argv=None):
    """Run the CLI and return the exit code."""
    args = build_parser().parse_args(argv)
    for name, value in (
            ("--stale-days", args.stale_days),
            ("--max-examples", args.max_examples),
            ("--long-text", args.long_text)):
        if value < 0:
            print("error: %s must be at least 0" % name,
                  file=sys.stderr)
            return 2
    if not 0 <= args.blank_warn <= 100:
        print("error: --blank-warn must be between 0 "
              "and 100", file=sys.stderr)
        return 2
    as_of = parse_as_of(args.as_of)
    if as_of is None:
        print("error: --as-of %r is not a readable date"
              % args.as_of, file=sys.stderr)
        return 2
    opts = default_opts()
    opts.update({
        "primary": args.primary,
        "encoding": args.encoding,
        "stale_days": args.stale_days,
        "blank_warn": args.blank_warn,
        "long_text": args.long_text,
        "max_examples": args.max_examples,
        "verbose": args.verbose,
        "delimiter": args.delimiter,
    })
    try:
        records, findings = parse_csv(args.csv_file, as_of,
                                      opts)
    except ValueError as exc:
        print("error: %s" % exc, file=sys.stderr)
        return 2
    findings.extend(audit(records, as_of, opts))
    summary = summarize(records, findings, as_of, opts)
    report_format = args.format or "text"
    if args.json:
        report_format = "json"
    if report_format == "json":
        report = render_json(summary, findings, as_of)
    elif report_format == "csv":
        report = render_csv(findings)
    else:
        report = render_text(summary, findings, opts,
                             as_of)
    if args.out is not None:
        try:
            with open(args.out, "w",
                      encoding="utf-8") as handle:
                handle.write(report)
        except OSError as exc:
            print("error: cannot write %s: %s"
                  % (args.out, exc), file=sys.stderr)
            return 2
    else:
        sys.stdout.write(report)
    fail_on = args.fail_on
    if args.strict:
        fail_on = "warning"
    elif args.check:
        fail_on = "error"
    if fail_on == "never":
        return 0
    if summary["errors"]:
        return 1
    if fail_on == "warning" and summary["warnings"]:
        return 1
    return 0


def main_entry():
    """Console script entry point."""
    sys.exit(main())


if __name__ == "__main__":
    main_entry()
