---
name: bronstein-dev
description: Change, extend, debug or test the Bronstein code. Use for any edit under bronstein/ or tests/, for new editor seats or models, and before proposing a merge.
---

# Changing Bronstein

`AGENTS.md` is the rulebook. This adds the map and the routine.

| File | Owns |
|---|---|
| `engine.py` | Indexing, proxies, audio, scenes, transcription, `rank`, `roughcut`. Stable. Change only for a proven defect. |
| `chat.py` | Conversation and the guarded loopback client that the local editor reuses |
| `desk.py` | Per-department settings, house rules, rulings, post ledger |
| `editor.py` | Evidence pool, the three seats, answer checks, review page, blind compare |
| `deliver.py` | Vertical renders, captions, covers, draft posting plan |
| `prompts/editor.md` | The one rubric both the local model and Claude use |

Rules that are easy to break:

- A model's answer is a claim. Check times, ids, scores and quotes in code before anything uses them.
- The engine never calls a hosted service. The Claude seat works through files, behind `--share-with-claude`.
- Raise `PROMPT_VERSION` when you change how moments are presented or scored. Editing the rubric already refreshes cached opinions.
- Names, clients, paths and real footage stay out of code, tests, docs and commits.
- Every new step must survive a second run, a missing input and a failure halfway.

Routine: work on a branch, write the failing test first, then run

```bash
python3 -m unittest discover -s tests -v
```

Tests use a stand-in for the model. Before claiming an editorial improvement, run the change on real footage and have the owner judge it blind with `compare`. Report what ran on the target Mac separately from what ran elsewhere.

Adding an editor seat: produce opinions in the `SCHEMA` shape, pass each through `check_opinion`, choose with `choose`, save with `save_manifest`. The review page, delivery and scoreboard then work unchanged.
