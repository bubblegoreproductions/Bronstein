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

## Clips from one long video

An editor can judge footage against a written brief: a local Ollama model, or Claude through an exported packet. You review, and Bronstein renders vertical clips, captions, covers and a draft posting plan. Nothing is posted.

```bash
"$APP" weekly "TEST PROJECT" "/path/to/long-video.mov" --brief "what to look for"
"$APP" finish "TEST PROJECT" "/path/to/bronstein-review-RUN.json"
```

See [docs/editor-seats.md](docs/editor-seats.md).

## Optional local transcription

With user approval, install the stated faster-whisper dependency in an isolated environment and acquire a compatible local CTranslate2 model separately. No footage is sent to an external service by the engine. The local model must include model.bin, tokenizer.json and config.json. Example:

```bash
python3 -m venv 00_SYSTEM/Application/.venv
00_SYSTEM/Application/.venv/bin/python -m pip install -r 00_SYSTEM/Application/requirements-transcription.txt
"$APP" process "TEST PROJECT" --model-dir "00_SYSTEM/Models/whisper-local"
"$APP" search "TEST PROJECT" "search phrase"
```

The sample configuration and editorial profile reference are under `docs/`. A config file belongs in `00_SYSTEM/Configuration/bronstein.local.json`, not in Git. Without a valid model, transcription is skipped or its stage reports an error; other completed processing remains cached. Actual speech-model performance must be verified on the target hardware.

## Local companion chat

With Ollama already running locally at `127.0.0.1:11434` and the
`qwen3-vl:4b-instruct` model already installed, run from the BRONSTEIN root:

```bash
./00_SYSTEM/Application/bronstein.sh chat
```

User input uses the terminal's normal color and model answers are light green.
No speaker names are printed. No additional Python dependencies are required.
The latest conversation resumes by default; use `chat --new` or `/new` to
start another one without removing old conversations. `/help` lists chat commands.

Chat requires `01_PROJECTS` to resolve to its existing mounted external media
volume below `/Volumes`. It creates `Chat/History/` and `Chat/settings.json`
beside the external `01_PROJECTS` folder, not in the Git checkout. Every sent
prompt and returned answer is logged in timestamped JSONL files, including
repeated answers and interrupted-request status. An unavailable external drive
stops chat rather than falling back to the internal disk. Prior conversations in
the separate Ollama CLI are not imported. Logs are local files, not encrypted
by this app; protect the drive and its backups appropriately.

Settings are persistent: Bronstein's artistic-collaborator system instruction,
temperature 0.5, repetition penalty 1.2, repeat lookback 256 tokens, 120 maximum
generated tokens and 4096 context tokens. `/temperature 0.6` saves a different
temperature; the identity can be adjusted in the external settings JSON.
Recent complete non-repeating exchanges are passed within a conservative context
budget; the full archive is kept but is not the model's unlimited active memory.
The model response is bounded to a single request (90-second client deadline,
no automatic retries), then checked for repeated text before color display.
The raw returned answer is preserved locally. Ctrl-C interrupts the client.

Commands include `/sessions`, `/resume FILENAME`, `/history`, `/new`,
`/temperature N`, `/load PATH` (explicit small UTF-8 text reference under
01_PROJECTS or 02_SHARED_ASSETS) and `/bye`. The chat has no tools or shell
execution, does not read project files unless explicitly selected, and
communicates only with Ollama on loopback, not a cloud endpoint. It does
not automatically start Ollama or download a model. This chat is independent
of the processing engine; it does not yet perform semantic footage analysis.

## Tests

```bash
cd 00_SYSTEM/Application
python3 -m unittest discover -s tests -v
```

The synthetic integration test exercises source deduplication, proxying, audio-only and silent-video inputs, known cuts, cache reuse, missing-proxy regeneration, candidate ranking, review generation, approval, rough-cut duration, original hash preservation and offline source failure. Initial tests ran using Linux and FFmpeg. Chat tests cover a simulated local Ollama API, response limits, external-storage enforcement, persistent settings, history and repetition handling. Real chat-model testing on the target Mac is still required.

Timeline JSON and CSV contain source-relative seconds; native NLE export and frame-accurate VFR/timecode conform are future work. No automatic music or third-party services are added.
