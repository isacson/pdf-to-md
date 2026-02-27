# pdf-to-md

Watches a folder for dropped PDFs and converts them to Markdown, then opens the result automatically in BBEdit. Converted files are cleaned up after 24 hours.

## How it works

- **Trigger:** macOS `launchd` with `WatchPaths` — no persistent background process. The conversion script is launched by the OS only when the folder changes, runs, then exits.
- **Conversion:** [marker-pdf](https://github.com/VikParuchuri/marker) — an ML-based converter that understands page layout, multi-column text, reading order, tables, and footnotes. Handles both text-based and scanned PDFs.
- **Output:** Markdown file saved alongside the PDF, opened in BBEdit.
- **Cleanup:** `.md` files older than 24 hours are deleted on each run.

## Setup

**Prerequisites:** macOS, [Homebrew](https://brew.sh), BBEdit.

```bash
bash setup.sh
```

This will:
1. Install `tesseract` and `poppler` via Homebrew (used as fallback dependencies)
2. Create a `.venv` and install Python packages (`marker-pdf`)
3. Register and start a `launchd` agent (`com.adam.pdf-to-md`)

On the **first conversion**, marker will download its ML models (~1–2 GB) to `~/Library/Caches/datalab/`. Subsequent conversions load from cache.

## Usage

Drop any PDF into this folder. A Markdown file will appear and open in BBEdit within ~30–60 seconds (after the initial model download).

## Management

```bash
# View conversion log
tail -f convert.log

# Stop the watcher
launchctl unload ~/Library/LaunchAgents/com.adam.pdf-to-md.plist

# Restart the watcher
launchctl load ~/Library/LaunchAgents/com.adam.pdf-to-md.plist
```
