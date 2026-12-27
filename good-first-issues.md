# Good first issues

Seeded issues for new contributors. File each one on GitHub with
the `good first issue` and `help wanted` labels.

## 1. Support semicolon delimited exports

Title: Add a --delimiter flag for semicolon delimited exports

Description: A database file re-saved by a European
spreadsheet often arrives semicolon delimited, because
the comma is the decimal separator there. The audit
reads commas only, so such a file parses as one wide
column and every check misfires or is skipped. Add a
`--delimiter CHAR` flag that reads the CSV with the
named delimiter instead, so those exports audit as
the database they are. Comma stays the default, and
the browser demo is out of scope for this issue.

Difficulty: Easy

Acceptance criteria: a semicolon version of the
bundled sample audits with `--delimiter ';'` and
reports the same 39 pages, 20 errors, 28 warnings,
and health 35 at `--as-of 2026-12-27`; a delimiter
that is not a single character exits 2 with a clean
usage error; running without the flag on the three
bundled examples is byte-identical to today; tests
cover the semicolon, default, and bad delimiter
cases.


## 2. Read re-saved exports in other encodings

Title: Add an --encoding flag for latin-1 and windows-1252 exports

Description: The export is opened as UTF-8 only, so a
database file re-saved by a spreadsheet in latin-1
or windows-1252, which is how accented page titles
and assignee names often arrive from a European
Excel, fails with a decode error and cannot be
audited at all. Add an `--encoding NAME` flag that
opens the CSV with the named encoding instead, so
those exports audit with the names intact. UTF-8
with an optional byte order mark stays the default.

Difficulty: Easy

Acceptance criteria: a latin-1 fixture with an
accented title audits cleanly with
`--encoding latin-1` and the title prints intact;
the same fixture without the flag exits 2 with a
clean decode error instead of a traceback; an
unknown encoding name is a usage error with exit 2;
running without the flag on the three bundled
examples is byte-identical to today; tests cover the
latin-1, default and unknown cases.

## 3. Add a second-file diff mode

Title: Add a diff mode comparing two database exports

Description: Add a `--diff OLD.csv` flag that
compares two exports by page title (or unique id
when both files carry one) and reports pages added,
pages removed, and pages whose status, assignee, due
date, or done state changed since the old export. A
weekly database clean then answers "what got fixed,
what is new, and what did the cleanup actually
close" without a spreadsheet VLOOKUP session. The
normal audit of the new file still runs.

Difficulty: Medium

Acceptance criteria: diffing the sample against the
clean file lists the added and removed page titles;
a status change on a shared title is reported with
old and new values; JSON gains a `diff` block;
running without `--diff` is byte-identical to today;
tests cover added, removed, changed and unchanged.

## 4. Let users pin a column type

Title: Add --type COLUMN=TYPE overrides for detected column types

Description: Column types are detected by sampling
values, which is right for most databases, but a
column of short codes that happens to look like
dates, or a notes column full of email addresses
quoted in text, can detect as the wrong type and
draw findings that do not apply. Add a repeatable
`--type COLUMN=TYPE` flag that pins a column to one
of email, url, date, number, checkbox, multi-select,
select, text, or blank, overriding detection for
that column only, and name pinned columns in the
report so the override is visible.

Difficulty: Easy

Acceptance criteria: pinning the sample Budget
column to text removes its text-in-numeric and
formatted-number findings and changes nothing else;
an unknown column name or type exits 2; the three
bundled examples without the flag report exactly as
before; tests cover the pin, the unknown column, and
the unknown type.
