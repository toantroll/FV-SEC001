import argparse
import csv
import logging
import logging.handlers
import math
import multiprocessing
import os
import sys
import time
from concurrent.futures import ProcessPoolExecutor, as_completed

INPUT_COLUMNS = ["campaign_id", "date", "impressions", "clicks", "spend", "conversions"]
OUTPUT_COLUMNS = ["campaign_id", "total_impressions", "total_clicks", "total_spend", "total_conversions", "CTR", "CPA"]
TOP_LIMIT = 10
SIZE_UNITS = {"GB": 1024**3, "MB": 1024**2, "KB": 1024, "B": 1}
MAX_WINDOWS_WORKERS = 61
READ_BLOCK_SIZE = 1024 * 1024
LOOKBACK_SIZE = 4096
LOGGER = logging.getLogger("campaign_analyzer")


def parse_size(size_text):
    """Convert a size such as '100MB', '512KB' or '4096' into a positive number of bytes."""
    normalized_text = size_text.strip().upper()
    unit_name, number_text = "B", normalized_text
    for candidate_unit in SIZE_UNITS:
        if normalized_text.endswith(candidate_unit):
            unit_name, number_text = candidate_unit, normalized_text[: -len(candidate_unit)].strip()
            break
    try:
        size_in_bytes = int(float(number_text) * SIZE_UNITS[unit_name])
    except ValueError:
        raise argparse.ArgumentTypeError(f"invalid size: {size_text!r}")
    if size_in_bytes <= 0:
        raise argparse.ArgumentTypeError(f"size must be positive: {size_text!r}")
    return size_in_bytes


def parse_positive_int(value_text):
    """Convert a CLI value into a positive integer or raise an argparse error."""
    try:
        value = int(value_text)
    except ValueError:
        raise argparse.ArgumentTypeError(f"invalid integer: {value_text!r}")
    if value <= 0:
        raise argparse.ArgumentTypeError(f"value must be positive: {value_text!r}")
    return value


def parse_arguments(argv):
    """Define the CLI options, each with a default value, and parse them."""
    default_workers = os.cpu_count() or 1
    if sys.platform == "win32":
        default_workers = min(default_workers, MAX_WINDOWS_WORKERS)
    parser = argparse.ArgumentParser(description="Aggregate advertising campaign results from a large CSV file.")
    parser.add_argument("--input", default="data.csv", help="input CSV file (default: data.csv)")
    parser.add_argument("--output-dir", default="output", help="folder for result files (default: output)")
    parser.add_argument("--workers", type=parse_positive_int, default=default_workers,
                        help=f"number of worker processes (default: {default_workers})")
    parser.add_argument("--chunk-size", type=parse_size, default=parse_size("100MB"),
                        help="bytes per chunk, e.g. 100MB, 512KB (default: 100MB)")
    parser.add_argument("--log-file", default=None, help="log file path (default: <output-dir>/app.log)")
    parser.add_argument("--log-level", default="INFO", choices=["DEBUG", "INFO", "WARNING", "ERROR"],
                        help="log level (default: INFO)")
    arguments = parser.parse_args(argv)
    if arguments.log_file is None:
        arguments.log_file = os.path.join(arguments.output_dir, "app.log")
    return arguments


def configure_main_logging(log_file, log_level):
    """Send the main process logs to a log file that is overwritten on every run."""
    log_directory = os.path.dirname(os.path.abspath(log_file))
    os.makedirs(log_directory, exist_ok=True)
    for old_handler in list(LOGGER.handlers):
        LOGGER.removeHandler(old_handler)
        old_handler.close()
    file_handler = logging.FileHandler(log_file, mode="w", encoding="utf-8")
    file_handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s [%(processName)s] %(message)s"))
    LOGGER.addHandler(file_handler)
    LOGGER.setLevel(log_level)
    LOGGER.propagate = False
    return file_handler


def configure_worker_logging(log_queue, log_level):
    """Route a worker process's logs through a queue to the main process's log file."""
    for old_handler in list(LOGGER.handlers):
        LOGGER.removeHandler(old_handler)
    LOGGER.addHandler(logging.handlers.QueueHandler(log_queue))
    LOGGER.setLevel(log_level)
    LOGGER.propagate = False


def report(message):
    """Print a message to the console and write it to the log file."""
    print(message)
    LOGGER.info(message)


def read_data_start_offset(input_path):
    """Check that the header matches the input columns and return the byte offset where data rows start."""
    with open(input_path, "rb") as input_file:
        header_bytes = input_file.readline()
    if not header_bytes:
        raise ValueError(f"input file is empty: {input_path}")
    try:
        header_text = header_bytes.decode("utf-8-sig").rstrip("\r\n")
    except UnicodeDecodeError:
        raise ValueError("header is not valid UTF-8")
    header_columns = [column.strip().lower() for column in header_text.split(",")]
    if header_columns != INPUT_COLUMNS:
        raise ValueError(f"invalid header {header_columns}, expected {INPUT_COLUMNS}")
    return len(header_bytes)


def build_chunk_ranges(data_start_offset, file_size, chunk_size):
    """Split the data area of the file into (start, end) byte ranges of chunk_size bytes."""
    return [(chunk_start, min(chunk_start + chunk_size, file_size))
            for chunk_start in range(data_start_offset, file_size, chunk_size)]


def parse_non_negative_int(raw_value):
    """Return the value as a non-negative integer, or None if it is not one."""
    stripped_value = raw_value.strip()
    if stripped_value.isascii() and stripped_value.isdigit():
        return int(stripped_value)
    return None


def parse_non_negative_float(raw_value):
    """Return the value as a finite non-negative float, or None if it is not one."""
    try:
        value = float(raw_value)
    except ValueError:
        return None
    return value if math.isfinite(value) and value >= 0 else None


def parse_data_line(line_text, line_offset):
    """Cast one CSV line into (campaign_id, impressions, clicks, spend, conversions, invalid_field_count), or None to skip it."""
    fields = line_text.split(",")
    if len(fields) != len(INPUT_COLUMNS):
        LOGGER.warning("byte %d: expected %d columns, got %d, row skipped: %r",
                       line_offset, len(INPUT_COLUMNS), len(fields), line_text)
        return None
    campaign_id = fields[0].strip()
    if not campaign_id:
        LOGGER.warning("byte %d: empty campaign_id, row skipped: %r", line_offset, line_text)
        return None
    metric_values = []
    invalid_field_count = 0
    for column_name, field_index, parse_value in (("impressions", 2, parse_non_negative_int),
                                                  ("clicks", 3, parse_non_negative_int),
                                                  ("spend", 4, parse_non_negative_float),
                                                  ("conversions", 5, parse_non_negative_int)):
        value = parse_value(fields[field_index])
        if value is None:
            invalid_field_count += 1
            LOGGER.warning("byte %d: invalid %s=%r for campaign %s, set to null",
                           line_offset, column_name, fields[field_index], campaign_id)
            value = 0
        metric_values.append(value)
    return (campaign_id, *metric_values, invalid_field_count)


def find_line_start(input_file, position, data_start_offset):
    """Look back from position to the byte right after the previous newline, so the first line of a chunk is complete."""
    while position > data_start_offset:
        look_from = max(data_start_offset, position - LOOKBACK_SIZE)
        input_file.seek(look_from)
        newline_index = input_file.read(position - look_from).rfind(b"\n")
        if newline_index != -1:
            return look_from + newline_index + 1
        position = look_from
    return data_start_offset


def process_invalid_line(raw_line, line_offset, campaign_totals, chunk_stats):
    """Handle a line that failed the fast path: skip blank lines, otherwise validate field by field and log errors."""
    try:
        line_text = raw_line.decode("utf-8").rstrip("\r")
    except UnicodeDecodeError:
        chunk_stats["rows"] += 1
        chunk_stats["skipped_rows"] += 1
        LOGGER.warning("byte %d: line is not valid UTF-8, row skipped", line_offset)
        return
    if not line_text.strip():
        return
    chunk_stats["rows"] += 1
    parsed_row = parse_data_line(line_text, line_offset)
    if parsed_row is None:
        chunk_stats["skipped_rows"] += 1
        return
    campaign_id, impressions, clicks, spend, conversions, invalid_field_count = parsed_row
    chunk_stats["invalid_fields"] += invalid_field_count
    totals = campaign_totals.setdefault(campaign_id.encode("utf-8"), [0, 0, 0.0, 0])
    totals[0] += impressions
    totals[1] += clicks
    totals[2] += spend
    totals[3] += conversions


def process_lines(lines, first_line_offset, campaign_totals, chunk_stats):
    """Sum complete lines straight from their split fields; lines that fail the checks go to process_invalid_line."""
    get_totals = campaign_totals.get
    infinity = math.inf
    valid_rows = 0
    for line_index, line in enumerate(lines):
        fields = line.split(b",")
        if len(fields) == 6:
            campaign_id = fields[0].strip()
            try:
                impressions = int(fields[2])
                clicks = int(fields[3])
                spend = float(fields[4])
                conversions = int(fields[5])
            except ValueError:
                campaign_id = b""
            if campaign_id and impressions >= 0 and clicks >= 0 and conversions >= 0 and 0.0 <= spend < infinity:
                totals = get_totals(campaign_id)
                if totals is None:
                    campaign_totals[campaign_id] = [impressions, clicks, spend, conversions]
                else:
                    totals[0] += impressions
                    totals[1] += clicks
                    totals[2] += spend
                    totals[3] += conversions
                valid_rows += 1
                continue
        line_offset = first_line_offset + sum(len(previous_line) + 1 for previous_line in lines[:line_index])
        process_invalid_line(line, line_offset, campaign_totals, chunk_stats)
    chunk_stats["rows"] += valid_rows


def process_chunk(input_path, chunk_start, chunk_end, data_start_offset, file_size):
    """Sum the totals per campaign_id for every line whose newline falls inside [chunk_start, chunk_end)."""
    campaign_totals = {}
    chunk_stats = {"rows": 0, "skipped_rows": 0, "invalid_fields": 0}
    with open(input_path, "rb") as input_file:
        read_position = find_line_start(input_file, chunk_start, data_start_offset)
        input_file.seek(read_position)
        leftover = b""
        while read_position < chunk_end:
            block = input_file.read(min(READ_BLOCK_SIZE, chunk_end - read_position))
            if not block:
                break
            lines = (leftover + block if leftover else block).split(b"\n")
            first_line_offset = read_position - len(leftover)
            read_position += len(block)
            leftover = lines.pop()
            process_lines(lines, first_line_offset, campaign_totals, chunk_stats)
        if leftover and chunk_end >= file_size:
            process_lines([leftover], read_position - len(leftover), campaign_totals, chunk_stats)
    return {campaign_id.decode("utf-8", "replace"): totals for campaign_id, totals in campaign_totals.items()}, chunk_stats


def merge_campaign_totals(campaign_map, chunk_totals):
    """Add one chunk's per-campaign totals into the main campaign map."""
    for campaign_id, (impressions, clicks, spend, conversions) in chunk_totals.items():
        totals = campaign_map.setdefault(campaign_id, [0, 0, 0.0, 0])
        totals[0] += impressions
        totals[1] += clicks
        totals[2] += spend
        totals[3] += conversions


def safe_divide(numerator, denominator, scale=1.0):
    """Return numerator / denominator * scale, or None if the calculation fails."""
    try:
        result = numerator / denominator * scale
    except (ZeroDivisionError, TypeError, OverflowError):
        return None
    return result if math.isfinite(result) else None


def calculate_campaign_metrics(campaign_map):
    """Build one result row per campaign with its totals, CTR (percent) and CPA."""
    return [{"campaign_id": campaign_id,
             "total_impressions": impressions,
             "total_clicks": clicks,
             "total_spend": spend,
             "total_conversions": conversions,
             "CTR": safe_divide(clicks, impressions, 100.0),
             "CPA": safe_divide(spend, conversions)}
            for campaign_id, (impressions, clicks, spend, conversions) in campaign_map.items()]


def select_top_campaigns(campaign_rows):
    """Return the top campaigns by highest CTR and by lowest CPA, ignoring null values."""
    rows_with_ctr = [row for row in campaign_rows if row["CTR"] is not None]
    rows_with_cpa = [row for row in campaign_rows if row["CPA"] is not None]
    highest_ctr = sorted(rows_with_ctr, key=lambda row: (-row["CTR"], row["campaign_id"]))[:TOP_LIMIT]
    lowest_cpa = sorted(rows_with_cpa, key=lambda row: (row["CPA"], row["campaign_id"]))[:TOP_LIMIT]
    return highest_ctr, lowest_cpa


def format_output_row(row):
    """Format a result row for the CSV: 2 decimal places for floats, CTR as a percentage, null as N/A."""
    return [row["campaign_id"],
            row["total_impressions"],
            row["total_clicks"],
            f"{row['total_spend']:.2f}",
            row["total_conversions"],
            "N/A" if row["CTR"] is None else f"{row['CTR']:.2f}%",
            "N/A" if row["CPA"] is None else f"{row['CPA']:.2f}"]


def write_result_file(output_path, rows):
    """Write (and overwrite) a result CSV file with the output columns."""
    with open(output_path, "w", newline="", encoding="utf-8") as output_file:
        csv_writer = csv.writer(output_file)
        csv_writer.writerow(OUTPUT_COLUMNS)
        csv_writer.writerows(format_output_row(row) for row in rows)


def run_analysis(arguments, file_handler):
    """Read the file in parallel chunks, merge the totals, calculate the metrics and write the result files."""
    data_start_offset = read_data_start_offset(arguments.input)
    file_size = os.path.getsize(arguments.input)
    chunk_ranges = build_chunk_ranges(data_start_offset, file_size, arguments.chunk_size)
    report(f"Header is valid, {len(chunk_ranges)} chunk(s) to process")
    campaign_map = {}
    total_stats = {"rows": 0, "skipped_rows": 0, "invalid_fields": 0}
    failed_chunk_count = 0
    log_queue = multiprocessing.Queue()
    log_listener = logging.handlers.QueueListener(log_queue, file_handler)
    log_listener.start()
    try:
        with ProcessPoolExecutor(max_workers=arguments.workers, initializer=configure_worker_logging,
                                 initargs=(log_queue, arguments.log_level)) as executor:
            pending_chunks = {executor.submit(process_chunk, arguments.input, chunk_start, chunk_end,
                                              data_start_offset, file_size):
                              (chunk_start, chunk_end) for chunk_start, chunk_end in chunk_ranges}
            for finished_future in as_completed(pending_chunks):
                chunk_start, chunk_end = pending_chunks.pop(finished_future)
                try:
                    chunk_totals, chunk_stats = finished_future.result()
                except Exception:
                    failed_chunk_count += 1
                    LOGGER.exception("chunk %d-%d failed", chunk_start, chunk_end)
                    continue
                merge_campaign_totals(campaign_map, chunk_totals)
                for stat_name, stat_value in chunk_stats.items():
                    total_stats[stat_name] += stat_value
                LOGGER.debug("chunk %d-%d merged: %s", chunk_start, chunk_end, chunk_stats)
    finally:
        log_listener.stop()
        log_queue.close()
    highest_ctr, lowest_cpa = select_top_campaigns(calculate_campaign_metrics(campaign_map))
    write_result_file(os.path.join(arguments.output_dir, "top10_ctr.csv"), highest_ctr)
    write_result_file(os.path.join(arguments.output_dir, "top10_cpa.csv"), lowest_cpa)
    report(f"Rows read: {total_stats['rows']}, skipped rows: {total_stats['skipped_rows']}, "
           f"invalid fields set to null: {total_stats['invalid_fields']}, campaigns: {len(campaign_map)}")
    report(f"Results written to {os.path.abspath(arguments.output_dir)}")
    if failed_chunk_count:
        LOGGER.error("%d chunk(s) failed, results are incomplete", failed_chunk_count)
        print(f"ERROR: {failed_chunk_count} chunk(s) failed, results are incomplete (see log)", file=sys.stderr)
        return 1
    return 0


def main(argv=None):
    """Run the CLI: show the configuration, run the analysis and show the total run time."""
    start_time = time.perf_counter()
    arguments = parse_arguments(argv)
    os.makedirs(arguments.output_dir, exist_ok=True)
    file_handler = configure_main_logging(arguments.log_file, arguments.log_level)
    exit_code = 1
    try:
        report("Configuration:")
        for option_name, option_value in vars(arguments).items():
            report(f"  {option_name}: {option_value}")
        exit_code = run_analysis(arguments, file_handler)
    except (OSError, ValueError) as error:
        LOGGER.error("%s", error)
        print(f"ERROR: {error}", file=sys.stderr)
    except Exception:
        LOGGER.exception("unexpected error")
        print("ERROR: unexpected error, see the log file", file=sys.stderr)
    finally:
        report(f"Total run time: {time.perf_counter() - start_time:.2f}s")
        file_handler.close()
        LOGGER.removeHandler(file_handler)
    return exit_code


if __name__ == "__main__":
    sys.exit(main())
