"""Finish a reviewed run: vertical clips, captions, covers and a draft posting plan. Nothing is published."""
from __future__ import annotations

import csv
from datetime import date, datetime, timedelta
from functools import lru_cache
import math
from pathlib import Path
import re
import shutil
import tempfile

from . import engine as e
from .desk import DAYS, Desk
from .editor import load_asset, overlap, read_review

W, H, FPS = 1080, 1920, 30
FONTS = ["/System/Library/Fonts/Supplemental/Arial Black.ttf", "/System/Library/Fonts/Supplemental/Impact.ttf",
         "/System/Library/Fonts/Supplemental/Arial Bold.ttf", "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"]


@lru_cache(maxsize=1)
def filters():
    return {line.split()[1] for line in e.command(["ffmpeg", "-hide_banner", "-filters"]).splitlines() if len(line.split()) > 2}


def caption_chunks(segments, start, end, size=26):
    """Split transcript lines into short captions. Times inside a line are estimated from text length."""
    for s in segments:
        if s["end"] <= start or s["start"] >= end:
            continue
        lines, line = [], ""
        for word in s["text"].split():
            if line and len(line) + 1 + len(word) > size:
                lines.append(line)
                line = word
            else:
                line = f"{line} {word}".strip()
        lines += [line] if line else []
        total, at = sum(map(len, lines)) or 1, s["start"]
        for text in lines:
            stop = at + (s["end"] - s["start"]) * len(text) / total
            if start <= (at + stop) / 2 <= end:
                yield max(0.0, at - start), min(end, stop) - start, text
            at = stop


def ass_time(s):
    cs = round(max(0, s) * 100)
    return f"{cs // 360000}:{cs // 6000 % 60:02}:{cs // 100 % 60:02}.{cs % 100:02}"


def ass_file(chunks, font, color):
    bgr = color[4:6] + color[2:4] + color[0:2]
    head = f"""[Script Info]
ScriptType: v4.00+
PlayResX: {W}
PlayResY: {H}
WrapStyle: 0

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, OutlineColour, BackColour, Bold, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Main,{font},68,&H00{bgr},&H00000000,&H80000000,-1,1,6,2,2,90,90,440,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    clean = [(a, b, re.sub(r"[{}\\]", "", t)) for a, b, t in chunks]
    return head + "".join(f"Dialogue: 0,{ass_time(a)},{ass_time(b)},Main,,0,0,0,,{t}\n" for a, b, t in clean)


def frame_filter(framing, width, height):
    if framing == "fit":
        return (f"split[a][b];[a]scale={width}:{height}:force_original_aspect_ratio=increase,crop={width}:{height},boxblur=30:2[bg];"
                f"[b]scale={width}:{height}:force_original_aspect_ratio=decrease:force_divisible_by=2[fg];[bg][fg]overlay=(W-w)/2:(H-h)/2,setsar=1")
    x = {"left": "0", "center": "(iw-ow)/2", "right": "iw-ow"}[framing]
    return f"scale={width}:{height}:force_original_aspect_ratio=increase,crop={width}:{height}:{x}:(ih-oh)/2,setsar=1"


def render_clip(src, meta, clip, dest, captions, desk, log):
    length = clip["end"] - clip["start"]
    args = ["-ss", f"{clip['start']:.3f}", *e.ffmpeg_input(src)]
    if meta["video"] is None:
        args += ["-f", "lavfi", "-i", f"color=c=black:s={W}x{H}:r={FPS}"]
    if meta["audio"] is None:
        args += ["-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo"]
    vf = f"{frame_filter(clip['framing'], W, H)},fps={FPS},format=yuv420p"
    af = "aresample=async=1:first_pts=0,apad"
    if meta["audio"] is not None:
        af = "aresample=async=1:first_pts=0,loudnorm=I=-14:TP=-1.5:LRA=11,apad"
    with tempfile.TemporaryDirectory(prefix="bronstein-") as temp:
        if captions:
            # A plain temporary path avoids FFmpeg filter-escaping problems in project names.
            path = Path(temp) / "captions.ass"
            path.write_text(ass_file(captions, desk.settings["caption_font"], desk.settings["caption_color"]), encoding="utf-8")
            vf += f",ass={path}"
        args += ["-map", "1:v:0" if meta["video"] is None else f"0:{meta['video']}",
                 "-map", "1:a:0" if meta["audio"] is None else f"0:{meta['audio']}", "-t", f"{length:.3f}",
                 "-vf", vf, "-af", af, "-c:v", "libx264", "-preset", "medium", "-crf", "19", "-c:a", "aac", "-b:a", "192k",
                 "-ar", "48000", "-ac", "2", "-movflags", "+faststart"]
        e.ffmpeg_atomic(args, dest, log)


def best_frame(src, meta, start, end):
    """Sharpest well-exposed frame of a dozen samples. A measurement, not taste."""
    span = end - start
    report = e.command(["ffmpeg", "-nostdin", "-v", "error", "-ss", f"{start:.3f}", *e.ffmpeg_input(src), "-map", f"0:{meta['video']}",
                        "-t", f"{span:.3f}", "-vf", f"fps={12 / span:.5f},scale=480:-2,signalstats,blurdetect,metadata=print:file=-",
                        "-f", "null", "-"])
    best, at, seen = None, start + span / 2, {}
    for line in report.splitlines() + ["frame:end"]:
        if line.startswith("frame:"):
            blur, light = seen.get("blur", math.nan), seen.get("YAVG", 0)
            if "t" in seen and math.isfinite(blur):
                score = (seen.get("YHIGH", 0) - seen.get("YLOW", 0)) / 255 - blur / 10 - (1 if not 35 < light < 220 else 0)
                if best is None or score > best:
                    best, at = score, start + min(seen["t"], span - .05)
            seen = {}
            if m := re.search(r"pts_time:([\d.]+)", line):
                seen["t"] = float(m[1])
        elif m := re.match(r"lavfi\.(?:signalstats\.)?(blur|YAVG|YHIGH|YLOW)=(\S+)", line):
            seen[m[1]] = float(m[2])
    return at


def title_lines(title, width):
    lines, line = [], ""
    for word in title.upper().split():
        if line and len(line) + 1 + len(word) > width:
            lines.append(line)
            line = word
        else:
            line = f"{line} {word}".strip()
    return [*lines, line]


def render_cover(src, meta, at, title, framing, size, dest, font, log):
    width, height = size
    vf = frame_filter(framing, width, height)
    with tempfile.TemporaryDirectory(prefix="bronstein-") as temp:
        if font:
            link = Path(temp) / ("font" + Path(font).suffix)
            link.symlink_to(font)
            lines = title_lines(title, 11 if height > width else 16)
            px = min(height // 7, int(width * .88 / (max(map(len, lines)) * .74)))
            top = height * (.60 if height > width else .92) - (0 if height > width else len(lines) * px * 1.12)
            for n, line in enumerate(lines):
                text = Path(temp) / f"line{n}.txt"
                text.write_text(line, encoding="utf-8")
                vf += (f",drawtext=fontfile={link}:textfile={text}:expansion=none:fontsize={px}:fontcolor=white:borderw={max(4, px // 14)}"
                       f":bordercolor=black:x=(w-text_w)/2:y={top + n * px * 1.12:.0f}")
        e.ffmpeg_atomic(["-ss", f"{at:.3f}", *e.ffmpeg_input(src), "-map", f"0:{meta['video']}", "-frames:v", "1",
                         "-vf", vf, "-q:v", "2"], dest, log)


def slots(settings, first, taken):
    day = first
    while True:
        if DAYS[day.weekday()] in settings["post_days"]:
            for clock in sorted(settings["post_times"]):
                if (day.isoformat(), clock) not in taken:
                    yield day.isoformat(), clock
        day += timedelta(days=1)


def plan_posts(desk, clips, delivery, first):
    """Draft slots only. A moment already planned for a platform is not planned twice."""
    ledger = [p for p in desk.posts() if p["delivery"] != delivery]
    free = slots(desk.settings, first, {(p["date"], p["time"]) for p in ledger})
    rows, skipped = [], []
    for c in clips:
        slot = None
        for platform in desk.settings["platforms"]:
            earlier = next((p for p in ledger if p["platform"] == platform and overlap(p, c) > .5), None)
            if earlier:
                skipped.append(f"{c['title']}: already planned for {platform} on {earlier['date']}")
                continue
            slot = slot or next(free)
            rows.append({"status": "DRAFT", "date": slot[0], "time": slot[1], "platform": platform, "file": c["file"],
                         "cover": c["cover"], "title": c["title"], "caption": c["caption"], "delivery": delivery,
                         "moment_id": c["id"], "asset_id": c["asset_id"], "start": c["start"], "end": c["end"]})
    return rows, skipped


def finish(project, root, review_path, *, start_date=None):
    e.check_tools("ffmpeg", "ffprobe")
    manifest, rows = read_review(project, review_path)
    desk = Desk(root, manifest["desk"])
    s = desk.settings
    today = datetime.now(desk.zone()).date()
    first = start_date or today + timedelta(days=1)
    if first < today:
        raise e.EngineError("The start date is in the past.")
    rulings = [{"run_id": manifest["run_id"], "moment_id": c["id"], "verdict": c["verdict"], "note": c["note"],
                "editors": c["editors"], "title": c["title"], "excerpt": c["excerpt"][:300], "brief": manifest["brief"],
                "start": c["start"], "end": c["end"], "suggested_start": original["start"], "suggested_end": original["end"]}
               for c in rows for original in [next(o for o in manifest["candidates"] if o["id"] == c["id"])]]
    approved = [c for c in rows if c["verdict"] != "reject"]
    result = {"rulings_saved": desk.add_rulings(rulings), "clips": len(approved)}
    if not approved:
        return {**result, "message": "No approved clips, so nothing was rendered. Your rulings are saved for the next run."}
    look = {k: s[k] for k in ("captions", "caption_color", "caption_font", "title_font_file")}
    key = e.signature([manifest["run_id"], look, [[c[k] for k in ("id", "start", "end", "framing", "title", "caption")] for c in approved]])
    name = f"{manifest['run_id']}-{key[:8]}"
    dest = project / "09_FINAL_EXPORTS" / name
    if (dest / "delivery.json").is_file():
        desk.add_posts(e.read_json(dest / "delivery.json")["posts"])
        return {**result, "folder": str(dest), "message": "This exact review was already delivered. Nothing was rendered again."}

    work = dest.with_name("." + name + ".partial")
    work.mkdir(parents=True, exist_ok=True)
    logs = root / "07_LOGS" / project.name / "deliveries" / name
    warnings = []
    burn = s["captions"] and "ass" in filters()
    font = next((f for f in [s["title_font_file"], *FONTS] if f and Path(f).is_file()), None) if "drawtext" in filters() else None
    if s["captions"] and not burn:
        warnings.append("This FFmpeg has no 'ass' filter, so captions are in the .srt files and not on the picture.")
    if not font:
        warnings.append("This FFmpeg has no 'drawtext' filter, or no title font was found, so covers have no title on them.")
    with e.connect(project) as con:
        ready = []
        for c in approved:  # every source must be online before the first render
            asset = con.execute("SELECT * FROM assets WHERE id=?", (c["asset_id"],)).fetchone()
            ready.append((c, e.source_for(con, project, c["asset_id"]), e.read_json(e.asset_outputs(project, c["asset_id"])["probe"]),
                          load_asset(con, project, asset)["segments"]))
    done = []
    for n, (c, src, meta, segments) in enumerate(ready, 1):
        slug = re.sub(r"[^a-z0-9]+", "-", c["title"].casefold()).strip("-")[:40] or "clip"
        stem = f"{n:02}-{slug}"
        for stream in meta["raw_ffprobe"]["streams"]:
            if stream.get("index") == meta["video"] and stream.get("color_transfer") in ("arib-std-b67", "smpte2084"):
                warnings.append(f"{stem}: the source is HDR. Check its color; this version does not tone-map.")
        chunks = list(caption_chunks(segments, c["start"], c["end"])) if s["captions"] else []
        video = work / f"{stem}.mp4"
        if not video.is_file():
            e.log(f"RENDER {n}/{len(ready)} {c['title']}")
            render_clip(src, meta, c, video, chunks if burn else [], desk, logs / f"{stem}.log")
        if chunks:
            (work / f"{stem}.srt").write_text("".join(f"{i}\n{e.srt_time(a)} --> {e.srt_time(b)}\n{t}\n\n"
                                                      for i, (a, b, t) in enumerate(chunks, 1)), encoding="utf-8")
        cover = ""
        if meta["video"] is not None:
            cover = f"{stem}-cover.jpg"
            wide = work / f"{stem}-thumbnail.jpg"
            if not wide.is_file() or not (work / cover).is_file():
                at = best_frame(src, meta, c["start"], c["end"])
                render_cover(src, meta, at, c["title"], c["framing"], (W, H), work / cover, font, logs / f"{stem}-cover.log")
                render_cover(src, meta, at, c["title"], c["framing"], (1280, 720), wide, font, logs / f"{stem}-thumbnail.log")
        done.append({**{k: c[k] for k in ("id", "asset_id", "source_name", "start", "end", "title", "caption", "framing", "verdict", "editors")},
                     "file": video.name, "cover": cover, "captions_burned": bool(chunks and burn)})
    posts, skipped = plan_posts(desk, done, name, first)
    warnings += skipped
    with (work / "posts.csv").open("w", encoding="utf-8", newline="") as out:
        writer = csv.DictWriter(out, fieldnames=["status", "date", "time", "timezone", "platform", "file", "cover", "title", "caption"],
                                extrasaction="ignore")
        writer.writeheader()
        writer.writerows({**p, "timezone": s["timezone"] or "this computer's time"} for p in posts)
    e.write_json(work / "delivery.json", {"project": project.name, "run_id": manifest["run_id"], "desk": desk.name, "clips": done,
                                          "posts": posts, "warnings": warnings, "published": False})
    work.rename(dest)
    desk.add_posts(posts)
    return {**result, "folder": str(dest), "posts_drafted": len(posts), "warnings": warnings,
            "message": "Finished files are ready. Nothing has been posted."}


def parse_date(text):
    try:
        return date.fromisoformat(text)
    except ValueError as exc:
        raise e.EngineError("Use a date like 2027-01-15.") from exc
