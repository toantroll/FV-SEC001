import csv
import io
import os
import shutil
import sys
import unittest

PROJECT_DIRECTORY = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, PROJECT_DIRECTORY)

import campaign_analyzer

TESTS_DIRECTORY = os.path.join(PROJECT_DIRECTORY, "tests")
SAMPLE_FILE = os.path.join(TESTS_DIRECTORY, "data", "sample_campaigns.csv")
RESULTS_DIRECTORY = os.path.join(TESTS_DIRECTORY, "results")
HEADER = campaign_analyzer.OUTPUT_COLUMNS

EXPECTED_TOP_CTR = [
    ["CMP003", "1000", "100", "300.00", "10", "10.00%", "30.00"],
    ["CMP009", "1000", "90", "45.00", "9", "9.00%", "5.00"],
    ["CMP008", "1000", "80", "40.00", "2", "8.00%", "20.00"],
    ["CMP007", "1000", "70", "140.00", "7", "7.00%", "20.00"],
    ["CMP010", "1000", "60", "600.00", "6", "6.00%", "100.00"],
    ["CMP001", "2000", "100", "200.00", "10", "5.00%", "20.00"],
    ["CMP011", "1100", "44", "13.00", "4", "4.00%", "3.25"],
    ["CMP006", "4100", "120", "61.56", "12", "2.93%", "5.13"],
    ["CMP002", "2000", "50", "85.00", "5", "2.50%", "17.00"],
    ["CMP004", "500", "10", "50.00", "0", "2.00%", "N/A"],
]
EXPECTED_TOP_CPA = [
    ["CMP012", "1000", "10", "1.00", "1", "1.00%", "1.00"],
    ["CMP011", "1100", "44", "13.00", "4", "4.00%", "3.25"],
    ["CMP009", "1000", "90", "45.00", "9", "9.00%", "5.00"],
    ["CMP006", "4100", "120", "61.56", "12", "2.93%", "5.13"],
    ["CMP005", "0", "0", "10.00", "1", "N/A", "10.00"],
    ["CMP013", "3000", "33", "33.33", "3", "1.10%", "11.11"],
    ["CMP002", "2000", "50", "85.00", "5", "2.50%", "17.00"],
    ["CMP001", "2000", "100", "200.00", "10", "5.00%", "20.00"],
    ["CMP007", "1000", "70", "140.00", "7", "7.00%", "20.00"],
    ["CMP008", "1000", "80", "40.00", "2", "8.00%", "20.00"],
]


def read_result_rows(output_directory, file_name):
    """Read a result CSV and return its header and data rows."""
    with open(os.path.join(output_directory, file_name), newline="", encoding="utf-8") as result_file:
        all_rows = list(csv.reader(result_file))
    return all_rows[0], all_rows[1:]


def write_input_file(file_path, lines, line_ending="\r\n"):
    """Write a small input CSV with the given lines and line ending."""
    with open(file_path, "w", newline="", encoding="utf-8") as input_file:
        input_file.write(line_ending.join(lines) + line_ending)


class CampaignAnalyzerTest(unittest.TestCase):

    def setUp(self):
        """Create an empty result folder for the current test."""
        self.output_directory = os.path.join(RESULTS_DIRECTORY, self._testMethodName)
        shutil.rmtree(self.output_directory, ignore_errors=True)
        os.makedirs(self.output_directory, exist_ok=True)

    def run_analyzer(self, input_path, workers, chunk_size):
        """Run the CLI on an input file, writing its results into this test's result folder."""
        return campaign_analyzer.main(["--input", input_path, "--output-dir", self.output_directory,
                                       "--workers", str(workers), "--chunk-size", str(chunk_size)])

    def assert_expected_results(self):
        """Check that both result files match the expected rows for the sample data."""
        ctr_header, ctr_rows = read_result_rows(self.output_directory, "top10_ctr.csv")
        cpa_header, cpa_rows = read_result_rows(self.output_directory, "top10_cpa.csv")
        self.assertEqual(ctr_header, HEADER)
        self.assertEqual(cpa_header, HEADER)
        self.assertEqual(ctr_rows, EXPECTED_TOP_CTR)
        self.assertEqual(cpa_rows, EXPECTED_TOP_CPA)

    def test_single_worker_default_chunk(self):
        """One worker and the default 100MB chunk give the expected results."""
        self.assertEqual(self.run_analyzer(SAMPLE_FILE, 1, "100MB"), 0)
        self.assert_expected_results()

    def test_many_workers_tiny_chunks(self):
        """Chunk boundaries that cut lines in half (including 1-byte chunks) never change the results."""
        for chunk_size in (1, 7, 64, 333):
            with self.subTest(chunk_size=chunk_size):
                self.assertEqual(self.run_analyzer(SAMPLE_FILE, 4, chunk_size), 0)
                self.assert_expected_results()

    def test_unix_line_endings(self):
        """LF line endings give the same results as CRLF line endings."""
        with open(SAMPLE_FILE, encoding="utf-8", newline="") as sample_file:
            sample_lines = sample_file.read().split("\r\n")[:-1]
        unix_file = os.path.join(self.output_directory, "sample_lf.csv")
        write_input_file(unix_file, sample_lines, "\n")
        self.assertEqual(self.run_analyzer(unix_file, 3, 50), 0)
        self.assert_expected_results()

    def test_invalid_rows_are_logged(self):
        """Invalid fields and skipped rows are written to the log file with a summary."""
        self.assertEqual(self.run_analyzer(SAMPLE_FILE, 2, 100), 0)
        with open(os.path.join(self.output_directory, "app.log"), encoding="utf-8") as log_file:
            log_text = log_file.read()
        self.assertIn("invalid impressions='abc' for campaign CMP002", log_text)
        self.assertIn("invalid clicks='-5' for campaign CMP006", log_text)
        self.assertIn("invalid spend='nan' for campaign CMP008", log_text)
        self.assertIn("empty campaign_id, row skipped", log_text)
        self.assertIn("expected 6 columns, got 4", log_text)
        self.assertIn("Rows read: 20, skipped rows: 2, invalid fields set to null: 3, campaigns: 13", log_text)
        self.assertIn("Total run time:", log_text)

    def test_header_ignores_case_and_spaces(self):
        """A header with different case and extra spaces is accepted."""
        input_file = os.path.join(self.output_directory, "header_case.csv")
        write_input_file(input_file, [" Campaign_ID , DATE,Impressions ,clicks,SPEND, conversions",
                                      "A,2025-01-01,100,5,10.00,2"])
        self.assertEqual(self.run_analyzer(input_file, 2, 16), 0)
        _, ctr_rows = read_result_rows(self.output_directory, "top10_ctr.csv")
        self.assertEqual(ctr_rows, [["A", "100", "5", "10.00", "2", "5.00%", "5.00"]])

    def test_header_wrong_order_is_rejected(self):
        """A header with the right names in the wrong order stops the run without result files."""
        input_file = os.path.join(self.output_directory, "header_order.csv")
        write_input_file(input_file, ["date,campaign_id,impressions,clicks,spend,conversions",
                                      "2025-01-01,A,100,5,10.00,2"])
        self.assertEqual(self.run_analyzer(input_file, 2, 16), 1)
        self.assertFalse(os.path.exists(os.path.join(self.output_directory, "top10_ctr.csv")))

    def test_missing_input_file(self):
        """A missing input file returns an error exit code instead of crashing."""
        self.assertEqual(self.run_analyzer(os.path.join(self.output_directory, "missing.csv"), 1, 16), 1)

    def test_fewer_than_ten_campaigns_and_all_null(self):
        """With fewer than 10 campaigns all are listed; null metrics are left out of the ranking."""
        input_file = os.path.join(self.output_directory, "small.csv")
        write_input_file(input_file, ["campaign_id,date,impressions,clicks,spend,conversions",
                                      "B,2025-01-01,200,10,20.00,0",
                                      "A,2025-01-01,0,0,5.00,0"])
        self.assertEqual(self.run_analyzer(input_file, 2, 16), 0)
        _, ctr_rows = read_result_rows(self.output_directory, "top10_ctr.csv")
        _, cpa_rows = read_result_rows(self.output_directory, "top10_cpa.csv")
        self.assertEqual(ctr_rows, [["B", "200", "10", "20.00", "0", "5.00%", "N/A"]])
        self.assertEqual(cpa_rows, [])

    def test_chunk_size_parsing(self):
        """Chunk sizes accept byte counts and KB/MB/GB units."""
        self.assertEqual(campaign_analyzer.parse_size("100MB"), 100 * 1024 * 1024)
        self.assertEqual(campaign_analyzer.parse_size("512kb"), 512 * 1024)
        self.assertEqual(campaign_analyzer.parse_size("4096"), 4096)


def run_tests_and_save_report():
    """Run all tests, print the report and save it to tests/results/test_report.txt."""
    os.makedirs(RESULTS_DIRECTORY, exist_ok=True)
    report_buffer = io.StringIO()
    test_suite = unittest.defaultTestLoader.loadTestsFromTestCase(CampaignAnalyzerTest)
    test_result = unittest.TextTestRunner(stream=report_buffer, verbosity=2).run(test_suite)
    report_text = report_buffer.getvalue()
    with open(os.path.join(RESULTS_DIRECTORY, "test_report.txt"), "w", encoding="utf-8") as report_file:
        report_file.write(report_text)
    sys.stdout.write(report_text)
    return 0 if test_result.wasSuccessful() else 1


if __name__ == "__main__":
    sys.exit(run_tests_and_save_report())
