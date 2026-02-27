#!/usr/bin/env python3
"""Convert new PDFs in this folder to Markdown and open in BBEdit.

Triggered by launchd WatchPaths whenever the folder changes.
Uses marker-pdf for layout-aware, ML-based PDF → Markdown conversion.
Models are downloaded from HuggingFace on the first run (~1–2 GB).
"""

import sys
import fcntl
import logging
import subprocess
import time
from datetime import datetime, timedelta
from pathlib import Path

FOLDER = Path(__file__).parent
LOCK_FILE = FOLDER / ".convert.lock"
LOG_FILE = FOLDER / "convert.log"
MAX_AGE_HOURS = 24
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


def needs_conversion(pdf: Path) -> bool:
    md = pdf.with_suffix(".md")
    if not md.exists():
        return True
    return pdf.stat().st_mtime > md.stat().st_mtime


# ---------------------------------------------------------------------------
# Conversion
# ---------------------------------------------------------------------------

_converter = None  # cached across multiple PDFs in one run


def get_converter():
    global _converter
    if _converter is None:
        from marker.converters.pdf import PdfConverter
        from marker.models import create_model_dict
        from marker.config.parser import ConfigParser

        log.info("Loading marker models (may download on first run)…")
        models = create_model_dict()
        config = ConfigParser({"output_format": "markdown"})
        _converter = PdfConverter(
            artifact_dict=models,
            processor_list=config.get_processors(),
            renderer=config.get_renderer(),
            config=config.generate_config_dict(),
        )
        log.info("Models ready.")
    return _converter


def convert_pdf(pdf_path: Path):
    md_path = pdf_path.with_suffix(".md")
    log.info(f"Converting: {pdf_path.name}")

    try:
        converter = get_converter()
        rendered = converter(str(pdf_path))
        md_text = rendered.markdown

        # Prepend a title from the filename if the document has no H1
        if not md_text.lstrip().startswith("# "):
            title = pdf_path.stem.replace("_", " ").replace("-", " ")
            md_text = f"# {title}\n\n{md_text}"

        md_path.write_text(md_text, encoding="utf-8")
        log.info(f"  Saved: {md_path.name}")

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

        pdfs = [p for p in sorted(FOLDER.glob("*.pdf")) if needs_conversion(p)]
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
