# 1.Project Overview
## Introduction
Build a CLI that reads a CSV file and analyzes advertising campaign results. The CLI uses multithreading to read data lines in parallel to speed up data reading, then performs calculations and analysis on each thread before merging the results into a shared storage for data analysis.

## System Requirements
- Language: Python 3.13
- OS: cross-platform (all OSes supported)
- Docker build

# 2. Data Structure
## Input CSV
|Column|	Type|	Description|
|---|---|---|
|campaign_id	|string	|Campaign ID|
|date|	string|	Date in YYYY-MM-DD format
|impressions|	integer|	Number of impressions
|clicks|	integer|	Number of clicks
|spend|	float|	Advertising cost (USD)
|conversions|	integer|	Number of conversions
## Output CSV
|Column|	Type|	Description|
|---|---|---|
|campaign_id 	|string	|Campaign ID|
|total_impressions |	integer|	Total number of impressions
|total_clicks |	integer|	Total number of clicks
|total_spend |	float|	Total cost (USD)
|total_conversions|	integer|	Total number of conversions
|CTR    |	float|	Click-through rate (total_clicks / total_impressions)
|CPA       |	float|	Cost per acquisition (total_spend / total_conversions)

# 3. Program Flow
## Step 1: Init
- Initialize the CLI with parameters to configure the run: input file, output folder, max threads, chunk size, ...
- Besides requiring the user to enter parameters, always provide default values for all parameters
- Initialize a map to store the Output CSV data
## Step 2: Read file and validate data
- Check whether the file has the correct format: does the first line match the input CSV format? If the file does not meet the requirements, report an error
- Split the file into chunks for reading based on chunk size. Note: a chunk boundary may cut a line in half, so at the start of each chunk, read back a buffer region to recover complete lines
- Validate each data line by casting the raw string into an input CSV object. Check whether each field has a valid format; if not, set that field to null and log the error
## Step 3: Calculate on each thread after reading
For each `campaign_id`, compute:

- `total_impressions`
- `total_clicks`
- `total_spend`
- `total_conversions`
- `CTR` = total_clicks / total_impressions  
- `CPA` = total_spend / total_conversions  
  - If conversions = 0, ignore or return `null` for CPA

## Step 4: Merge data into the main map
- Ensure synchronized processing to avoid race conditions that cause incorrect data
- Recalculate the same metrics as in Step 3, this time to update the main data map
## Step 5: Generate result files
### **A. Top 10 campaigns with the highest CTR**
### **B. Top 10 campaigns with the lowest CPA**

# Coding Rules
- Only comment at the top of each function: a short description of what the function does
- Write concise code in a single file
- Use clear, explicit names for variables and functions
- Use sensible error handling and try/catch so the program keeps running when it encounters data errors
# Logging
- Output all runtime logs to a log file
- Display the configuration parameters at startup and the total run time when the CLI finishes
# Testing
- Create simple sample data to test the program's correctness, and save the test results so they can be reviewed later

-----
User

Please review my plan and list any questions I need to answer before we start coding.
-----
Agent

The plan is clear on the overall flow, but a few open points would change the code. I've put the most important first and given a suggested answer for each, so you can just reply "OK" or correct it.

1. Questions that change the design

Q1. Threads or processes?
On standard Python 3.13, threads can't run Python code in parallel. Parsing and validating CSV lines is CPU work, so multithreading will barely speed it up (file reading may overlap a little). The options are:
- (a) Use threads as written, and accept that the speed-up will be small.
- (b) Use processes (ProcessPoolExecutor). This gives a real speed-up with almost the same structure.
- (c) Use the free-threaded Python 3.13 build (python3.13t). This gives real parallel threads, but it's experimental and harder to set up in Docker.

Suggestion: (b), with a --mode thread|process switch if the brief requires "multithreading". Does the exam require threads specifically?

Q2. What is the chunk size measured in, and how should cut lines be handled?
Suggestion: measure it in bytes, defaulting to about 8 MB. Each worker seeks to its start offset. Every worker except the first skips the partial first line. Each worker then reads past its end offset to finish its last line. This covers what "read back a buffer region" is meant to do, without reading the same data twice. Is that OK?

Q3. How big are the input files?
Tens of MB or many GB? This decides whether the file can be loaded into memory or must be streamed, and what the defaults should be.

2. Data validation rules

Q4. If one field is invalid and set to null, what happens to the row?
- (a) Skip the whole row in the totals.
- (b) Count the null field as 0 and keep the valid fields.
- (c) Drop the row only if campaign_id is invalid.

Suggestion: a missing or empty campaign_id drops the row; any other null field counts as 0.

Q5. What counts as "valid"?
- Is a negative value invalid?
- If clicks > impressions or conversions > clicks, is that an error or allowed?
- Should date be checked as a real calendar date, or only for the YYYY-MM-DD pattern? Is date used anywhere else? It isn't in the output.
- Should "1.0" be accepted as an integer?

Q6. How strict is the header check?
Must the columns be exactly these, in this order? Or can columns be in any order, with extra columns, different letter case, or spaces? Suggestion: the same column names in any order, ignoring case and spaces.

Q7. What file formats should be accepted?
UTF-8 with or without a BOM? Comma separator only? Quoted fields such as "a,b"? Windows line endings (CRLF)? Blank lines? Note that byte-offset chunking is much simpler if fields never contain line breaks inside quotes.

Q8. Duplicate rows (same campaign and date): add them up, or keep only one?
Suggestion: add them up.

3. Calculations and output

Q9. Can we skip working out CTR and CPA in Step 3?
Each worker only needs to add up the totals. Ratios can't be combined across workers, so Step 4 must recalculate them from the merged totals anyway.

Q10. How should CTR be written?
As a ratio (0.0523) or a percentage (5.23)? How many decimal places for CTR, CPA and spend? Suggestion: a ratio with 4 decimal places, and 2 decimal places for money.

Q11. What if impressions = 0?
The plan only covers conversions = 0. Suggestion: CTR is null.

Q12. Should campaigns with a null CPA be left out of "lowest CPA"?
Suggestion: yes. Also, how should ties be broken? Suggestion: by campaign_id.

Q13. Which output files should be written?
- Only top10_ctr.csv and top10_cpa.csv?
- Should there also be a full summary file with all campaigns?
- What should the files be called?
- Should existing files be overwritten?
- If there are fewer than 10 campaigns, should the output just list what exists?

4. CLI, logging and environment

Q14. What are the default values?
Suggestion: --input data.csv, --output-dir ./output, --workers <CPU count>, --chunk-size 8MB, --log-file ./output/app.log, --log-level INFO. Can I use argparse (built into Python) and no outside packages?

Q15. What should be logged?
On a large dirty file, logging every invalid field could create a huge log. Should there be a limit, such as the first N errors plus a summary count? Should logs also show in the terminal, or only go to the file? Do you want an exit code that isn't 0 when the header is invalid?

Q16. "Single file" scope:
I assume the program is one .py file, with the Dockerfile, sample data and tests kept separate. Is that OK?

Q17. Docker:
What base image should be used? Suggestion: python:3.13-slim. Input and output would be mounted as folders, for example docker run -v ./data:/data .... Do you also need a docker-compose.yml?

5. Testing

Q18. How should tests run and be saved?
- Should they use pytest or a plain script?
- Where should results be saved, and in what format? Suggestion: tests/results/report.txt plus the expected and actual CSV files.
- Should there be a test that runs with 1 worker and with N workers and checks that the results match? That catches race conditions and chunk-cut problems.

6. Issues I noticed in the plan

- Unclear CPA rule: "Ignore or return null" needs one choice (see Q12).
- Step 4 race conditions: These are easy to avoid. Each worker returns its own result, and the main thread merges them, so no lock is needed. Say if you specifically want a shared map with a lock to show synchronization.
- Comment rule: "Only comment at the top of each function" rules out comments inside functions, including ones explaining the chunk-cut logic. Is that intended?

The ones that matter most are Q1, Q2, Q4 and Q13. Once those are answered, I can start coding and use my suggestions for the rest.
----
USER

Q1: b

Q2: default 100MB

Q3: many GB, can't load file into memory(cause memory leak)

Q4: your suggestion

Q5: should check valid filed used analysising data

Q6: must exactly column name and order, can ignore case and spaces

Q7: file is UTF-8, Comma separator only and line endings base on OS but still focus on windows line endings

Q8: allow duplicate row

Q9: We need calculate total by campaign id for reducing calculating time on step 4. Step 4 only plus total. Finally, all woker done, we calculate CTR and CPA

Q10: display percent and 2 decimal places for all floating

Q11: CTR and CPA calculate may be error, if error conver it is null and display N/A

Q12: null is not lowest

Q13: only top10_ctr.csv and top10_cpa.csv and overwitten. if data fewer than 10, output list exists. Top 10 highest must order by CTR desc and top 10 lowest CPA must order by CPA asc

Q14: your suggestion

Q15: a single file and overwritten

Q16: your suggestion

Q17: your suggestion

Q18: your suggestion
---
User

Make the per-line processing even faster. There's no need to cast each line to an object; just split the string and read the fields by index. There's no need to use readline either; split the chunk into lines directly. And for the first line of the first chunk, seek back to earlier offsets to get the complete line.
