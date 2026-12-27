# BRONSTEIN

Local-first media indexing, candidate retrieval and non-destructive rough-cut processing. V1 is a command-line engine; it does not require a hosted AI service.

## Prerequisites

Python 3.10+ (3.11/3.12 preferred), FFmpeg and FFprobe with H.264 (libx264) and AAC encoding, and storage for local proxies, audio and indices. Local transcription is optional. No dependency or model installation occurs automatically.

## Install into an existing BRONSTEIN folder

This repository should be checked out at `BRONSTEIN/00_SYSTEM/Application`, with all original and generated project assets **outside** that Git checkout. The bootstrap helper can safely install a clone into an existing structure. From inside the existing BRONSTEIN root:

```bash
tmp="$(mktemp -d)"
git clone https://github.com/bubblegoreproductions/Bronstein.git "$tmp/Bronstein"
python3 "$tmp/Bronstein/install_local.py" "$PWD"
```

The helper refuses unrelated/conflicting files and nesting inside an existing Git worktree. If it detects an unmodified earlier V1 application file that has changed in the repository, the first version is preserved in a local backup outside the checkout before upgrade. It does not install dependencies, delete source media or connect any external service other than the Git clone you initiate. If an existing Application checkout already points to the same repository, the helper reports the state; it does not pull over local changes.

## Quick start

From the existing BRONSTEIN root:
```bash
APP="./00_SYSTEM/Application/bronstein.sh"
"$APP" doctor
"$APP" init "TEST PROJECT"
"$APP" ingest "TEST PROJECT" "/path/to/footage"
"$APP" process "TEST PROJECT"
"$APP" status "TEST PROJECT" --verbose
"$APP" rank "TEST PROJECT" --profile balanced --count 20 --window 30
```

Open the printed local review HTML, approve candidates and download the selection JSON. Then run:
```bash
"$APP" roughcut "TEST PROJECT" "/path/to/selection.json"
```

Originals can remain on external drives. Ingest indexes paths and hashes without copying. Duplicate content shares analysis; re-ingest a moved source to relink. Processing is resumable. Rough-cut rendering reads source media, not proxies. Candidate ranking uses measurable scene/audio/transcript signals; the free-text brief is recorded rather than interpreted as a semantic prompt. Use explicit `--keyword` terms for transcript matching. The engine cannot yet identify humor, narrative coherence, visual meaning or aesthetic quality reliably.

## Optional local transcription

With user approval, install the stated faster-whisper dependency in an isolated environment and acquire a compatible local CTranslate2 model separately. No footage is sent to an external service by the engine. The local model must include model.bin, tokenizer.json and config.json. Example:

```bash
python3 -m venv 00_SYSTEM/Application/.venv
00_SYSTEM/Application/.venv/bin/python -m pip install -r 00_SYSTEM/Application/requirements-transcription.txt
"$APP" process "TEST PROJECT" --model-dir "00_SYSTEM/Models/whisper-local"
"$APP" search "TEST PROJECT" "search phrase"
```

The sample configuration and editorial profile reference are under `docs/`. A config file belongs in `00_SYSTEM/Configuration/bronstein.local.json`, not in Git. Without a valid model, transcription is skipped or its stage reports an error; other completed processing remains cached. Actual speech-model performance must be verified on the target hardware.

## Tests

```bash
cd 00_SYSTEM/Application
python3 -m unittest discover -s tests -v
```

The synthetic integration test exercises source deduplication, proxying, audio-only and silent-video inputs, known cuts, cache reuse, missing-proxy regeneration, candidate ranking, review generation, approval, rough-cut duration, original hash preservation and offline source failure. Initial tests ran using Linux and FFmpeg. Target Mac validation and real-model testing are pending.

Timeline JSON and CSV contain source-relative seconds; native NLE export and frame-accurate VFR/timecode conform are future work. No automatic music or third-party services are added.
