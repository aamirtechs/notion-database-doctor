# Changelog

## 1.0.0 - 2026-12-27

Initial release.

* Offline audit of one Notion database CSV export,
  one page per row, as Export, then CSV, from a
  table, board, or list view writes it. A Notion
  schema is user-defined, so header aliases detect
  the workflow fields (title, status, assignee, due
  date, created, last edited, done checkbox, unique
  id; `--primary` names the title column, otherwise
  the Name or Title column, else the first column)
  and every column type is detected by sampling its
  values: email, url, date, number, checkbox,
  multi-select, select, text, or blank. The first
  typed shape covering at least half the filled
  cells wins, and a value that aims at a shape but
  misses it still counts toward that shape. Checks
  that cannot apply are named as skipped in the
  report. A file with no header row, or a
  `--primary` column that does not exist, is
  rejected with exit 2.
* Notion export quirks: a date property with an end
  date exports as a range (the arrow form Notion
  writes, plus `to` and spaced hyphen forms) and
  the range end is the due date; multi-select
  values are comma joined in one cell and split
  back into tags; person columns export as comma
  joined names; a checkbox exports as Yes or No,
  with true and false, checked and unchecked, and
  tick marks accepted; relation and rollup columns
  audit as the text or number columns they read as.
  A page is done when its status reads as done,
  else by a ticked done checkbox, else by a
  completed date, else every page reads as open.
* Errors: duplicate page titles (compared
  case-insensitively with whitespace collapsed),
  blank titles, duplicate full rows, duplicate
  unique ids, overdue open pages, invalid emails
  in email-shaped columns, broken URLs in
  URL-shaped columns, unparseable dates in
  date-shaped columns, text in numeric columns,
  date ranges ending before they start, last
  edited before created, future created or last
  edited dates, duplicate column names, malformed
  rows.
* Warnings: placeholder titles, unassigned open
  pages, stale open pages (not edited for at least
  `--stale-days` days, default 30), long overdue
  open pages, missing status and due date, stuck
  or blocked open pages, done checkbox against
  status contradictions both ways, done pages with
  a future due date, due before created, select,
  status, and tag values differing only by case or
  only by whitespace or punctuation, repeated tags
  in one multi-select cell, columns blank in at
  least `--blank-warn` percent of pages (default
  50, exactly 50 counts), entirely blank columns,
  single-value columns, numbers wearing text
  formatting (currency symbols, thousands commas,
  percent), dates more than 10 years after the
  audit date or before 1950, mixed date formats in
  one column, mixed checkbox spellings, leading or
  trailing whitespace in values, leading-zero
  titles, blank unique ids, empty pages, cells
  over `--long-text` characters (default 1000),
  blank column names.
* Dates accept ISO 8601 with or without a timezone
  and the forms spreadsheet round trips produce,
  such as December 27, 2026 and 27/12/2026.
* Report: pages, columns, and title column, health
  score (100 minus (100 times errors plus 20 times
  warnings) divided by pages, floored at 0), audit
  date, stale limit and blank warning threshold,
  open and done counts, duplicate and blank title
  and duplicate row counts, overdue, unassigned,
  and stale counts, invalid email, URL, and date
  counts, text in numeric count, skipped checks, a
  per-column table (detected type, filled, blank,
  blank percent, distinct), per-page health table
  ranked riskiest first, findings by code, findings
  grouped by code.
* Flags: `--primary`, `--stale-days`,
  `--blank-warn`, `--long-text`,
  `--format text|json|csv`, `--json`, `--check`,
  `--strict`, `--fail-on error|warning|never`,
  `--as-of`, `--verbose`, `--max-examples`,
  `--out`. Exit codes 0 clean at the fail level, 1
  findings at or above it, 2 file or usage error.
* Examples: `examples/clean.csv` (10 pages, health
  100, exit 0), `examples/warnings-only.csv` (12
  pages, 0 errors, 15 warnings, health 75, exit 0
  by default and 1 with `--strict`),
  `examples/sample.csv` (40 data rows, one
  malformed, 39 pages, 20 errors, 28 warnings,
  health 35, exit 1), all run with
  `--as-of 2026-12-27`.
* Judgment calls: column types are detected from
  values, never assumed from column names, and the
  detected type prints in the report; workflow
  fields are found by header alias because their
  meaning cannot be read off the values;
  placeholder titles are warned once each and kept
  out of the duplicate check; blank cells are
  judged by the column blank rate, not one by one,
  except the title and the open page workflow
  fields; a future due date is a plan unless it is
  more than 10 years out; relation columns are not
  checked against titles in the same file, because
  a relation usually points at another database.
* Zero dependencies, Python 3.9 or newer. 173 tests.
