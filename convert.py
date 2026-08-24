#!/usr/bin/env python3
"""Convert new PDFs in this folder to Markdown and open in BBEdit.

Triggered by launchd WatchPaths whenever the folder changes.
Uses marker-pdf for layout-aware, ML-based PDF → Markdown conversion,
via the shared engine in convert_batch.py.
Models are downloaded from HuggingFace on the first run (~1–2 GB).
"""

import sys
import fcntl
import logging
import subprocess
import time
from datetime import datetime, timedelta
from pathlib import Path

# The conversion engine is shared with the batch runner in this same directory,
# so a future marker API change is one fix rather than two. Both scripts are run
# by absolute path, which puts this directory on sys.path.
from convert_batch import convert_one, needs_conversion, output_path

FOLDER = Path(__file__).parent
LOCK_FILE = FOLDER / ".convert.lock"
LOG_FILE = FOLDER / "convert.log"
# Converted pairs are deleted from this folder after this long, to stop it
# silting up. Note this removes the source PDF as well as the Markdown, so
# always copy files in — never move the only copy of something here.
MAX_AGE_HOURS = 24 * 7
STABILITY_TIMEOUT = 60  # seconds to wait for a file to finish writing

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(message)s",
    handlers=[
        logging.FileHandler(LOG_FILE),
    ],
)
log = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def notify(title: str, message: str, sound: bool = False):
    sound_clause = ' sound name "Glass"' if sound else ""
    script = f'display notification "{message}" with title "{title}"{sound_clause}'
    subprocess.run(["osascript", "-e", script], capture_output=True)


def wait_for_stable(path: Path, timeout: float = STABILITY_TIMEOUT) -> bool:
    """Return True once the file size has been unchanged for 1 second."""
    deadline = time.monotonic() + timeout
    prev_size = -1
    while time.monotonic() < deadline:
        try:
            size = path.stat().st_size
            if size > 0 and size == prev_size:
                return True
            prev_size = size
        except FileNotFoundError:
            return False
        time.sleep(0.5)
    return False


def convert_pdf(pdf_path: Path):
    """Convert one dropped PDF, then show it to the user.

    The conversion itself lives in convert_batch.convert_one, which this
    script and the batch runner share so the two cannot drift apart. What
    stays here is the drop-folder half of the job: opening the result and
    saying so.
    """
    md_path = output_path(pdf_path, None)
    log.info(f"Converting: {pdf_path.name}")

    try:
        n_chars = convert_one(pdf_path, md_path)
        log.info(f"  Saved: {md_path.name} ({n_chars:,} chars)")

        subprocess.run(["open", "-a", "BBEdit", str(md_path)], check=True)
        notify("PDF Converted", f"{pdf_path.name} → opened in BBEdit", sound=True)
        log.info(f"  Opened in BBEdit.")

    except ImportError as e:
        msg = f"Missing library: {e}. Run setup.sh to install dependencies."
        log.error(msg)
        notify("PDF Conversion Failed", msg)
    except Exception as e:
        log.error(f"Failed to convert {pdf_path.name}: {e}", exc_info=True)
        notify("PDF Conversion Failed", f"{pdf_path.name}: {e}")


# ---------------------------------------------------------------------------
# Cleanup
# ---------------------------------------------------------------------------

LOG_MAX_LINES = 1000


def cleanup_old_files():
    cutoff = datetime.now() - timedelta(hours=MAX_AGE_HOURS)
    for md in FOLDER.glob("*.md"):
        if md.stat().st_mtime < cutoff.timestamp():
            md.unlink()
            log.info(f"Deleted (>{MAX_AGE_HOURS}h old): {md.name}")
            pdf = md.with_suffix(".pdf")
            if pdf.exists():
                pdf.unlink()
                log.info(f"Deleted (>{MAX_AGE_HOURS}h old): {pdf.name}")


def trim_log():
    if not LOG_FILE.exists():
        return
    lines = LOG_FILE.read_text(encoding="utf-8").splitlines(keepends=True)
    if len(lines) > LOG_MAX_LINES:
        LOG_FILE.write_text("".join(lines[-LOG_MAX_LINES:]), encoding="utf-8")


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

def main():
    # Prevent concurrent runs if launchd fires multiple times rapidly
    lock_fd = open(LOCK_FILE, "w")
    try:
        fcntl.flock(lock_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        log.debug("Another instance is already running — exiting.")
        return

    try:
        cleanup_old_files()
        trim_log()

        pdfs = [p for p in sorted(FOLDER.glob("*.pdf"))
                if needs_conversion(p, output_path(p, None), overwrite=False)]
        if not pdfs:
            log.debug("No new PDFs found.")
            return

        for pdf in pdfs:
            if not wait_for_stable(pdf):
                log.warning(f"Timed out waiting for {pdf.name} to finish writing — skipping.")
                continue
            convert_pdf(pdf)

    finally:
        fcntl.flock(lock_fd, fcntl.LOCK_UN)
        lock_fd.close()
        LOCK_FILE.unlink(missing_ok=True)


if __name__ == "__main__":
    main()
