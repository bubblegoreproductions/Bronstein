# Editor seats

V1 measures footage. Editor seats judge it. They sit on top of the V1 index and change none of its files or commands.

```
long video -> ingest, process (V1) -> evidence pool -> an editor chooses -> owner reviews -> clips, covers, draft plan
                                                          local | claude | signals      \-> rulings teach the next run
```

## Seats

| Seat | Who chooses | What leaves the computer |
|---|---|---|
| `local` | An Ollama model on `127.0.0.1` | Nothing |
| `claude` | Claude Code, reading an exported packet | Transcript excerpts and small stills, only with `--share-with-claude` |
| `signals` | Measurements alone, no model | Nothing |

Every seat answers in the same format, and the engine checks it: scores in range, times inside the source, quotes that really occur in the transcript. An answer that fails is skipped and reported, or refused.

## The pool

The editor sees up to `pool` moments per run, 40 by default. They are drawn in turn from six kinds of strength: even spread through time, speech, energy, stillness, surprise and motion. Spoken moments open and close on sentences or pauses. Silences of four seconds or more are moments of their own.

## Desks

A desk is a private folder at `00_SYSTEM/Editorial_Rules/desks/NAME/`, one per department or client, outside Git.

| File | Holds |
|---|---|
| `desk.json` | Clip count and length, model, caption style, platforms, posting days and times |
| `house.md` | Standing rules in plain words, up to 1200 bytes |
| `rulings.jsonl` | Every verdict and note. Recent ones are shown to the next editor. Edit or delete lines freely. |
| `posts.jsonl` | What has been planned, so one moment is never planned twice for a platform |

## Commands

```bash
"$APP" desk night-show --create
"$APP" weekly "PROJECT" "/path/video.mov" --desk night-show --brief "deadpan absurdity"
"$APP" propose "PROJECT" --desk night-show --brief "industrial decay, no dialogue"
"$APP" decide "PROJECT" RUN_ID
"$APP" compare "PROJECT" RUN_A RUN_B
"$APP" finish "PROJECT" review.json --start-date 2027-01-15
```

`propose` works on footage that is already processed. Results from every seat also work with the V1 `approve` and `roughcut` commands.

## Limits

- Captions are timed from transcript lines, so words inside a line can drift slightly.
- Cropping to vertical is fixed per clip (left, center, right or whole frame). It does not follow a subject.
- Stills can miss what happens between them.
- HDR sources are flagged, not tone-mapped.
- Burned captions need FFmpeg's `ass` filter and cover titles need `drawtext`. `doctor` reports both. Without them you get `.srt` files and plain covers.

To check the real model on your own computer, follow [test-local-model.md](test-local-model.md).

## Undo

V1 project data keeps its format. Switch the Application checkout back to `main` and V1 runs as before. Desks, opinions, packets and deliveries stay on disk until you remove them.
