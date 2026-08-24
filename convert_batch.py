#!/usr/bin/env python3
"""
convert_batch.py — Convert an explicit list of PDFs to Markdown.

A batch counterpart to convert.py. That script is a drop-folder watcher, and
three of its behaviours are wrong for bulk work on files that live elsewhere:
it only looks in its own directory, it opens every result in BBEdit, and
`cleanup_old_files()` eventually deletes both the Markdown *and the source PDF*
(after MAX_AGE_HOURS, currently a week). This script shares the conversion
engine and none of that.
It reads a queue of paths, writes Markdown, and deletes nothing, ever.

    /Users/adam/.venvs/pdf-to-md/bin/python3 convert_batch.py queue.txt

The queue file holds one path per line. Blank lines and lines starting with '#'
are ignored, so a queue can be annotated or partly commented out between runs.
Pass '-' to read the queue from stdin instead, which is convenient when the
list comes out of a database query rather than a file.

Marker loads several GB of models, which takes far longer than converting a
small document. So the whole queue is validated *before* the models are
touched: a typo in the last line is reported in the first second rather than
twenty minutes in. For the same reason the converter is built once and reused
across every file in the run.

Interrupting is safe. Documents already converted are skipped on the next run
unless --overwrite is given, so a long batch can be stopped and resumed.
"""

import argparse
import logging
import sys
import time
import unicodedata
from pathlib import Path
from typing import Iterable, Optional

log = logging.getLogger("convert_batch")

# Cached across the whole run — building this is the expensive part.
_converter = None

# marker's own OCR already runs a local vision model (surya-ocr-2 on llama.cpp).
# --use-llm adds a *second* pass in which an LLM refines tables, forms and
# inline maths. Routed through Ollama so nothing leaves this machine.
DEFAULT_OLLAMA_URL = "http://localhost:11434"
# gemma3:27b-it-qat, specifically. marker requires *structured* output — it does
# json.loads() on the reply — and vision capability alone is not enough. Tested
# on a blank page: gemma3 returned clean JSON under the requested key and
# correctly reported no text, while qwen3.8:27b-mlx (also vision-capable) wrapped
# its reply in a markdown code fence, used the wrong key, and invented text that
# was not there. A fenced reply fails json.loads and marker silently drops the
# block, so the wrong model looks like it is working while doing nothing.
DEFAULT_LLM_MODEL = "gemma3:27b-it-qat"


def get_converter(use_llm: bool = False,
                  llm_model: str = DEFAULT_LLM_MODEL,
                  ollama_url: str = DEFAULT_OLLAMA_URL):
    """
    Build the marker PDF converter, loading models on first use.

    The converter is cached for the life of the process, so the settings given
    on the first call are the ones that apply. Callers that need the refinement
    pass must therefore prime it before converting anything, which main() does.

    The refinement model must be **vision-capable** — marker sends it page
    images, not text. A text-only model will fail at request time, not here.
    """
    global _converter
    if _converter is None:
        from marker.converters.pdf import PdfConverter
        from marker.models import create_model_dict
        from marker.config.parser import ConfigParser

        options: dict = {"output_format": "markdown"}
        if use_llm:
            options.update({
                "use_llm": True,
                "llm_service": "marker.services.ollama.OllamaService",
                "ollama_base_url": ollama_url,
                "ollama_model": llm_model,
            })
            log.info("LLM refinement enabled via Ollama (%s at %s)",
                     llm_model, ollama_url)

        log.info("Loading marker models (may download on first run)...")
        started = time.monotonic()
        models = create_model_dict()
        config = ConfigParser(options)
        _converter = PdfConverter(
            artifact_dict=models,
            processor_list=config.get_processors(),
            renderer=config.get_renderer(),
            llm_service=config.get_llm_service(),
            config=config.generate_config_dict(),
        )
        log.info("Models ready in %.1fs", time.monotonic() - started)
    return _converter


def read_queue(source: str) -> list[Path]:
    """
    Read the queue file into a list of paths.

    Blank lines and '#' comments are dropped. Paths are NFC-normalised because
    a list pasted from another tool may be NFC while macOS hands out NFD, and
    the two do not compare equal for accented filenames — which, in a
    Spanish-heavy archive, is most of them.
    """
    if source == "-":
        lines = sys.stdin.read().splitlines()
    else:
        lines = Path(source).expanduser().read_text(encoding="utf-8").splitlines()

    paths: list[Path] = []
    for line in lines:
        entry = line.strip()
        if not entry or entry.startswith("#"):
            continue
        paths.append(Path(unicodedata.normalize("NFC", entry)).expanduser())
    return paths


def output_path(pdf: Path, output_dir: Optional[Path]) -> Path:
    """Where the Markdown for `pdf` should be written."""
    if output_dir is None:
        return pdf.with_suffix(".md")
    # A flat output directory can collide when two queued PDFs share a basename
    # in different folders. The caller is warned about that during validation.
    return output_dir / (pdf.stem + ".md")


def validate(paths: Iterable[Path], output_dir: Optional[Path]) -> tuple[list[Path], list[str]]:
    """
    Check the queue before any models are loaded.

    Returns the usable paths and a list of human-readable problems. Problems do
    not stop the run — a queue of 40 good files and one typo should still
    convert the 40 — but they are all reported up front.
    """
    good: list[Path] = []
    problems: list[str] = []
    seen_outputs: dict[Path, Path] = {}

    for p in paths:
        if not p.exists():
            problems.append(f"missing: {p}")
            continue
        if not p.is_file():
            problems.append(f"not a file: {p}")
            continue
        if p.suffix.lower() != ".pdf":
            problems.append(f"not a PDF: {p}")
            continue

        out = output_path(p, output_dir)
        if out in seen_outputs:
            problems.append(f"output collision: {p} and {seen_outputs[out]} both -> {out}")
            continue
        seen_outputs[out] = p
        good.append(p)

    return good, problems


def needs_conversion(pdf: Path, out: Path, overwrite: bool) -> bool:
    """True unless an up-to-date Markdown file already exists."""
    if overwrite or not out.exists():
        return True
    return pdf.stat().st_mtime > out.stat().st_mtime


def convert_one(pdf: Path, out: Path) -> int:
    """
    Convert a single PDF and write the Markdown. Returns characters written.

    The file is written to a temporary name and renamed into place, so an
    interrupted run cannot leave a half-written .md that later looks complete
    and gets skipped.
    """
    rendered = get_converter()(str(pdf))
    text = rendered.markdown

    # Give the document an H1 if it has none, matching convert.py. Downstream
    # consumers use a leading heading as the document title, and a scanned PDF
    # frequently produces none.
    if not text.lstrip().startswith("# "):
        title = pdf.stem.replace("_", " ").replace("-", " ")
        text = f"# {title}\n\n{text}"

    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_suffix(".md.tmp")
    tmp.write_text(text, encoding="utf-8")
    tmp.replace(out)
    return len(text)


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Convert a queue of PDFs to Markdown with marker.",
        epilog="Deletes nothing and opens nothing. Safe to interrupt and re-run.",
    )
    parser.add_argument("queue", help="file with one PDF path per line, or '-' for stdin")
    parser.add_argument("-o", "--output-dir", type=Path, default=None,
                        help="write .md here instead of beside each source PDF")
    parser.add_argument("--overwrite", action="store_true",
                        help="reconvert even when an up-to-date .md exists")
    parser.add_argument("--dry-run", action="store_true",
                        help="validate the queue and report what would happen")
    parser.add_argument("--limit", type=int, default=None,
                        help="stop after this many conversions (for a trial run)")
    parser.add_argument("--log-file", type=Path, default=None,
                        help="append progress to this file as well as stderr")
    parser.add_argument("--use-llm", action="store_true",
                        help="add a local-LLM pass refining tables, forms and "
                             "inline maths (slower, needs a vision model)")
    parser.add_argument("--llm-model", default=DEFAULT_LLM_MODEL,
                        help=f"Ollama model for --use-llm (default: {DEFAULT_LLM_MODEL}). "
                             "Must be vision-capable.")
    parser.add_argument("--ollama-url", default=DEFAULT_OLLAMA_URL,
                        help=f"Ollama base URL (default: {DEFAULT_OLLAMA_URL})")
    args = parser.parse_args()

    handlers: list[logging.Handler] = [logging.StreamHandler(sys.stderr)]
    if args.log_file:
        handlers.append(logging.FileHandler(args.log_file))
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s",
                        handlers=handlers)

    try:
        queued = read_queue(args.queue)
    except OSError as exc:
        log.error("Could not read queue: %s", exc)
        return 2

    if not queued:
        log.error("Queue is empty — nothing to do")
        return 2

    paths, problems = validate(queued, args.output_dir)
    for problem in problems:
        log.warning("%s", problem)
    log.info("Queue: %d entries, %d usable, %d problem(s)",
             len(queued), len(paths), len(problems))

    # Split out what is already done, so the work total reported below is real.
    todo = [p for p in paths
            if needs_conversion(p, output_path(p, args.output_dir), args.overwrite)]
    already = len(paths) - len(todo)
    if already:
        log.info("%d already converted — skipping (use --overwrite to force)", already)

    if args.limit is not None:
        todo = todo[:args.limit]
        log.info("Limited to %d conversion(s) this run", len(todo))

    if args.dry_run:
        for p in todo:
            log.info("would convert: %s -> %s", p, output_path(p, args.output_dir))
        log.info("Dry run: %d would be converted, %d skipped, %d problem(s)",
                 len(todo), already, len(problems))
        # A dry run is a validation pass, so a bad queue must show up in the
        # exit code and not only in the log.
        return 1 if problems else 0

    if not todo:
        log.info("Nothing to convert")
        return 1 if problems else 0

    # Built before the loop so the LLM settings take effect, and so a bad model
    # name fails now rather than after the first document has been converted.
    get_converter(use_llm=args.use_llm, llm_model=args.llm_model,
                  ollama_url=args.ollama_url)

    converted = failed = 0
    started = time.monotonic()

    for i, pdf in enumerate(todo, 1):
        out = output_path(pdf, args.output_dir)
        file_started = time.monotonic()
        try:
            n_chars = convert_one(pdf, out)
        except KeyboardInterrupt:
            # Deliberately not swallowed: report progress and stop cleanly.
            log.warning("Interrupted after %d of %d — already-written files are "
                        "complete and will be skipped on the next run",
                        i - 1, len(todo))
            return 130
        except Exception as exc:
            # One unreadable PDF must never end a batch that may run for hours.
            failed += 1
            log.error("[%d/%d] FAILED %s: %s", i, len(todo), pdf.name, exc,
                      exc_info=True)
            continue

        converted += 1
        log.info("[%d/%d] %s -> %s (%s chars, %.1fs)",
                 i, len(todo), pdf.name, out.name, f"{n_chars:,}",
                 time.monotonic() - file_started)

    elapsed = time.monotonic() - started
    log.info("Done in %.0fs — %d converted, %d skipped, %d failed, %d problem(s)",
             elapsed, converted, already, failed, len(problems))
    return 1 if (failed or problems) else 0


if __name__ == "__main__":
    sys.exit(main())
