# Campaign Analyzer CLI

A command-line tool that reads a large advertising CSV file, adds up the results for each campaign in parallel, and writes two reports:

- `top10_ctr.csv`: the 10 campaigns with the highest CTR (click-through rate)
- `top10_cpa.csv`: the 10 campaigns with the lowest CPA (cost per acquisition)

The file is read in chunks by several processes, line by line, so it is never loaded into memory in full. Multi-GB files work with a small, fixed amount of memory.

## Setup

### Option 1: Local Python
1. Install **Python 3.13** (Windows, macOS or Linux).
2. Clone the repository:
   ```bash
   git clone https://github.com/toantroll/FV-SEC001.git
   cd FV-SEC001
   ```
3. There is nothing else to install. The program uses only the Python standard library.

### Option 2: Docker
```bash
docker build -t campaign-analyzer .
```

## How to run

### Local
```bash
# Every option has a default: reads ./data.csv and writes to ./output
python campaign_analyzer.py

# All options set
python campaign_analyzer.py --input data.csv --output-dir output --workers 8 --chunk-size 100MB --log-file output/app.log --log-level INFO

# Try it on the sample data
python campaign_analyzer.py --input tests/data/sample_campaigns.csv --output-dir output

# Show help
python campaign_analyzer.py --help
```

| Option | Default | Description |
|---|---|---|
| `--input` | `data.csv` | Input CSV file |
| `--output-dir` | `output` | Folder for the result files (overwritten on each run) |
| `--workers` | number of CPU cores (at most 61 on Windows) | Number of worker processes |
| `--chunk-size` | `100MB` | Bytes per chunk, e.g. `512KB`, `100MB`, `1GB`, `4096` |
| `--log-file` | `<output-dir>/app.log` | Log file (overwritten on each run) |
| `--log-level` | `INFO` | `DEBUG`, `INFO`, `WARNING` or `ERROR` |

Exit code `0` means success. Exit code `1` means the input file is missing, the header is invalid, or a chunk failed.

### Docker
The image writes results to `/output`. Mount your data folder at `/data` and your output folder at `/output`.

```powershell
# PowerShell
docker run --rm -v "${PWD}/data:/data" -v "${PWD}/output:/output" campaign-analyzer --input /data/data.csv --workers 8
```
```bash
# Linux / macOS
docker run --rm -v "$(pwd)/data:/data" -v "$(pwd)/output:/output" campaign-analyzer --input /data/data.csv --workers 8
```

### Tests
```bash
python tests/test_campaign_analyzer.py
```
The report is saved to `tests/results/test_report.txt`. Each test's output files and log are saved in `tests/results/<test_name>/`.

## Input and output

**Input CSV** (UTF-8, comma-separated, CRLF or LF line endings):
```
campaign_id,date,impressions,clicks,spend,conversions
CMP001,2025-01-01,12000,300,45.50,12
```
- **Header:** the column names must match exactly and appear in this order. Letter case and surrounding spaces are ignored. Any other header stops the program with an error.
- **Validated fields:** `campaign_id`, `impressions`, `clicks`, `spend` and `conversions`. A negative, non-numeric or non-finite value is set to null (counted as 0), and a warning is logged.
- **Skipped rows:** a row with an empty `campaign_id` or the wrong number of columns is skipped and logged.
- **Duplicate rows:** these are allowed and added up.

**Output CSV** (`top10_ctr.csv` and `top10_cpa.csv`):
```
campaign_id,total_impressions,total_clicks,total_spend,total_conversions,CTR,CPA
CMP003,1000,100,300.00,10,10.00%,30.00
```
- **Formulas:** `CTR = total_clicks / total_impressions`, shown as a percentage. `CPA = total_spend / total_conversions`. All decimals use 2 places.
- **N/A values:** a CTR or CPA that cannot be calculated (for example, division by zero) is written as `N/A` and left out of the ranking.
- **Sorting:** `top10_ctr.csv` is sorted by CTR, highest first. `top10_cpa.csv` is sorted by CPA, lowest first. Ties are sorted by `campaign_id`. If there are fewer than 10 campaigns, all of them are listed.

## How it works
1. **Initialize:** parse the CLI options and show the configuration.
2. **Check the header:** confirm it matches the expected columns, then split the data into byte ranges of `--chunk-size`.
3. **Process chunks in parallel:** each worker process reads its byte range line by line. A line belongs to the chunk where it starts: the worker skips the partial line at the start of its range and reads past the end to finish its last line, so no line is lost or counted twice. The worker only adds up totals per `campaign_id`.
4. **Merge:** the main process adds each worker's totals into the main map as the worker finishes. Only the main process changes the map, so no lock is needed and there are no race conditions.
5. **Report:** after all workers finish, calculate CTR and CPA, rank the campaigns, and write the two result files. The total run time is shown at the end.

All logs, including those from the workers (sent through a queue), go to one log file.

## Libraries used
Only the **Python 3.13 standard library** is used, with no third-party packages:

| Module | Purpose |
|---|---|
| `argparse` | CLI options and defaults |
| `concurrent.futures` (`ProcessPoolExecutor`) | Parallel chunk processing |
| `multiprocessing` | Queue that carries worker logs to the main process |
| `logging`, `logging.handlers` | File logging, `QueueHandler` / `QueueListener` |
| `csv` | Writing the result files |
| `math`, `os`, `sys`, `time` | Validation, file sizes, exit codes, timing |
| `unittest` | Tests |

For the benchmark below, `psutil` was installed in a separate folder to measure memory. The program itself does not need it.

## Performance (1 GB file)

**Test machine:** Intel Core i5-14400F (16 logical CPUs), 24 GB RAM, Windows 11 Pro, Python 3.13.17.

**Test file:** 1.08 GB (1,081,021,329 bytes), 25,200,000 rows, 10,000 campaigns, CRLF line endings, randomly generated.

| Workers | Chunk size | Processing time | Peak memory (all processes) | Peak memory per process |
|---|---|---|---|---|
| 16 (default) | 100MB | **8.5 s** | **265 MB** | main 28 MB, worker 22 MB |
| 8 | 100MB | 11.5 s | 200 MB | main 28 MB, worker 22 MB |
| 4 | 100MB | 15.5 s | 116 MB | main 28 MB, worker 23 MB |
| 1 | 100MB | 48.6 s | 50 MB | main 29 MB, worker 22 MB |

- **Processing time** is the program's own `Total run time`, measured from start to finish.
- **Peak memory** is the highest combined resident memory (RSS) of the main process and all its worker processes. `psutil` sampled it every 50 ms.
- **Memory does not grow with file size.** Each worker uses about 22 MB, whatever the file or chunk size, because it streams lines instead of loading its chunk. Total memory is roughly *main process + workers × ~22 MB*.
- **Results are the same for every worker count.** All four runs produced identical `top10_ctr.csv` and `top10_cpa.csv` files.

To create a similar test file:
```python
import random
with open("data_1gb.csv", "w", newline="") as f:
    f.write("campaign_id,date,impressions,clicks,spend,conversions\r\n")
    while f.tell() < 1024**3:
        f.write("".join(f"CMP{random.randint(1,10000):05d},2025-{random.randint(1,12):02d}-{random.randint(1,28):02d},"
                        f"{random.randint(0,100000)},{random.randint(0,5000)},{random.uniform(0,5000):.2f},{random.randint(0,200)}\r\n"
                        for _ in range(200000)))
```

## Project structure
```
campaign_analyzer.py          # the whole program (single file)
Dockerfile, .dockerignore     # Docker image (python:3.13-slim)
PROMPTS.md                    # plan and agreed decisions
tests/
  test_campaign_analyzer.py   # unittest suite, saves its report
  data/sample_campaigns.csv   # sample data with valid and invalid rows
  results/                    # saved test results
```
