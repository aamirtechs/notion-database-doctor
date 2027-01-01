# notion-database-doctor

[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](https://github.com/aamirtechs/notion-database-doctor/blob/main/LICENSE) [![PRs Welcome](https://img.shields.io/badge/PRs-welcome-brightgreen.svg)](https://github.com/aamirtechs/notion-database-doctor/issues)

A zero-dependency Python CLI that audits a Notion
database CSV export offline. A shared Notion database
will happily keep two pages with the same title, a
page still called Untitled, an open page three weeks
past its due date, open work with nobody assigned,
pages nobody has edited in a month, a Status property
holding `Done`, `done` and `DONE` as if they were
three options, tags filed as `Urgent` and `urgent`, an
email column with `not-an-email` in it, a budget
column mixing `12000` with `about 8000` and `$9,750`,
a done checkbox ticked on a page whose status is
still In progress, and a column nobody has filled in
for a year, and nobody notices until the cleanup, the
migration, or the weekly report stops adding up.
Notion's own views chart the database as recorded.
This tool audits the export itself for the
contradictions.

It runs on your own machine, in CI, or inside a
cleanup script, with no account, no API token and no
network. No database data leaves the machine, which
matters when the file is the whole workspace wiki,
CRM, or task list.

## Try it in your browser

No install needed:
[aamirtechs.github.io/notion-database-doctor](https://aamirtechs.github.io/notion-database-doctor/)
runs the same audit 100% in your browser, with the
bundled sample loaded. Nothing is uploaded.

## Install

Requires Python 3.9 or newer. No dependencies beyond
the standard library.

```bash
pip install notion-database-doctor
```

Or run it straight from the source checkout:

```bash
python3 notion_database_doctor.py examples/sample.csv --as-of 2026-12-27
```

## Input

One page per row, as Export, then CSV, from a Notion
table, board, or list view writes it. A Notion schema
is user-defined, so header aliases detect the fields
that carry workflow meaning: `Name` or `Title` for
the page title (or name another column with
`--primary`; with no alias match the first column is
the title), `Status`, `Assignee`, `Owner`, or
`Person` for the assignee, `Due Date`, `Deadline`, or
a plain `Date` for the due date, `Created` and
`Last Edited` (the `Created time` and
`Last edited time` spellings match too), a `Done`
checkbox column, and an `ID` unique id column.
Header matching is case-insensitive, and underscores,
hyphens, slashes, and parentheses fold to spaces.

Every column type is also detected by sampling its
values. A column that is mostly email addresses is
judged as an email column, a column that is mostly
dates as a date column, and so on, so the minority
values that break the pattern stand out. Detected
types: `email`, `url`, `date`, `number`, `checkbox`,
`multi-select` (short comma joined tag lists, the way
a multi-select property exports), `select` (few
distinct short values), `text`, and `blank`. The
report shows the detected type, filled and blank
counts, blank percent, and distinct count for every
column, so a detection you disagree with is visible
at a glance.

Notion export quirks are handled as Notion writes
them. A date property with an end date exports as a
range, `2026-12-20` joined to `2026-12-30` by the
arrow Notion uses (the `to` and spaced hyphen forms
from re-saved files work too), and the range end is
the due date. Multi-select values are comma joined
inside one cell and are split back into tags before
the variant and duplicate tag checks. Person columns
export as comma joined names, so a page with two
assignees reads as assigned. A checkbox exports as
`Yes` or `No`; `true` and `false`, `checked` and
`unchecked`, and tick marks are accepted too.
Relation and rollup columns export as page titles or
plain values and are audited as the text or number
columns they read as.

A page is done when its `Status` reads as done
(Done, Completed, Archived, Cancelled, and similar
words). With no Status column, a ticked `Done`
checkbox decides; with neither, a completed date
decides; with none of the three, every page reads as
open. Status labels are classified by the words they
carry, because options are custom: Not started, In
progress, In review, Blocked, and "Not done" read as
open, and a custom label matching neither set is
treated as open, never guessed done.

Checks that cannot apply to this export, because a
field or a column type is absent, are named as
skipped in the report, so a narrow export never
reads as a clean full audit.

Dates accept ISO 8601 with or without a timezone and
the forms spreadsheet round trips produce, such as
`December 27, 2026`, `27 Dec 2026`, and `27/12/2026`.

Overdue and stale are judged as of now by default.
`--as-of YYYY-MM-DD` pins the audit date, which is
how the bundled examples are run below so their
numbers never drift.

## Usage

```bash
# Audit a database export (exit 1 if any error is found)
python3 notion_database_doctor.py database-export.csv

# Read a CSV export using a semicolon delimiter
python3 notion_database_doctor.py database-export.csv --delimiter ";"

# Read a pipe-delimited CSV export
python3 notion_database_doctor.py database-export.csv --delimiter "|"

# CI gate: fail on warnings too
python3 notion_database_doctor.py database.csv --strict

# The title column is not Name or the first column
python3 notion_database_doctor.py database.csv --primary Page

# A spreadsheet re-saved the export in a legacy encoding
python3 notion_database_doctor.py database.csv --encoding windows-1252

# An open page untouched for 14 days is stale
python3 notion_database_doctor.py database.csv --stale-days 14

# A column blank in 60% of pages is worth a warning
python3 notion_database_doctor.py database.csv --blank-warn 60

# Machine-readable findings for a fixing spreadsheet
python3 notion_database_doctor.py database.csv --format csv --out findings.csv
python3 notion_database_doctor.py database.csv --json

# Read from stdin
cat database.csv | python3 notion_database_doctor.py -
```

| Flag | Default | Meaning |
| --- | --- | --- |
| `csv_file` | required | Notion database CSV path, or `-` for stdin |
| `--encoding NAME` | UTF-8 with optional BOM for files; system encoding for stdin | Decode CSV input with a Python text encoding such as `latin-1` or `windows-1252`. Does not change `--out` (UTF-8). |
| `--delimiter CHAR` | `,` | Single-character CSV field delimiter (e.g. `;` or `|`) |
| `--primary NAME` | title alias, else first column | Name of the title column |
| `--stale-days N` | `30` | An open page not edited for at least this many days is stale |
| `--blank-warn PERCENT` | `50` | Warn when a column is blank in at least this percent of pages |
| `--long-text CHARS` | `1000` | Warn when a cell holds more than this many characters |
| `--format text\|json\|csv` | `text` | Report format; csv is one finding per row |
| `--json` | off | Shortcut for `--format json` |
| `--check` | off | CI gate: exit 1 when any error is found |
| `--strict` | off | Exit 1 on warnings as well as errors |
| `--fail-on error\|warning\|never` | `error` | Fail level; `--strict` and `--check` override it |
| `--as-of YYYY-MM-DD` | now | Judge overdue, stale, and far-off dates as of this date |
| `--verbose` | off | Show every finding, not just examples |
| `--max-examples N` | `5` | Example findings per check code in text mode |
| `--out FILE` | stdout | Write the report to a file |

Exit codes: 0 clean at the fail level, 1 findings at
or above the fail level, 2 file or usage error
(missing file, no header row, invalid delimiter, or a
`--primary` column that does not exist).

## Example

Real output from the bundled messy sample
(`examples/sample.csv`, 40 data rows, one of them
malformed, so 39 pages), first 45 lines:

```text
notion-database-doctor 1.0.0
Pages: 39  Columns: 16  Title column: Name
Audit date: 2026-12-27 00:00  Stale after: 30 days  Blank warning at: 50%
Health score: 35/100
Errors: 20  Warnings: 28  Open pages: 29  Done pages: 10
Duplicate titles: 2  Blank titles: 1  Duplicate rows: 1
Overdue open: 2  Unassigned open: 1  Stale open: 1
Invalid emails: 2  Invalid URLs: 2  Invalid dates: 2  Text in numeric: 2

Columns:
column                   type           filled  blank   blank %  distinct
Name *                   text               37      2        5%        35
Status                   select             37      2        5%         8
Assignee                 select             37      2        5%         5
Due Date                 date               37      2        5%        35
Tags                     multi-select       38      1        3%        36
Contact Email            email              38      1        3%         6
Website                  url                38      1        3%        37
Budget                   number             38      1        3%        35
Created                  date               38      1        3%        26
Last Edited              date               38      1        3%        16
Done                     checkbox           38      1        3%         3
ID                       text               37      2        5%        35
Notes                    text               38      1        3%        36
Sponsor                  text                2     37       95%         1
Legacy Code              blank               0     39      100%         0
Source                   select             38      1        3%         1
(* = title column)

Per-page health table (riskiest first):
page                             errors warnings score risk  
Apollo Website                        3        0    30 HIGH  
Apollo Website                        2        0    20 HIGH  
Lumen Pricing                         1        1    13 MEDIUM
Dune Campaign                         1        0    10 MEDIUM
Elm Website                           1        0    10 MEDIUM
Ember Newsletter                      1        0    10 MEDIUM
Falcon Launch                         1        0    10 MEDIUM
Garnet Audit                          1        0    10 MEDIUM
Harbor Support                        1        0    10 MEDIUM
Iris Release                          1        0    10 MEDIUM
Juniper Research                      1        0    10 MEDIUM
Kite Onboarding                       1        0    10 MEDIUM
Onyx Billing                          1        0    10 MEDIUM
Pioneer CRM                           1        0    10 MEDIUM
```

Every finding then prints grouped by code, with the
page and what is wrong. The sample exits 1. Its 20
errors and 28 warnings cover most checks in the
tool: two duplicate titles, a blank title, a
duplicate full row, two duplicate unique ids, two
overdue open pages, two invalid emails, two broken
URLs, two unreadable dates, two text values in the
numeric Budget column, a date range that ends before
it starts, a page edited before it was created, a
future last edited date, and a malformed row, plus
warnings for an Untitled placeholder, an unassigned
and a stale open page, a long overdue page, missing
status and due date, status case variants and a near
duplicate, tag case variants and a repeated tag, a
done checkbox disagreeing with the status both ways,
a stuck page, a done page with a future due date,
mixed date formats, far future and far past dates, a
formatted number, an entirely blank column, a column
blank in 95% of pages, a single-value column,
whitespace in a title, a leading-zero title, a blank
unique id, an empty page, mixed checkbox spellings,
and a very long notes cell.

The other bundled examples:

* `examples/clean.csv`: 10 pages, 0 errors, 0
  warnings, health 100/100, exit 0. A small task
  database with consistent status values, assignees
  on every open page, future due dates, recent
  edits, valid emails and URLs, ISO dates, and plain
  numbers.
* `examples/warnings-only.csv`: 12 pages, 0 errors,
  15 warnings (a placeholder and a leading-zero
  title, status case variants and a near duplicate,
  an unassigned and a stale open page, missing
  status and due date, a repeated tag, mixed date
  formats, a far future date, a formatted number, a
  single-value Team column, a Sponsor column blank
  in 75% of pages, and a whitespace title), health
  75/100, exit 0 by default and 1 with `--strict`.

## What it checks

Errors:

* `duplicate-title`: the same title on two pages,
  compared case-insensitively with whitespace
  collapsed, so relations and search cannot tell
  them apart.
* `blank-title`: a page with no title, so it has no
  name in relations, search, or linked views.
* `duplicate-row`: a row identical in every column
  to an earlier one, the classic double import.
* `duplicate-id`: the same unique id on two pages,
  so a sync keyed on the id merges them into one.
* `overdue-open`: an open page past its due date
  (the range end when the date property has one).
* `invalid-email`: a value in an email-shaped
  column that is not a valid email address.
* `invalid-url`: a value in a URL-shaped column
  that is not a valid web address (scheme typo,
  missing scheme, no top level domain).
* `invalid-date`: a value in a date-shaped column
  that does not parse as a date or date range.
* `text-in-numeric`: text such as `about 8000` or
  `TBD` in a numeric column, so sums and rollups
  skip or misread the page.
* `date-range-end-before-start`: a due date range
  that ends before it starts.
* `edited-before-created`: last edited before
  created, so the page changed before it existed.
* `future-date`: a created or last edited date
  after the audit date.
* `duplicate-column-name`: the same column name
  twice, so imports mapping by name silently pick
  one.
* `malformed-row`: more or fewer cells than the
  header, the sign of an unquoted comma shifting
  the columns. The row is skipped and reported.

Warnings:

* `placeholder-title`: a bare placeholder title
  such as `Untitled`, `New page`, or `TBD`.
* `unassigned-open`: an open page with no assignee,
  so nobody owns the next step.
* `stale-open`: an open page not edited for at
  least `--stale-days` days (default 30).
* `long-overdue-open`: an open page at least 30
  days past its due date, on top of the overdue
  error.
* `missing-status`, `missing-due-date`: an open
  page with no status or no due date.
* `stuck-open`: an open page at a Blocked or Stuck
  status, blocked work that needs a decision.
* `done-checkbox-open-status`,
  `done-status-unchecked-box`: the done checkbox
  and the status disagree, so the checkbox view
  and the board view tell different stories.
* `done-future-due`: a done page still carrying a
  future due date.
* `due-before-created`: a due date before the
  created date, overdue the day it was created.
* `select-case-variants`: select, status, or tag
  values such as `Done` and `done` that differ only
  by case, so grouped views split one option into
  several. Multi-select columns are checked tag by
  tag.
* `select-near-duplicates`: values such as
  `In progress` and `In-Progress` that differ only
  by whitespace or punctuation.
* `duplicate-tag`: the same tag twice in one
  multi-select cell, so tag counts double count
  the page.
* `high-blank-rate`: a column blank in at least
  `--blank-warn` percent of pages (default 50), so
  reports built on it describe a minority of the
  database.
* `blank-column`: a column blank in every page,
  dead schema or a property nobody fills in.
* `single-value-column`: one repeated value in
  every filled page, so the column separates
  nothing and may be a stuck default.
* `formatted-number`: a number wearing text
  formatting, `$9,750` or `12.5%`, so rollups and
  sorts treat it as text.
* `far-future-date`, `far-past-date`: a date more
  than 10 years after the audit date, or before
  1950, almost always a mistyped year.
* `mixed-date-formats`: one date column mixing ISO
  dates with slash dates or month names, so text
  sorts misorder it.
* `mixed-checkbox-values`: one checkbox column
  mixing `Yes` with `TRUE`, so filters written for
  one spelling miss the other.
* `whitespace-value`: leading or trailing
  whitespace in a value, so exact-match filters
  miss the page.
* `title-leading-zero`: a title such as `00123`, a
  number with leading zeros stored as text that a
  spreadsheet round trip will strip.
* `blank-id`: a page with no unique id, so imports
  and syncs cannot match it twice.
* `empty-page`: a page blank in every column,
  inflating counts as a ghost row.
* `very-long-text`: a cell over `--long-text`
  characters (default 1000), usually a pasted
  document or email thread in one page.
* `blank-column-name`: a column with no name, so
  imports and scripts cannot address it by name.

The health score is 100 minus (100 times errors plus
20 times warnings) divided by pages, floored at 0.

## Judgment calls

* Column types are detected, never assumed from the
  column name, because Notion schemas are
  user-defined. The first typed shape covering at
  least half the filled cells wins, and the detected
  type prints in the report so a wrong call is
  visible. Workflow fields (status, assignee, due,
  created, last edited) are the exception: they are
  found by header alias, because their meaning
  cannot be read off the values.
* A value that aims at a shape but misses it, an
  email with no dot in the domain or a date with
  month 13, still counts toward that shape, so a
  column of mostly good values with a few broken
  ones detects as that type and the broken ones are
  the findings.
* Placeholder titles are warned once each and kept
  out of the duplicate title check, so a database
  full of Untitled pages does not also draw a
  duplicate error per page. Duplicate titles are
  checked on done pages too, because relations and
  search break the same way.
* Blank cells are judged by the column blank rate,
  not one by one, except the title, where a blank
  is always an error, and the workflow fields,
  where a missing status, assignee, or due date on
  an open page is a warning.
* A future due date is a plan, never flagged,
  unless it is more than 10 years out, which reads
  as a typo. A future created or last edited date
  is a contradiction and is an error.
* Relation columns are not checked against the
  titles in the same file, because a relation
  usually points at another database whose titles
  are not in this export, so unmatched values would
  be false alarms.
* Select variant checks run only on select-like,
  status, and multi-select columns, so a notes
  column with two similar sentences is never
  flagged.

## Development

```bash
python3 -m unittest discover -s tests
```

176 tests, standard library only.

## License

MIT. See [LICENSE](LICENSE).
