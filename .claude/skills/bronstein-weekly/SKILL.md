---
name: bronstein-weekly
description: Turn one long video into 3 to 5 reviewed vertical clips with captions, covers and a draft posting plan, using the local Bronstein engine. Use when the owner says "youtube", "weekly", "clip this", or gives a long recording and wants shorts.
---

# Weekly clips

One long video in. Finished clips, covers and a draft posting plan out. The owner approves in the middle. Nothing is ever posted from here.

Run every command from the BRONSTEIN root, with `APP="./00_SYSTEM/Application/bronstein.sh"`.

## 1. Get four facts

Project, video path, desk and brief. `"$APP" projects` lists projects. Ask only for what is missing. The desk is the department or client this is for; never use one client's desk for another. A brief is one plain sentence about what to look for. If the owner gives none, use the desk's own.

## 2. Suggest clips

```bash
"$APP" weekly "PROJECT" "/path/to/video.mov" --desk DESK --brief "what to look for"
```

This indexes, transcribes, asks the local model to judge a varied pool of moments, and prints a review page path. Long files take a while and finished steps are kept, so after any failure run the same command again.

Options: `--clips 4` for a different number. `--editor claude --share-with-claude` for the Claude seat. That sends transcript excerpts and small stills to Anthropic, so use it only when the owner has approved it for this footage. Then follow `bronstein-editor`.

## 3. Hand over the review page

Give the owner the page path. They play each clip, adjust title, caption, in, out and framing, choose Approve, Exceptional or Reject, leave notes, and press Download review. Wait for that file. Do not write or edit verdicts yourself.

## 4. Finish

```bash
"$APP" finish "PROJECT" "/path/to/bronstein-review-RUN.json" --start-date YYYY-MM-DD
```

Read the printed `warnings` and report each one. Watch at least one finished clip's frames before saying it looks right. Tell the owner the folder, the number of clips and the drafted dates.

## When the owner says it missed

| They say | Do |
|---|---|
| "That didn't work" about a clip | It belongs in that clip's note on the review page. Notes shape the next run. |
| "I only want four" | `--clips 4`, or `clips` in `desk.json` if it is for good |
| "Change the time" | `post_times` and `post_days` in `desk.json` |
| "Always" or "never" do something | One short line in the desk's `house.md` |

## Posting

`posts.csv` is a draft. Uploading it or scheduling through any connected service is a separate step that needs the owner's explicit yes, each time, naming the accounts and dates.
