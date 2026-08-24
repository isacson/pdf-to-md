# pdf-to-md

Converts PDFs to Markdown using [marker-pdf](https://github.com/VikParuchuri/marker),
an ML-based converter that understands page layout, multi-column text, reading
order, tables and footnotes. It handles scanned documents as well as text-based
ones, so it is useful on PDFs that have no text layer at all.

Two entry points share one conversion engine:

| | `convert.py` | `convert_batch.py` |
|---|---|---|
| Input | PDFs dropped in this folder | an explicit list of paths, anywhere |
| Trigger | `launchd` `WatchPaths` | run by hand |
| After converting | opens in BBEdit | nothing |
| Deletes anything? | yes, after a week | never |

`convert.py` keeps only the watch-folder concerns. The conversion itself lives
in `convert_batch.convert_one`, so a future marker API change is one fix rather
than two.

## Setup

**Prerequisites:** macOS, [Homebrew](https://brew.sh), [uv](https://docs.astral.sh/uv/), BBEdit.

```bash
bash setup.sh
```

This will:

1. Install `tesseract` and `poppler` via Homebrew (fallback dependencies)
2. Create the venv at `~/.venvs/pdf-to-md` and install `marker-pdf`
3. Register and start the `launchd` agent (`com.adam.pdf-to-md`)

The venv lives outside the repository so the working directory stays free of
build artefacts — relevant here, because the watch folder is also where you
drop documents.

On the first conversion marker downloads its models (~1–2 GB) to
`~/.cache/huggingface/hub/`. OCR runs as a local `llama-server` process that
marker starts and stops itself.

## Usage

### Watch folder

Drop a PDF into this folder. Markdown appears alongside it and opens in BBEdit.

**Copy files in, never move the only copy.** `cleanup_old_files()` deletes
converted pairs after `MAX_AGE_HOURS` (one week) — and that removes the source
PDF as well as the Markdown.

### Batch

```bash
~/.venvs/pdf-to-md/bin/python3 convert_batch.py queue.txt
```

The queue holds one path per line; blank lines and `#` comments are ignored, so
entries can be annotated or disabled between runs. Pass `-` to read from stdin
when the list comes from a database query.

| Flag | Effect |
|---|---|
| `-o DIR` | write `.md` here instead of beside each source |
| `--overwrite` | reconvert even when an up-to-date `.md` exists |
| `--dry-run` | validate the queue and report what would happen |
| `--limit N` | stop after N conversions |
| `--log-file F` | append progress to a file as well as stderr |
| `--use-llm` | add the LLM refinement pass (see below) |

The whole queue is validated before models are loaded, so a bad path surfaces
in the first second rather than twenty minutes in. Writes are atomic and
already-converted files are skipped, so an interrupted run resumes cleanly.

### LLM refinement

`--use-llm` adds a second pass in which a local model refines tables, forms and
inline maths. It is routed through Ollama, so nothing leaves the machine.

```bash
~/.venvs/pdf-to-md/bin/python3 convert_batch.py queue.txt \
  --use-llm --llm-model gemma3:27b-it-qat
```

On scanned documents the visible gain is recovery of **signature blocks,
signatory titles and letterhead** that plain OCR emits as empty image
placeholders — often the very metadata that makes an official document worth
citing.

The model must be vision-capable *and* honour structured output, because marker
parses the reply as JSON. `gemma3:27b-it-qat` does both. `qwen3.8:27b-mlx` is
vision-capable but returns fenced JSON under the wrong key and invents content
for blank input; marker then silently drops the block, so the wrong model looks
like it is working while doing nothing.

## Cost

Typical scanned documents run ~55s each, or ~95s with `--use-llm`.

**Table count, not page count, predicts runtime.** The refinement pass handles
tables one at a time at roughly two minutes each, so a 321-page report with 321
tables needs about eleven hours while a 20-page letter needs two minutes. Marker
only reports the table count once it has already started work, so check large
documents before committing to a batch.

## Management

```bash
# View conversion log
tail -f convert.log

# Stop the watcher
launchctl unload ~/Library/LaunchAgents/com.adam.pdf-to-md.plist

# Restart the watcher
launchctl load ~/Library/LaunchAgents/com.adam.pdf-to-md.plist
```
