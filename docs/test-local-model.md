# Test the real local model on a Mac

The automated tests use a stand-in for the model. This checks the real one, with a made-up episode spoken by the macOS voice. Nothing is downloaded and nothing leaves the computer. Run everything from the BRONSTEIN root.

1. Check the tools. Look for `"core_ready": true` and `"local_model_present": true`. `can_burn_captions` and `can_draw_titles` may be false; the run still works, with plainer output.

```bash
./00_SYSTEM/Application/bronstein.sh doctor
```

2. Check that Ollama is running and already has the model. The list should include `qwen3-vl:4b-instruct`. To use another model you already have, put its exact name in `editor_model` in the desk's `desk.json`.

```bash
curl -s http://127.0.0.1:11434/api/tags
```

3. Make the sample.

```bash
./00_SYSTEM/Application/tools/make_sample.sh ~/Desktop/sample-episode.mp4
```

4. Create a test project and a test desk.

```bash
./00_SYSTEM/Application/bronstein.sh init "EDITOR TEST"
```

```bash
./00_SYSTEM/Application/bronstein.sh desk editor-test --create
```

5. Open the `desk.json` it names. Set `"clips": 3`, `"min_seconds": 6` and `"max_seconds": 24`, because the sample is only about a minute long. Save it.

6. Ask the local model for clips. The first answer is slow while the model loads.

```bash
./00_SYSTEM/Application/bronstein.sh weekly "EDITOR TEST" ~/Desktop/sample-episode.mp4 --desk editor-test --brief "deadpan absurdity"
```

7. Open the page printed after `Review:`. Play each clip, set a verdict, press Download review.

8. Finish it, using the real name of the downloaded file.

```bash
./00_SYSTEM/Application/bronstein.sh finish "EDITOR TEST" ~/Downloads/bronstein-review-RUN.json
```

## What a pass looks like

| Check | Pass | If not |
|---|---|---|
| Answers | Every line in step 6 ends in a score | `SKIPPED` shows the reason. Three in a row stops the job. |
| Taste | A goose moment ranks above the nailing advice | The model is too weak for this brief, or the rubric needs work |
| Range | Scores differ between moments | All scores alike means it is not really judging |
| Honesty | No "quote does not match" flags | One or two is normal for a small model. Most clips flagged is a fail. |
| Silence | The pause after the permit question survives | Note it on the clip and run again. See whether the note changes the result. |
| Repeat | Running step 6 again returns at once | Report it |

Note the time step 6 takes. That is the real speed on this computer.
