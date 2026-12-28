"""Tests for notion_database_doctor."""

import io
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
import subprocess
from contextlib import redirect_stderr, redirect_stdout
from datetime import datetime, timezone
from unittest.mock import patch

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import notion_database_doctor as doctor

AS_OF = datetime(2026, 12, 27, tzinfo=timezone.utc)
EXAMPLES = os.path.join(os.path.dirname(__file__), "..", "examples")

WORK_HEADER = ["Name", "Status", "Assignee", "Due Date",
               "Created", "Last Edited", "Done"]


def audit_text(text, **opt_overrides):
    opts = doctor.default_opts()
    opts.update(opt_overrides)
    records, findings = doctor.parse_csv_text(text, AS_OF, opts)
    findings.extend(doctor.audit(records, AS_OF, opts))
    return records, findings


def audit_rows(header, rows, **opt_overrides):
    lines = [",".join(header)]
    for row in rows:
        cells = []
        for value in row:
            value = str(value)
            if "," in value or '"' in value:
                value = '"%s"' % value.replace('"', '""')
            cells.append(value)
        lines.append(",".join(cells))
    return audit_text("\n".join(lines) + "\n", **opt_overrides)


def work_row(name="Apollo Website", status="In progress",
             assignee="Ana Ruiz", due="2027-01-10",
             created="2026-12-01", edited="2026-12-20",
             done="No"):
    return [name, status, assignee, due, created, edited, done]


def codes(findings):
    return [item.code for item in findings]


def run_cli(argv):
    out = io.StringIO()
    err = io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        code = doctor.main(argv)
    return code, out.getvalue(), err.getvalue()


def write_temp(text):
    handle = tempfile.NamedTemporaryFile(
        "w", suffix=".csv", delete=False, encoding="utf-8")
    handle.write(text)
    handle.close()
    return handle.name


class TestParsingHelpers(unittest.TestCase):
    def test_parse_timestamp_iso_z(self):
        parsed = doctor.parse_timestamp("2026-12-12T09:30:00Z")
        self.assertEqual(parsed.hour, 9)
        self.assertEqual(parsed.tzinfo, timezone.utc)

    def test_parse_timestamp_iso_offset(self):
        parsed = doctor.parse_timestamp("2026-12-12T09:30:00+02:00")
        self.assertEqual(parsed.utcoffset().total_seconds(), 7200)

    def test_parse_timestamp_plain_date(self):
        parsed = doctor.parse_timestamp("2026-12-27")
        self.assertEqual((parsed.year, parsed.month, parsed.day),
                         (2026, 12, 27))

    def test_parse_timestamp_month_name(self):
        parsed = doctor.parse_timestamp("December 27, 2026")
        self.assertEqual((parsed.month, parsed.day), (12, 27))

    def test_parse_timestamp_day_month_name(self):
        parsed = doctor.parse_timestamp("27 Dec 2026")
        self.assertEqual((parsed.month, parsed.day), (12, 27))

    def test_parse_timestamp_slash(self):
        parsed = doctor.parse_timestamp("27/12/2026")
        self.assertEqual((parsed.month, parsed.day), (12, 27))

    def test_parse_timestamp_invalid(self):
        self.assertIsNone(doctor.parse_timestamp("next Friday"))

    def test_parse_timestamp_bad_month(self):
        self.assertIsNone(doctor.parse_timestamp("2026-13-45"))

    def test_parse_timestamp_blank(self):
        self.assertIsNone(doctor.parse_timestamp("  "))

    def test_parse_timestamp_none(self):
        self.assertIsNone(doctor.parse_timestamp(None))

    def test_parse_range_arrow(self):
        start, end = doctor.parse_date_range(
            "2026-12-20 \u2192 2026-12-30")
        self.assertEqual(start.day, 20)
        self.assertEqual(end.day, 30)

    def test_parse_range_to(self):
        start, end = doctor.parse_date_range(
            "2026-12-20 to 2026-12-30")
        self.assertEqual((start.day, end.day), (20, 30))

    def test_parse_range_hyphen(self):
        start, end = doctor.parse_date_range(
            "2026-12-20 - 2026-12-30")
        self.assertEqual((start.day, end.day), (20, 30))

    def test_parse_range_single_date(self):
        start, end = doctor.parse_date_range("2026-12-20")
        self.assertEqual(start, end)

    def test_parse_range_yearless_start(self):
        start, end = doctor.parse_date_range("Dec 20 to Dec 30, 2026")
        self.assertEqual(start.year, 2026)
        self.assertEqual(end.day, 30)

    def test_parse_range_across_new_year(self):
        start, end = doctor.parse_date_range("Dec 28 to Jan 4, 2027")
        self.assertEqual(start.year, 2026)
        self.assertEqual(end.year, 2027)

    def test_parse_range_invalid(self):
        self.assertIsNone(doctor.parse_date_range("soon to later"))

    def test_parse_range_blank(self):
        self.assertIsNone(doctor.parse_date_range(""))

    def test_parse_range_none(self):
        self.assertIsNone(doctor.parse_date_range(None))

    def test_normalize_header_folds(self):
        self.assertEqual(doctor.normalize_header("Last_Edited"),
                         "last edited")
        self.assertEqual(doctor.normalize_header("LAST-EDITED"),
                         "last edited")

    def test_normalize_value_folds_punctuation(self):
        self.assertEqual(doctor.normalize_value("Apollo Website!"),
                         doctor.normalize_value("apollo-website"))

    def test_placeholder_title_untitled(self):
        self.assertTrue(doctor.is_placeholder_title("Untitled"))

    def test_placeholder_title_new_page(self):
        self.assertTrue(doctor.is_placeholder_title("New page"))

    def test_placeholder_title_real(self):
        self.assertFalse(doctor.is_placeholder_title("Apollo Website"))

    def test_classify_status_done(self):
        self.assertEqual(doctor.classify_status("Done"), "done")

    def test_classify_status_archived(self):
        self.assertEqual(doctor.classify_status("Archived"), "done")

    def test_classify_status_not_started(self):
        self.assertEqual(doctor.classify_status("Not started"), "open")

    def test_classify_status_not_done(self):
        self.assertEqual(doctor.classify_status("Not done"), "open")

    def test_classify_status_in_progress(self):
        self.assertEqual(doctor.classify_status("In progress"), "open")

    def test_classify_status_blank(self):
        self.assertEqual(doctor.classify_status(""), "missing")

    def test_classify_status_unknown(self):
        self.assertEqual(doctor.classify_status("Banana"), "unknown")

    def test_is_stuck_status(self):
        self.assertTrue(doctor.is_stuck_status("Blocked"))
        self.assertFalse(doctor.is_stuck_status("In progress"))

    def test_split_list_cell_commas(self):
        self.assertEqual(doctor.split_list_cell("urgent, backend"),
                         ["urgent", "backend"])

    def test_split_list_cell_semicolons(self):
        self.assertEqual(doctor.split_list_cell("Ana Ruiz; Sara Kim"),
                         ["Ana Ruiz", "Sara Kim"])

    def test_split_list_cell_blank(self):
        self.assertEqual(doctor.split_list_cell(""), [])

    def test_person_is_missing_blank(self):
        self.assertTrue(doctor.person_is_missing(""))

    def test_person_is_missing_unassigned(self):
        self.assertTrue(doctor.person_is_missing("Unassigned"))

    def test_person_is_missing_named(self):
        self.assertFalse(doctor.person_is_missing("Ana Ruiz, Sara Kim"))

    def test_valid_email(self):
        self.assertTrue(doctor.is_valid_email("ana@example.com"))

    def test_invalid_email_no_tld(self):
        self.assertFalse(doctor.is_valid_email("ana@example"))

    def test_invalid_email_no_at(self):
        self.assertFalse(doctor.is_valid_email("not-an-email"))

    def test_valid_url(self):
        self.assertTrue(doctor.is_valid_url("https://example.com/x"))

    def test_invalid_url_scheme_typo(self):
        self.assertFalse(doctor.is_valid_url("htp://example.com"))

    def test_invalid_url_no_scheme(self):
        self.assertFalse(doctor.is_valid_url("www.example.com"))

    def test_invalid_url_no_tld(self):
        self.assertFalse(doctor.is_valid_url("https://example"))

    def test_looks_like_date_range(self):
        self.assertTrue(doctor.looks_like_date(
            "2026-12-20 \u2192 2026-12-30"))

    def test_looks_like_date_word(self):
        self.assertFalse(doctor.looks_like_date("whenever"))

    def test_date_format_family_iso(self):
        self.assertTrue(doctor.date_format_family(
            "2026-12-27").startswith("ISO"))

    def test_date_format_family_slash(self):
        self.assertTrue(doctor.date_format_family(
            "27/12/2026").startswith("slash"))

    def test_date_format_family_range_reads_start(self):
        self.assertTrue(doctor.date_format_family(
            "2026-12-20 \u2192 2026-12-30").startswith("ISO"))

    def test_plain_number(self):
        self.assertTrue(doctor.is_plain_number("-1200.50"))

    def test_formatted_number_currency(self):
        self.assertTrue(doctor.is_formatted_number("$9,750"))

    def test_formatted_number_percent(self):
        self.assertTrue(doctor.is_formatted_number("12.5%"))

    def test_formatted_number_plain_is_not(self):
        self.assertFalse(doctor.is_formatted_number("9750"))

    def test_parse_checkbox_yes_no(self):
        self.assertIs(doctor.parse_checkbox("Yes"), True)
        self.assertIs(doctor.parse_checkbox("No"), False)

    def test_parse_checkbox_true_false(self):
        self.assertIs(doctor.parse_checkbox("TRUE"), True)
        self.assertIs(doctor.parse_checkbox("false"), False)

    def test_parse_checkbox_tick(self):
        self.assertIs(doctor.parse_checkbox("\u2713"), True)
        self.assertIs(doctor.parse_checkbox("\u2610"), False)

    def test_parse_checkbox_other(self):
        self.assertIsNone(doctor.parse_checkbox("maybe"))

    def test_value_shape_email(self):
        self.assertEqual(doctor.value_shape("ana@example.com"),
                         "email")

    def test_value_shape_broken_email(self):
        self.assertEqual(doctor.value_shape("ana@example"), "email")

    def test_value_shape_date(self):
        self.assertEqual(doctor.value_shape("2026-12-27"), "date")

    def test_value_shape_number(self):
        self.assertEqual(doctor.value_shape("$9,750"), "number")

    def test_value_shape_text(self):
        self.assertEqual(doctor.value_shape("hello world"), "text")

    def test_detect_type_email(self):
        values = ["a@example.com", "b@example.com",
                  "c@example.com", "broken"]
        self.assertEqual(doctor.detect_column_type(values), "email")

    def test_detect_type_date(self):
        values = ["2026-12-01", "2026-12-02", "2026-12-03",
                  "next Friday"]
        self.assertEqual(doctor.detect_column_type(values), "date")

    def test_detect_type_number(self):
        values = ["100", "200", "300", "about 400"]
        self.assertEqual(doctor.detect_column_type(values), "number")

    def test_detect_type_checkbox(self):
        values = ["Yes", "No", "Yes", "No"]
        self.assertEqual(doctor.detect_column_type(values),
                         "checkbox")

    def test_detect_type_multi_select(self):
        values = ["urgent, backend", "design, website",
                  "data, audit", "support, docs"]
        self.assertEqual(doctor.detect_column_type(values),
                         "multi-select")

    def test_detect_type_notes_not_multi_select(self):
        values = ["A long note, with a comma, and much more "
                  "text after it to read",
                  "Another long note, also with commas, and "
                  "plenty of words following",
                  "Third note, commas again, still a sentence",
                  "Fourth note, one more, still prose here"]
        self.assertNotEqual(doctor.detect_column_type(values),
                            "multi-select")

    def test_detect_type_select(self):
        values = ["Done", "In progress", "Done", "Not started",
                  "Done", "In progress"]
        self.assertEqual(doctor.detect_column_type(values), "select")

    def test_detect_type_blank(self):
        self.assertEqual(doctor.detect_column_type(["", " "]),
                         "blank")

    def test_detect_type_text(self):
        values = ["Alpha one", "Beta two", "Gamma three",
                  "Delta four"]
        self.assertEqual(doctor.detect_column_type(values), "text")


class TestTitleAndRowChecks(unittest.TestCase):
    def test_blank_title_is_error(self):
        _, findings = audit_rows(WORK_HEADER, [work_row(name="")])
        self.assertIn("blank-title", codes(findings))

    def test_placeholder_title_is_warning(self):
        _, findings = audit_rows(
            WORK_HEADER, [work_row(name="Untitled")])
        self.assertIn("placeholder-title", codes(findings))
        self.assertNotIn("blank-title", codes(findings))

    def test_duplicate_title_exact(self):
        rows = [work_row(), work_row(due="2027-01-11")]
        _, findings = audit_rows(WORK_HEADER, rows)
        self.assertIn("duplicate-title", codes(findings))

    def test_duplicate_title_case_insensitive(self):
        rows = [work_row(), work_row(name="APOLLO WEBSITE",
                                     due="2027-01-11")]
        _, findings = audit_rows(WORK_HEADER, rows)
        self.assertIn("duplicate-title", codes(findings))

    def test_placeholder_titles_not_duplicate_errors(self):
        rows = [work_row(name="Untitled"),
                work_row(name="Untitled", due="2027-01-11")]
        _, findings = audit_rows(WORK_HEADER, rows)
        self.assertNotIn("duplicate-title", codes(findings))
        self.assertEqual(codes(findings).count("placeholder-title"),
                         2)

    def test_duplicate_row(self):
        _, findings = audit_rows(WORK_HEADER,
                                 [work_row(), work_row()])
        self.assertIn("duplicate-row", codes(findings))

    def test_empty_page(self):
        _, findings = audit_rows(
            WORK_HEADER, [work_row(), [""] * len(WORK_HEADER)])
        self.assertIn("empty-page", codes(findings))
        self.assertNotIn("blank-title", codes(findings))

    def test_title_leading_zero(self):
        _, findings = audit_rows(WORK_HEADER,
                                 [work_row(name="00123")])
        self.assertIn("title-leading-zero", codes(findings))

    def test_malformed_row_skipped(self):
        text = "Name,Status\nApollo Website,In progress\nBroken\n"
        records, findings = audit_text(text)
        self.assertEqual(len(records), 1)
        self.assertIn("malformed-row", codes(findings))

    def test_duplicate_column_name(self):
        text = "Name,Status,Status\nApollo,Done,Done\n"
        _, findings = audit_text(text)
        self.assertIn("duplicate-column-name", codes(findings))

    def test_blank_column_name(self):
        text = "Name,,Status\nApollo,x,Done\n"
        _, findings = audit_text(text)
        self.assertIn("blank-column-name", codes(findings))

    def test_title_alias_column_found(self):
        header = ["Status", "Title", "Assignee"]
        rows = [["In progress", "Apollo Website", "Ana Ruiz"]]
        records, _ = audit_rows(header, rows)
        self.assertEqual(records[0]["title"], "Apollo Website")

    def test_first_column_title_fallback(self):
        header = ["Project", "Status"]
        rows = [["Apollo Website", "In progress"]]
        records, _ = audit_rows(header, rows)
        self.assertEqual(records[0]["title"], "Apollo Website")

    def test_primary_flag_overrides(self):
        header = ["Name", "Code", "Status"]
        rows = [["Apollo Website", "P-1", "In progress"],
                ["Beacon App", "P-1", "In progress"]]
        _, findings = audit_rows(header, rows, primary="Code")
        self.assertIn("duplicate-title", codes(findings))

    def test_primary_missing_column_rejected(self):
        with self.assertRaises(ValueError):
            audit_rows(WORK_HEADER, [work_row()], primary="Nope")

    def test_no_header_rejected(self):
        with self.assertRaises(ValueError):
            audit_text("")

    def test_duplicate_id(self):
        header = WORK_HEADER + ["ID"]
        rows = [work_row() + ["TASK-1"],
                work_row(name="Beacon App") + ["TASK-1"]]
        _, findings = audit_rows(header, rows)
        self.assertIn("duplicate-id", codes(findings))

    def test_blank_id(self):
        header = WORK_HEADER + ["ID"]
        _, findings = audit_rows(header, [work_row() + [""]])
        self.assertIn("blank-id", codes(findings))


class TestWorkflowChecks(unittest.TestCase):
    def test_overdue_open(self):
        _, findings = audit_rows(
            WORK_HEADER, [work_row(due="2026-12-10")])
        self.assertIn("overdue-open", codes(findings))

    def test_done_past_due_not_overdue(self):
        _, findings = audit_rows(
            WORK_HEADER,
            [work_row(status="Done", due="2026-12-10",
                      done="Yes")])
        self.assertNotIn("overdue-open", codes(findings))

    def test_archived_not_overdue(self):
        _, findings = audit_rows(
            WORK_HEADER,
            [work_row(status="Archived", due="2026-12-10",
                      done="Yes")])
        self.assertNotIn("overdue-open", codes(findings))

    def test_range_end_is_due_date(self):
        _, findings = audit_rows(
            WORK_HEADER,
            [work_row(due="2026-12-20 \u2192 2026-12-30")])
        self.assertNotIn("overdue-open", codes(findings))

    def test_range_end_past_is_overdue(self):
        _, findings = audit_rows(
            WORK_HEADER,
            [work_row(due="2026-12-01 \u2192 2026-12-10")])
        self.assertIn("overdue-open", codes(findings))

    def test_long_overdue(self):
        _, findings = audit_rows(
            WORK_HEADER, [work_row(due="2026-11-01")])
        self.assertIn("long-overdue-open", codes(findings))

    def test_unassigned_open(self):
        _, findings = audit_rows(
            WORK_HEADER, [work_row(assignee="")])
        self.assertIn("unassigned-open", codes(findings))

    def test_unassigned_word_counts(self):
        _, findings = audit_rows(
            WORK_HEADER, [work_row(assignee="Unassigned")])
        self.assertIn("unassigned-open", codes(findings))

    def test_done_unassigned_not_flagged(self):
        _, findings = audit_rows(
            WORK_HEADER,
            [work_row(status="Done", assignee="",
                      due="2026-12-10", done="Yes")])
        self.assertNotIn("unassigned-open", codes(findings))

    def test_multiple_assignees_assigned(self):
        _, findings = audit_rows(
            WORK_HEADER,
            [work_row(assignee="Ana Ruiz, Sara Kim")])
        self.assertNotIn("unassigned-open", codes(findings))

    def test_stale_open(self):
        _, findings = audit_rows(
            WORK_HEADER,
            [work_row(created="2026-10-01",
                      edited="2026-11-01")])
        self.assertIn("stale-open", codes(findings))

    def test_stale_days_flag(self):
        rows = [work_row(edited="2026-12-20")]
        _, findings = audit_rows(WORK_HEADER, rows, stale_days=7)
        self.assertIn("stale-open", codes(findings))

    def test_recent_edit_not_stale(self):
        _, findings = audit_rows(WORK_HEADER, [work_row()])
        self.assertNotIn("stale-open", codes(findings))

    def test_done_stale_not_flagged(self):
        _, findings = audit_rows(
            WORK_HEADER,
            [work_row(status="Done", due="2026-12-10",
                      created="2026-10-01",
                      edited="2026-11-01", done="Yes")])
        self.assertNotIn("stale-open", codes(findings))

    def test_missing_status(self):
        _, findings = audit_rows(
            WORK_HEADER, [work_row(status="")])
        self.assertIn("missing-status", codes(findings))

    def test_missing_due_date(self):
        _, findings = audit_rows(WORK_HEADER, [work_row(due="")])
        self.assertIn("missing-due-date", codes(findings))

    def test_invalid_due_not_missing(self):
        _, findings = audit_rows(
            WORK_HEADER, [work_row(due="next Friday")])
        self.assertNotIn("missing-due-date", codes(findings))

    def test_stuck_open(self):
        _, findings = audit_rows(
            WORK_HEADER, [work_row(status="Blocked")])
        self.assertIn("stuck-open", codes(findings))

    def test_done_future_due(self):
        _, findings = audit_rows(
            WORK_HEADER,
            [work_row(status="Done", due="2027-02-01",
                      done="Yes")])
        self.assertIn("done-future-due", codes(findings))

    def test_done_checkbox_open_status(self):
        _, findings = audit_rows(
            WORK_HEADER, [work_row(done="Yes")])
        self.assertIn("done-checkbox-open-status",
                      codes(findings))

    def test_done_status_unchecked_box(self):
        _, findings = audit_rows(
            WORK_HEADER,
            [work_row(status="Done", due="2026-12-10",
                      done="No")])
        self.assertIn("done-status-unchecked-box",
                      codes(findings))

    def test_checkbox_agrees_no_finding(self):
        _, findings = audit_rows(WORK_HEADER, [work_row()])
        self.assertNotIn("done-checkbox-open-status",
                         codes(findings))
        self.assertNotIn("done-status-unchecked-box",
                         codes(findings))

    def test_no_status_column_checkbox_decides_done(self):
        header = ["Name", "Assignee", "Due Date", "Done"]
        rows = [["Apollo Website", "Ana Ruiz",
                 "2026-12-10", "Yes"]]
        _, findings = audit_rows(header, rows)
        self.assertNotIn("overdue-open", codes(findings))

    def test_no_status_no_checkbox_all_open(self):
        header = ["Name", "Assignee", "Due Date"]
        rows = [["Apollo Website", "Ana Ruiz", "2026-12-10"]]
        _, findings = audit_rows(header, rows)
        self.assertIn("overdue-open", codes(findings))

    def test_unknown_status_treated_open(self):
        _, findings = audit_rows(
            WORK_HEADER,
            [work_row(status="Banana", due="2026-12-10")])
        self.assertIn("overdue-open", codes(findings))

    def test_edited_before_created(self):
        _, findings = audit_rows(
            WORK_HEADER,
            [work_row(created="2026-12-15",
                      edited="2026-12-10")])
        self.assertIn("edited-before-created", codes(findings))

    def test_future_edited(self):
        _, findings = audit_rows(
            WORK_HEADER, [work_row(edited="2027-01-03")])
        self.assertIn("future-date", codes(findings))

    def test_future_created(self):
        _, findings = audit_rows(
            WORK_HEADER,
            [work_row(created="2027-01-03",
                      edited="2027-01-04")])
        self.assertIn("future-date", codes(findings))

    def test_due_before_created(self):
        _, findings = audit_rows(
            WORK_HEADER,
            [work_row(status="Done", due="2026-12-05",
                      created="2026-12-10",
                      edited="2026-12-12", done="Yes")])
        self.assertIn("due-before-created", codes(findings))

    def test_range_end_before_start(self):
        _, findings = audit_rows(
            WORK_HEADER,
            [work_row(status="Done",
                      due="2026-12-20 \u2192 2026-12-10",
                      done="Yes")])
        self.assertIn("date-range-end-before-start",
                      codes(findings))

    def test_alias_headers_last_edited_time(self):
        header = ["Name", "Status", "Owner", "Deadline",
                  "Created time", "Last edited time"]
        rows = [["Apollo Website", "In progress", "",
                 "2027-01-10", "2026-10-01", "2026-11-01"]]
        _, findings = audit_rows(header, rows)
        self.assertIn("unassigned-open", codes(findings))
        self.assertIn("stale-open", codes(findings))

    def test_plain_date_column_is_due(self):
        header = ["Name", "Status", "Assignee", "Date"]
        rows = [["Apollo Website", "In progress",
                 "Ana Ruiz", "2026-12-10"]]
        _, findings = audit_rows(header, rows)
        self.assertIn("overdue-open", codes(findings))


class TestGenericColumnChecks(unittest.TestCase):
    def test_invalid_email(self):
        header = ["Name", "Contact Email"]
        rows = [["A page", "a@example.com"],
                ["B page", "b@example.com"],
                ["C page", "c@example.com"],
                ["D page", "not-an-email"]]
        _, findings = audit_rows(header, rows)
        self.assertIn("invalid-email", codes(findings))

    def test_invalid_url(self):
        header = ["Name", "Website"]
        rows = [["A page", "https://example.com/a"],
                ["B page", "https://example.com/b"],
                ["C page", "https://example.com/c"],
                ["D page", "htp://example.com/d"]]
        _, findings = audit_rows(header, rows)
        self.assertIn("invalid-url", codes(findings))

    def test_invalid_date(self):
        header = ["Name", "Due Date"]
        rows = [["A page", "2027-01-01"],
                ["B page", "2027-01-02"],
                ["C page", "2027-01-03"],
                ["D page", "next Friday"]]
        _, findings = audit_rows(header, rows)
        self.assertIn("invalid-date", codes(findings))

    def test_text_in_numeric(self):
        header = ["Name", "Budget"]
        rows = [["A page", "100"], ["B page", "200"],
                ["C page", "300"], ["D page", "about 400"]]
        _, findings = audit_rows(header, rows)
        self.assertIn("text-in-numeric", codes(findings))

    def test_formatted_number(self):
        header = ["Name", "Budget"]
        rows = [["A page", "100"], ["B page", "200"],
                ["C page", "300"], ["D page", "$9,750"]]
        _, findings = audit_rows(header, rows)
        self.assertIn("formatted-number", codes(findings))
        self.assertNotIn("text-in-numeric", codes(findings))

    def test_select_case_variants(self):
        rows = [work_row(status="Done", due="2026-12-10",
                         done="Yes"),
                work_row(name="Beacon App", status="done",
                         due="2026-12-11", done="Yes"),
                work_row(name="Comet Branding"),
                work_row(name="Delta Migration",
                         status="Not started")]
        _, findings = audit_rows(WORK_HEADER, rows)
        self.assertIn("select-case-variants", codes(findings))

    def test_select_near_duplicates(self):
        rows = [work_row(),
                work_row(name="Beacon App",
                         status="In-Progress"),
                work_row(name="Comet Branding",
                         status="Not started"),
                work_row(name="Delta Migration",
                         status="In review")]
        _, findings = audit_rows(WORK_HEADER, rows)
        self.assertIn("select-near-duplicates", codes(findings))

    def test_multi_select_tag_case_variants(self):
        header = ["Name", "Tags"]
        rows = [["A page", "website, Urgent"],
                ["B page", "mobile, urgent"],
                ["C page", "design, branding"],
                ["D page", "data, audit"]]
        _, findings = audit_rows(header, rows)
        self.assertIn("select-case-variants", codes(findings))

    def test_duplicate_tag(self):
        header = ["Name", "Tags"]
        rows = [["A page", "release, release"],
                ["B page", "mobile, backend"],
                ["C page", "design, branding"],
                ["D page", "data, audit"]]
        _, findings = audit_rows(header, rows)
        self.assertIn("duplicate-tag", codes(findings))

    def test_blank_column(self):
        header = ["Name", "Legacy Code"]
        rows = [["A page", ""], ["B page", ""],
                ["C page", ""], ["D page", ""]]
        _, findings = audit_rows(header, rows)
        self.assertIn("blank-column", codes(findings))

    def test_high_blank_rate(self):
        header = ["Name", "Sponsor"]
        rows = [["A page", "Acme"], ["B page", ""],
                ["C page", ""], ["D page", ""]]
        _, findings = audit_rows(header, rows)
        self.assertIn("high-blank-rate", codes(findings))

    def test_blank_warn_flag(self):
        header = ["Name", "Sponsor"]
        rows = [["A page", "Acme"], ["B page", "Globex"],
                ["C page", ""], ["D page", ""]]
        _, findings = audit_rows(header, rows, blank_warn=60)
        self.assertNotIn("high-blank-rate", codes(findings))

    def test_single_value_column(self):
        header = ["Name", "Team"]
        rows = [["A page", "Core"], ["B page", "Core"],
                ["C page", "Core"], ["D page", "Core"]]
        _, findings = audit_rows(header, rows)
        self.assertIn("single-value-column", codes(findings))

    def test_far_future_date(self):
        _, findings = audit_rows(
            WORK_HEADER, [work_row(due="2046-01-05")])
        self.assertIn("far-future-date", codes(findings))

    def test_far_past_date(self):
        _, findings = audit_rows(
            WORK_HEADER,
            [work_row(status="Done", due="2026-12-14",
                      created="1901-03-04",
                      edited="2026-12-14", done="Yes")])
        self.assertIn("far-past-date", codes(findings))

    def test_mixed_date_formats(self):
        rows = [work_row(), work_row(name="Beacon App",
                                     due="12/01/2027")]
        _, findings = audit_rows(WORK_HEADER, rows)
        self.assertIn("mixed-date-formats", codes(findings))

    def test_mixed_checkbox_values(self):
        rows = [work_row(),
                work_row(name="Beacon App", status="Done",
                         due="2026-12-10", done="TRUE")]
        _, findings = audit_rows(WORK_HEADER, rows)
        self.assertIn("mixed-checkbox-values", codes(findings))

    def test_whitespace_value(self):
        _, findings = audit_rows(
            WORK_HEADER, [work_row(name=" Apollo Website")])
        self.assertIn("whitespace-value", codes(findings))

    def test_very_long_text(self):
        header = ["Name", "Notes"]
        rows = [["A page", "word " * 300]]
        _, findings = audit_rows(header, rows)
        self.assertIn("very-long-text", codes(findings))

    def test_long_text_flag(self):
        header = ["Name", "Notes"]
        rows = [["A page", "word " * 300]]
        _, findings = audit_rows(header, rows, long_text=5000)
        self.assertNotIn("very-long-text", codes(findings))

    def test_skipped_checks_named(self):
        header = ["Name", "Status"]
        rows = [["Apollo Website", "In progress"]]
        records, findings = audit_rows(header, rows)
        summary = doctor.summarize(records, findings, AS_OF)
        joined = " ".join(summary["skipped_checks"])
        self.assertIn("unassigned", joined)
        self.assertIn("overdue", joined)
        self.assertIn("stale", joined)

    def test_health_score_formula(self):
        rows = [work_row(due="2026-12-10")]
        records, findings = audit_rows(WORK_HEADER, rows)
        summary = doctor.summarize(records, findings, AS_OF)
        errors = summary["errors"]
        warnings = summary["warnings"]
        expected = max(0, 100 - (100 * errors
                                 + 20 * warnings) // 1)
        self.assertEqual(summary["health_score"], expected)

    def test_risk_levels(self):
        self.assertEqual(doctor.risk_level(20), "HIGH")
        self.assertEqual(doctor.risk_level(6), "MEDIUM")
        self.assertEqual(doctor.risk_level(0), "LOW")


class TestExamplesAndCli(unittest.TestCase):
    def example(self, name):
        return os.path.join(EXAMPLES, name)

    def test_clean_example(self):
        code, out, _ = run_cli(
            [self.example("clean.csv"), "--as-of", "2026-12-27"])
        self.assertEqual(code, 0)
        self.assertIn("Health score: 100/100", out)
        self.assertIn("Errors: 0  Warnings: 0", out)

    def test_clean_example_strict(self):
        code, _, _ = run_cli(
            [self.example("clean.csv"), "--as-of", "2026-12-27",
             "--strict"])
        self.assertEqual(code, 0)

    def test_warnings_only_example(self):
        code, out, _ = run_cli(
            [self.example("warnings-only.csv"),
             "--as-of", "2026-12-27"])
        self.assertEqual(code, 0)
        self.assertIn("Errors: 0  Warnings: 15", out)
        self.assertIn("Health score: 75/100", out)

    def test_warnings_only_strict_fails(self):
        code, _, _ = run_cli(
            [self.example("warnings-only.csv"),
             "--as-of", "2026-12-27", "--strict"])
        self.assertEqual(code, 1)

    def test_warnings_only_check_passes(self):
        code, _, _ = run_cli(
            [self.example("warnings-only.csv"),
             "--as-of", "2026-12-27", "--check"])
        self.assertEqual(code, 0)

    def test_sample_example(self):
        code, out, _ = run_cli(
            [self.example("sample.csv"), "--as-of", "2026-12-27"])
        self.assertEqual(code, 1)
        self.assertIn("Pages: 39", out)
        self.assertIn("Errors: 20  Warnings: 28", out)
        self.assertIn("Health score: 35/100", out)

    def test_sample_fail_on_never(self):
        code, _, _ = run_cli(
            [self.example("sample.csv"), "--as-of", "2026-12-27",
             "--fail-on", "never"])
        self.assertEqual(code, 0)

    def test_sample_fail_on_warning(self):
        code, _, _ = run_cli(
            [self.example("warnings-only.csv"),
             "--as-of", "2026-12-27", "--fail-on", "warning"])
        self.assertEqual(code, 1)

    def test_json_output(self):
        code, out, _ = run_cli(
            [self.example("sample.csv"), "--as-of", "2026-12-27",
             "--json"])
        self.assertEqual(code, 1)
        report = json.loads(out)
        self.assertEqual(report["tool"], "notion-database-doctor")
        self.assertEqual(report["summary"]["errors"], 20)
        self.assertEqual(report["summary"]["warnings"], 28)
        self.assertEqual(report["summary"]["health_score"], 35)
        self.assertTrue(report["findings"])

    def test_format_json_matches_flag(self):
        _, out_flag, _ = run_cli(
            [self.example("clean.csv"), "--as-of", "2026-12-27",
             "--json"])
        _, out_format, _ = run_cli(
            [self.example("clean.csv"), "--as-of", "2026-12-27",
             "--format", "json"])
        self.assertEqual(out_flag, out_format)

    def test_csv_format(self):
        code, out, _ = run_cli(
            [self.example("sample.csv"), "--as-of", "2026-12-27",
             "--format", "csv"])
        self.assertEqual(code, 1)
        lines = out.strip().split("\n")
        self.assertEqual(lines[0], "record,code,severity,message")
        self.assertEqual(len(lines), 1 + 20 + 28)

    def test_verbose_shows_all(self):
        _, out, _ = run_cli(
            [self.example("sample.csv"), "--as-of", "2026-12-27",
             "--verbose"])
        self.assertNotIn("more (use --verbose)", out)

    def test_max_examples_truncates(self):
        _, out, _ = run_cli(
            [self.example("sample.csv"), "--as-of", "2026-12-27",
             "--max-examples", "1"])
        self.assertIn("more (use --verbose)", out)

    def test_out_file(self):
        target = write_temp("")
        try:
            code, out, _ = run_cli(
                [self.example("clean.csv"),
                 "--as-of", "2026-12-27", "--out", target])
            self.assertEqual(code, 0)
            self.assertEqual(out, "")
            with open(target, encoding="utf-8") as handle:
                self.assertIn("Health score: 100/100",
                              handle.read())
        finally:
            os.unlink(target)

    def test_missing_file_exit_2(self):
        code, _, err = run_cli(["no-such-file.csv"])
        self.assertEqual(code, 2)
        self.assertIn("error:", err)

    def test_bad_as_of_exit_2(self):
        code, _, err = run_cli(
            [self.example("clean.csv"), "--as-of", "banana"])
        self.assertEqual(code, 2)
        self.assertIn("--as-of", err)

    def test_bad_blank_warn_exit_2(self):
        code, _, _ = run_cli(
            [self.example("clean.csv"), "--blank-warn", "101"])
        self.assertEqual(code, 2)

    def test_negative_stale_days_exit_2(self):
        code, _, _ = run_cli(
            [self.example("clean.csv"), "--stale-days", "-1"])
        self.assertEqual(code, 2)

    def test_primary_missing_exit_2(self):
        code, _, err = run_cli(
            [self.example("clean.csv"), "--primary", "Nope"])
        self.assertEqual(code, 2)
        self.assertIn("--primary", err)

    def test_primary_flag_cli(self):
        code, out, _ = run_cli(
            [self.example("clean.csv"), "--as-of", "2026-12-27",
             "--primary", "Name"])
        self.assertEqual(code, 0)
        self.assertIn("Title column: Name", out)

    def test_stale_days_cli(self):
        code, out, _ = run_cli(
            [self.example("clean.csv"), "--as-of", "2026-12-27",
             "--stale-days", "3"])
        self.assertIn("stale-open", out)
        self.assertEqual(code, 0)

    def test_blank_warn_cli(self):
        code, out, _ = run_cli(
            [self.example("warnings-only.csv"),
             "--as-of", "2026-12-27", "--blank-warn", "90"])
        self.assertNotIn("high-blank-rate", out)
        self.assertEqual(code, 0)

    def test_version_flag(self):
        with self.assertRaises(SystemExit) as caught:
            run_cli(["--version"])
        self.assertEqual(caught.exception.code, 0)

    def test_empty_file_exit_2(self):
        path = write_temp("")
        try:
            code, _, _ = run_cli([path])
            self.assertEqual(code, 2)
        finally:
            os.unlink(path)

    def test_latin1_file_requires_explicit_encoding(self):
        with tempfile.NamedTemporaryFile(
                "w", encoding="latin-1", delete=False) as handle:
            handle.write("Name,Status\nCafé archive,Done\n")
        self.addCleanup(os.unlink, handle.name)
        args = [handle.name, "--as-of", "2026-12-27"]
        code, out, err = run_cli(args)
        self.assertEqual((code, out), (2, ""))
        self.assertIn("decode", err)
        self.assertNotIn("Traceback", err)

        code, out, _ = run_cli(args + ["--encoding", "latin-1"])
        self.assertEqual(code, 0)
        self.assertIn("Errors: 0  Warnings: 0", out)
        self.assertIn("Café archive", out)

    def test_windows_1252_stdin_keeps_stream_open(self):
        raw = "Name,Status\r\nCafé – menu,Done\r\n".encode("cp1252")
        with io.TextIOWrapper(io.BytesIO(raw), encoding="utf-8") as stream:
            with patch("sys.stdin", stream):
                code, out, _ = run_cli(
                    ["-", "--encoding", "windows-1252"])
            self.assertFalse(stream.closed)
        self.assertEqual(code, 0)
        self.assertIn("Café – menu", out)

    def test_invalid_encoding_exit_2(self):
        for name in ("not-a-codec", "base64"):
            with self.subTest(name=name):
                code, out, err = run_cli(
                    [self.example("clean.csv"), "--encoding", name])
                self.assertEqual((code, out), (2, ""))
                self.assertIn("--encoding", err)
                self.assertIn(name, err)
                self.assertNotIn("Traceback", err)

    def test_bom_header_handled(self):
        path = write_temp(
            "\ufeffName,Status\nApollo Website,In progress\n")
        try:
            code, out, _ = run_cli([path, "--as-of", "2026-12-27"])
            self.assertIn("Title column: Name", out)
            self.assertEqual(code, 0)
        finally:
            os.unlink(path)

    def test_summary_counts(self):
        with open(self.example("sample.csv"),
                  encoding="utf-8") as handle:
            text = handle.read()
        records, findings = audit_text(text)
        summary = doctor.summarize(records, findings, AS_OF)
        self.assertEqual(summary["pages"], 39)
        self.assertEqual(summary["open_pages"], 29)
        self.assertEqual(summary["done_pages"], 10)
        self.assertEqual(summary["duplicate_titles"], 2)
        self.assertEqual(summary["overdue_open"], 2)
        self.assertEqual(summary["unassigned_open"], 1)
        self.assertEqual(summary["stale_open"], 1)

    def test_finding_str(self):
        finding = doctor.Finding("Apollo", "overdue-open",
                                 "error", "late")
        self.assertIn("ERROR", str(finding))
        self.assertIn("overdue-open", str(finding))

    def test_finding_as_dict(self):
        finding = doctor.Finding("Apollo", "overdue-open",
                                 "error", "late")
        self.assertEqual(finding.as_dict()["record"], "Apollo")

    def test_semicolon_delimiter(self):
        path = write_temp(
            "Name;Status;Assignee\n"
            "Task 1;Done;Arya\n"
            "Task 2;In progress;Rahul\n"
        )
        try:
            code, out, _ = run_cli(
                [path, "--delimiter", ";"]
            )
            self.assertEqual(code, 0)
            self.assertIn("Pages: 2", out)
            self.assertIn("Columns: 3", out)
        finally:
            os.unlink(path)

    def test_default_comma_delimiter(self):
        path = write_temp(
            "Name,Status,Assignee\n"
            "Task 1,Done,Arya\n"
            "Task 2,In progress,Rahul\n"
        )
        try:
            code, out, _ = run_cli([path])
            self.assertEqual(code, 0)
            self.assertIn("Pages: 2", out)
            self.assertIn("Columns: 3", out)
        finally:
            os.unlink(path)

    def test_invalid_delimiter_exit_2(self):
        path = write_temp("Name,Status\nTask 1,Done\n")
        try:
            result = subprocess.run(
                [
                    sys.executable,
                    str(Path(doctor.__file__).resolve()),
                    path,
                    "--delimiter",
                    "||"
                ],
                capture_output=True,
                text=True
            )
            self.assertEqual(result.returncode, 2)
            self.assertIn(
                "delimiter must be exactly one character",
                result.stderr
            )
        finally:
            os.unlink(path)

    def test_pipe_delimiter(self):
        path = write_temp(
            "Name|Status|Assignee\n"
            "Task 1|Done|Arya\n"
        )
        try:
            code, out, _ = run_cli(
                [path, "--delimiter", "|"]
            )
            self.assertEqual(code, 0)
            self.assertIn("Pages: 1", out)
            self.assertIn("Columns: 3", out)
        finally:
            os.unlink(path)

if __name__ == "__main__":
    unittest.main()
