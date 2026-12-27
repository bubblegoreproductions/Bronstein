from __future__ import annotations
import csv
from bisect import bisect_left, bisect_right
from functools import lru_cache
import hashlib
import html
import json
import math
import os
import re
import shutil
import sqlite3
import subprocess
import time
import uuid
import wave
from array import array
from contextlib import contextmanager
from pathlib import Path
from statistics import mean

VERSION = "1.0.0"
PROJECT_DIRS = [
    "01_RAW_FOOTAGE", "02_PROXIES", "03_AUDIO", "04_TRANSCRIPTS",
    "05_FOOTAGE_INDEX", "06_SELECTED_MOMENTS", "07_ROUGH_CUTS",
    "08_EDITING_TIMELINES", "09_FINAL_EXPORTS", "10_EDITORIAL_INSTRUCTIONS",
    "11_PROJECT_ASSETS",
]
ROOT_DIRS = [
    "00_SYSTEM/Application", "00_SYSTEM/Configuration", "00_SYSTEM/Editorial_Rules",
    "00_SYSTEM/Models", "00_SYSTEM/Tests", "00_SYSTEM/Documentation",
    "02_SHARED_ASSETS/Music", "02_SHARED_ASSETS/Sound_Effects",
    "02_SHARED_ASSETS/Graphics", "02_SHARED_ASSETS/Fonts",
    "02_SHARED_ASSETS/Transitions", "02_SHARED_ASSETS/Visual_References",
    "03_MEDIA_INDEX", "04_EXPORTS", "05_ARCHIVE", "06_TEMP_CACHE", "07_LOGS",
]
EXTENSIONS = {".mov", ".mp4", ".m4v", ".mkv", ".avi", ".webm", ".mts", ".m2ts",
              ".mpg", ".mpeg", ".mxf", ".wav", ".mp3", ".m4a", ".aac", ".flac",
              ".aiff", ".aif", ".ogg", ".opus"}
SCHEMA = """
CREATE TABLE IF NOT EXISTS assets (
 id TEXT PRIMARY KEY, name TEXT NOT NULL, size INTEGER NOT NULL, created REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS sources (
 locator TEXT PRIMARY KEY, asset_id TEXT NOT NULL REFERENCES assets(id),
 size INTEGER NOT NULL, mtime_ns INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS stages (
 asset_id TEXT NOT NULL REFERENCES assets(id), name TEXT NOT NULL,
 signature TEXT NOT NULL, status TEXT NOT NULL, outputs TEXT NOT NULL DEFAULT '[]',
 error TEXT, updated REAL NOT NULL, PRIMARY KEY(asset_id,name)
);
CREATE INDEX IF NOT EXISTS sources_asset_idx ON sources(asset_id);
PRAGMA user_version=1;
"""


class EngineError(Exception):
    pass


def log(message):
    print(message, flush=True)


def run_id():
    return time.strftime("%Y%m%d-%H%M%S") + "-" + uuid.uuid4().hex[:8]


def sha(path):
    digest = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(4 * 1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def signature(obj):
    return hashlib.sha256(json.dumps(obj, sort_keys=True).encode()).hexdigest()


def read_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def write_json(path, obj):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name("." + path.name + "." + uuid.uuid4().hex + ".tmp")
    try:
        temp.write_text(json.dumps(obj, indent=2, ensure_ascii=False, allow_nan=False) + "\n", encoding="utf-8")
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)


def check_tools(*names):
    missing = [name for name in names if not shutil.which(name)]
    if missing:
        raise EngineError("Missing executable(s): " + ", ".join(missing) + ". See the installation guide.")


def command(args, log_path=None):
    # No shell; only local media protocols are allowed by the callers.
    args = list(map(str, args))
    if log_path:
        log_path.parent.mkdir(parents=True, exist_ok=True)
        with log_path.open("w", encoding="utf-8") as err:
            result = subprocess.run(args, stdout=subprocess.DEVNULL, stderr=err)
        if result.returncode:
            tail = log_path.read_bytes()[-4000:].decode("utf-8", "replace")
            raise EngineError(f"{args[0]} exited {result.returncode}. See {log_path}.\n{tail}")
        return ""
    result = subprocess.run(args, capture_output=True, text=True, errors="replace")
    if result.returncode:
        raise EngineError(f"{args[0]} exited {result.returncode}: {result.stderr[-4000:]}")
    return result.stdout


def ffmpeg_input(path):
    return ["-protocol_whitelist", "file,pipe", "-i", str(path)]


def ffmpeg_atomic(args, dest, joblog):
    dest.parent.mkdir(parents=True, exist_ok=True)
    part = dest.with_name("." + dest.stem + "." + uuid.uuid4().hex + ".partial" + dest.suffix)
    try:
        command(["ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error", "-y", *args, str(part)], joblog)
        if not part.is_file() or part.stat().st_size == 0:
            raise EngineError("FFmpeg produced no output")
        os.replace(part, dest)
    finally:
        part.unlink(missing_ok=True)


def project_path(root, project):
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9 _.-]{0,79}", project) or project in {".", "..", "PROJECT_TEMPLATE"}:
        raise EngineError("Project must be 1–80 letters/numbers/spaces/dots/dashes/underscores, not PROJECT_TEMPLATE.")
    return root / "01_PROJECTS" / project


def initialize(root, name):
    for directory in ROOT_DIRS:
        (root / directory).mkdir(parents=True, exist_ok=True)
    for directory in PROJECT_DIRS:
        (root / "01_PROJECTS" / "PROJECT_TEMPLATE" / directory).mkdir(parents=True, exist_ok=True)
    project = project_path(root, name)
    for directory in PROJECT_DIRS:
        (project / directory).mkdir(parents=True, exist_ok=True)
    # SQLite schema is initialized here even on an empty project.
    with connect(project):
        pass
    return project


@contextmanager
def connect(project):
    db = project / "05_FOOTAGE_INDEX" / "bronstein.sqlite3"
    db.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(db, timeout=30)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA foreign_keys=ON")
    con.execute("PRAGMA journal_mode=WAL")
    version = con.execute("PRAGMA user_version").fetchone()[0]
    if version not in (0, 1):
        con.close()
        raise EngineError(f"Unsupported database version {version}; do not downgrade.")
    con.executescript(SCHEMA)
    try:
        yield con
        con.commit()
    finally:
        con.close()


def locator(project, path):
    try:
        return "project:" + path.relative_to(project.resolve()).as_posix()
    except ValueError:
        return "absolute:" + str(path)


def resolve_source(project, value):
    if value.startswith("project:"):
        return project / value[8:]
    if value.startswith("absolute:"):
        return Path(value[9:])
    raise EngineError("Invalid media locator")


def media_files(paths, project):
    seen = set()
    excluded = [(project / name).resolve() for name in PROJECT_DIRS if name != "01_RAW_FOOTAGE"]
    for item in paths:
        item = Path(item).expanduser()
        if not item.exists():
            raise EngineError(f"Input not found: {item}")
        for path in ([item] if item.is_file() else item.rglob("*")):
            if not path.is_file() or path.suffix.lower() not in EXTENSIONS:
                continue
            path = path.resolve()
            if path in seen or any(path.is_relative_to(p) for p in excluded):
                continue
            seen.add(path)
            yield path


def ingest(project, paths):
    count = {"new": 0, "duplicate": 0, "unchanged": 0, "errors": 0}
    with connect(project) as con:
        for path in media_files(paths, project):
            try:
                st = path.stat()
                loc = locator(project, path)
                old = con.execute("SELECT * FROM sources WHERE locator=?", (loc,)).fetchone()
                if old and (st.st_size, st.st_mtime_ns) == (old["size"], old["mtime_ns"]):
                    count["unchanged"] += 1
                    continue
                log(f"Hashing {path.name} ({st.st_size / 1048576:.1f} MiB)")
                asset_id = sha(path)
                after = path.stat()
                if (st.st_size, st.st_mtime_ns) != (after.st_size, after.st_mtime_ns):
                    raise EngineError("File changed while hashing; retry after recording completes.")
                known = con.execute("SELECT 1 FROM assets WHERE id=?", (asset_id,)).fetchone()
                con.execute("INSERT OR IGNORE INTO assets VALUES(?,?,?,?)", (asset_id, path.name, st.st_size, time.time()))
                con.execute("INSERT OR REPLACE INTO sources VALUES(?,?,?,?)", (loc, asset_id, st.st_size, st.st_mtime_ns))
                con.commit()
                count["duplicate" if known else "new"] += 1
            except (OSError, EngineError) as exc:
                log(f"INGEST ERROR {path}: {exc}")
                count["errors"] += 1
    return count


def source_for(con, project, asset_id):
    for row in con.execute("SELECT * FROM sources WHERE asset_id=? ORDER BY locator", (asset_id,)):
        path = resolve_source(project, row["locator"])
        try:
            st = path.stat()
            if (st.st_size, st.st_mtime_ns) == (row["size"], row["mtime_ns"]):
                return path
        except OSError:
            pass
    raise EngineError("No matching source online; reconnect the drive or ingest the moved/changed file.")


def active_assets(con):
    return con.execute("SELECT a.* FROM assets a WHERE EXISTS "
                       "(SELECT 1 FROM sources s WHERE s.asset_id=a.id) ORDER BY a.name,a.id").fetchall()


def probe(path):
    data = json.loads(command(["ffprobe", "-v", "error", "-protocol_whitelist", "file,pipe", "-show_format", "-show_streams", "-of", "json", path]))
    streams = data.get("streams", [])
    videos = [s for s in streams if s.get("codec_type") == "video" and not s.get("disposition", {}).get("attached_pic")]
    audios = [s for s in streams if s.get("codec_type") == "audio"]
    if not videos and not audios:
        raise EngineError("No playable video/audio stream")
    durations = []
    for value in [data.get("format", {}).get("duration"), *[s.get("duration") for s in streams]]:
        try:
            duration = float(value)
            if duration > 0 and math.isfinite(duration):
                durations.append(duration)
        except (ValueError, TypeError):
            pass
    if not durations:
        raise EngineError("Could not determine media duration")
    return {"duration": max(durations), "video": videos[0]["index"] if videos else None,
            "audio": audios[0]["index"] if audios else None, "raw_ffprobe": data}


def wav_metrics(path):
    """One-second RMS and peak, streaming regardless of recording length."""
    import sys
    result = []
    with wave.open(str(path), "rb") as f:
        rate = f.getframerate()
        if f.getnchannels() != 1 or f.getsampwidth() != 2:
            raise EngineError("Expected mono PCM16 audio")
        index = 0
        while True:
            raw = f.readframes(rate)
            if not raw:
                break
            samples = array("h")
            samples.frombytes(raw)
            if sys.byteorder != "little":
                samples.byteswap()
            rms = math.sqrt(sum(x * x for x in samples) / len(samples)) / 32768
            peak = max(abs(x) for x in samples) / 32768
            result.append({"t": index, "rms_db": round(20 * math.log10(max(rms, 1e-6)), 2),
                           "peak_db": round(20 * math.log10(max(peak, 1e-6)), 2)})
            index += 1
    return result


def scene_times(proxy, threshold, joblog):
    # FFmpeg's scene-change heuristic; does not identify emotion or meaning.
    joblog.parent.mkdir(parents=True, exist_ok=True)
    with joblog.open("w", encoding="utf-8") as err:
        args = ["ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "info",
                *ffmpeg_input(proxy), "-an", "-vf", f"select='gt(scene,{threshold})',showinfo",
                "-f", "null", "-"]
        result = subprocess.run(args, stdout=subprocess.DEVNULL, stderr=err)
    if result.returncode:
        raise EngineError(f"Scene detection failed; see {joblog}")
    with joblog.open(encoding="utf-8", errors="replace") as f:
        return [float(m.group(1)) for line in f if "showinfo" in line
                and (m := re.search(r"pts_time:([\d.eE+-]+)", line))]


def srt_time(s):
    ms = round(max(0, s) * 1000)
    return f"{ms//3600000:02}:{ms//60000%60:02}:{ms//1000%60:02},{ms%1000:03}"


@lru_cache(maxsize=1)
def load_whisper_model(model_dir, device, compute_type):
    os.environ["HF_HUB_OFFLINE"] = "1"
    os.environ["TRANSFORMERS_OFFLINE"] = "1"
    try:
        from faster_whisper import WhisperModel
    except ImportError as exc:
        raise EngineError("faster-whisper is not installed in this Python environment; see handoff.") from exc
    return WhisperModel(str(model_dir), device=device, compute_type=compute_type, local_files_only=True)


def transcribe(wav_path, model_dir, device="cpu", compute_type="int8"):
    # Explicit filesystem model directory only. Never auto-download a model.
    if not model_dir:
        raise EngineError("No local transcription model configured")
    model_dir = Path(model_dir).expanduser().resolve()
    if not model_dir.is_dir() or not all((model_dir / f).is_file() for f in ("model.bin", "tokenizer.json", "config.json")):
        raise EngineError("Expected a complete local faster-whisper/CTranslate2 model directory with model.bin, tokenizer.json and config.json")
    model = load_whisper_model(model_dir, device, compute_type)
    segments, info = model.transcribe(str(wav_path), vad_filter=True, beam_size=5)
    rows = [{"start": float(s.start), "end": float(s.end), "text": s.text.strip()} for s in segments]
    return {"language": getattr(info, "language", None), "segments": rows, "engine": "faster-whisper"}


def asset_outputs(project, asset_id):
    stem = asset_id
    return {
        "probe": project / "05_FOOTAGE_INDEX" / "assets" / stem / "probe.json",
        "proxy": project / "02_PROXIES" / (stem + ".mp4"),
        "audio_proxy": project / "02_PROXIES" / (stem + ".m4a"),
        "audio": project / "03_AUDIO" / (stem + ".wav"),
        "metrics": project / "05_FOOTAGE_INDEX" / "assets" / stem / "audio_metrics.json",
        "scenes": project / "05_FOOTAGE_INDEX" / "assets" / stem / "scenes.json",
        "transcript": project / "04_TRANSCRIPTS" / (stem + ".json"),
        "srt": project / "04_TRANSCRIPTS" / (stem + ".srt"),
        "txt": project / "04_TRANSCRIPTS" / (stem + ".txt"),
    }


def stage(con, project, aid, name, config, outputs, fn, *, skip=None):
    sig = signature([VERSION, config])
    row = con.execute("SELECT * FROM stages WHERE asset_id=? AND name=?", (aid, name)).fetchone()
    if row and row["signature"] == sig:
        if row["status"] == "done" and all(p.is_file() and p.stat().st_size > 0 for p in outputs):
            return "cached"
        if row["status"] == "skipped" and skip:
            return "skipped"

    rel = json.dumps([str(p.relative_to(project)) for p in outputs])
    con.execute("INSERT OR REPLACE INTO stages VALUES(?,?,?,?,?,?,?)",
                (aid, name, sig, "running", rel, None, time.time()))
    con.commit()
    if skip:
        status, error = "skipped", skip
    else:
        try:
            fn()
            status, error = "done", None
        except KeyboardInterrupt:
            con.execute("UPDATE stages SET status='interrupted',error=?,updated=? WHERE asset_id=? AND name=?",
                        ("Interrupted; rerun process", time.time(), aid, name))
            con.commit()
            raise
        except Exception as exc:
            status, error = "error", str(exc)
    con.execute("UPDATE stages SET status=?,error=?,updated=? WHERE asset_id=? AND name=?",
                (status, error, time.time(), aid, name))
    con.commit()
    if status == "error":
        raise EngineError(f"{name}: {error}")
    return status


def stage_done(con, aid, name):
    row = con.execute("SELECT status FROM stages WHERE asset_id=? AND name=?", (aid,name)).fetchone()
    return bool(row and row["status"] == "done")


def process(project, root, *, threshold, model_dir=None, device="cpu", compute_type="int8", only=None):
    check_tools("ffmpeg", "ffprobe")
    results = {"processed": 0, "failed": 0, "transcription_skipped": 0}
    with connect(project) as con:
        for asset in active_assets(con):
            aid = asset["id"]
            if only and not aid.startswith(only):
                continue
            outputs = asset_outputs(project, aid)
            jobdir = root / "07_LOGS" / project.name / aid[:16]
            log(f"PROCESS {asset['name']} [{aid[:12]}]")
            try:
                src = source_for(con, project, aid)
                stage(con, project, aid, "probe", {}, [outputs["probe"]],
                      lambda: write_json(outputs["probe"], probe(src)))
                meta = read_json(outputs["probe"])
                v, a = meta["video"], meta["audio"]
                proxy = outputs["proxy"] if v is not None else outputs["audio_proxy"]
                def proxy_fn():
                    args = ffmpeg_input(src)
                    if v is not None:
                        args += ["-map", f"0:{v}", "-vf",
                                 "scale=960:540:force_original_aspect_ratio=decrease:force_divisible_by=2,setsar=1",
                                 "-c:v", "libx264", "-preset", "veryfast", "-crf", "26", "-pix_fmt", "yuv420p"]
                    else:
                        args += ["-vn"]
                    if a is not None:
                        args += ["-map", f"0:{a}", "-c:a", "aac", "-b:a", "96k"]
                    else:
                        args += ["-an"]
                    args += ["-movflags", "+faststart"]
                    ffmpeg_atomic(args, proxy, jobdir / "proxy.log")
                log("  proxy: " + stage(con, project, aid, "proxy", {"size": [960, 540], "crf": 26}, [proxy], proxy_fn))
                log("  audio: " + stage(con, project, aid, "audio", {"rate": 16000}, [outputs["audio"]],
                    lambda: ffmpeg_atomic([*ffmpeg_input(src), "-map", f"0:{a}", "-vn", "-ac", "1", "-ar", "16000",
                                           "-af", "aresample=async=1:first_pts=0", "-c:a", "pcm_s16le"], outputs["audio"], jobdir / "audio.log"),
                    skip="No audio stream" if a is None else None))
                log("  audio metrics: " + stage(con, project, aid, "metrics", {"rate": 16000}, [outputs["metrics"]],
                    lambda: write_json(outputs["metrics"], wav_metrics(outputs["audio"])),
                    skip="No audio stream" if a is None else None))
                log("  scenes: " + stage(con, project, aid, "scenes", {"threshold": threshold, "proxy": 1}, [outputs["scenes"]],
                    lambda: write_json(outputs["scenes"], scene_times(proxy, threshold, jobdir / "scenes.log")),
                    skip="No video stream" if v is None else None))
                def transcribe_fn():
                    result = transcribe(outputs["audio"], model_dir, device, compute_type)
                    write_json(outputs["transcript"], result)
                    rows = result["segments"]
                    outputs["srt"].write_text("".join(f"{i}\n{srt_time(s['start'])} --> {srt_time(s['end'])}\n{s['text']}\n\n"
                                                    for i, s in enumerate(rows, 1)) or "\n", encoding="utf-8")
                    outputs["txt"].write_text("\n".join(s["text"] for s in rows) + "\n", encoding="utf-8")
                skip = "No audio stream" if a is None else ("No local model configured" if not model_dir else None)
                model_stamp = None
                if model_dir:
                    model_file = Path(model_dir).expanduser() / "model.bin"
                    if model_file.is_file():
                        st = model_file.stat()
                        model_stamp = [st.st_size, st.st_mtime_ns]
                result = stage(con, project, aid, "transcription",
                               {"model": str(model_dir), "model_stamp": model_stamp, "device": device, "compute_type": compute_type},
                               [outputs["transcript"], outputs["srt"], outputs["txt"]], transcribe_fn, skip=skip)
                log("  transcription: " + result + (f" ({skip})" if skip else ""))
                results["transcription_skipped"] += result == "skipped"
                results["processed"] += 1
            except (EngineError, OSError, ValueError) as exc:
                log(f"  ERROR: {exc}")
                results["failed"] += 1
    return results


def status(project):
    with connect(project) as con:
        states = [dict(r) for r in con.execute("SELECT a.name AS asset, s.name AS stage, s.status, s.error "
                   "FROM stages s JOIN assets a ON s.asset_id=a.id ORDER BY a.name,s.name")]
        return {"assets": len(active_assets(con)), "sources": con.execute("SELECT COUNT(*) FROM sources").fetchone()[0],
                "stage_counts": [dict(r) for r in con.execute("SELECT name,status,COUNT(*) AS count FROM stages GROUP BY name,status")],
                "stages": states}


def percentile(values, fraction):
    if not values:
        return -120.0
    sorted_values = sorted(values)
    return sorted_values[round((len(sorted_values) - 1) * fraction)]


PROFILES = {
    "balanced": {"audio": .45, "scene": .30, "speech": .25, "keyword": 1.0},
    "dialogue": {"audio": .20, "scene": .05, "speech": .75, "keyword": 1.5},
    "energy": {"audio": .75, "scene": .20, "speech": .05, "keyword": .5},
    "visual": {"audio": .15, "scene": .80, "speech": .05, "keyword": .5},
}


def candidates(asset, meta, metrics, scenes, transcript, duration, stride, keywords, profile="balanced"):
    length = meta["duration"]
    win = min(length, duration)
    if win <= 0:
        return
    starts = [float(t) for t in range(0, max(1, math.ceil(length-win)), stride)]
    starts.append(max(0.0, length-win))
    starts = sorted(set(round(t, 3) for t in starts))
    low = percentile([m["rms_db"] for m in metrics], .20)
    high = percentile([m["rms_db"] for m in metrics], .90)
    # Bisect time-sorted arrays instead of rescanning a long recording for every window.
    metrics = sorted(metrics, key=lambda m: m["t"])
    metric_times = [m["t"] for m in metrics]
    scenes = sorted(scenes)
    transcript = sorted(transcript, key=lambda s: s["start"])
    transcript_starts = [s["start"] for s in transcript]
    # Prefix maximum end lets us include overlapping segments efficiently.
    transcript_end_max = []
    for segment in transcript:
        transcript_end_max.append(max(segment["end"], transcript_end_max[-1] if transcript_end_max else 0))
    weights = PROFILES[profile]
    for start in starts:
        end = min(length, start + win)
        rows = metrics[bisect_left(metric_times, start):bisect_left(metric_times, end)]
        audio_score = 0.0
        if rows and high-low > 3:
            audio_score = max(0.0, min(1.0, (mean(m["rms_db"] for m in rows)-low)/(high-low)))
        cuts = bisect_left(scenes, end) - bisect_right(scenes, start)
        scene_score = min(1.0, cuts / max(1.0, (end-start)/8))
        overlapping = [s for s in transcript[bisect_right(transcript_end_max,start):bisect_left(transcript_starts,end)] if s["end"] > start]
        excerpt = " ".join(s["text"] for s in overlapping)
        speech = min(1.0, sum(max(0, min(end,s["end"])-max(start,s["start"])) for s in overlapping)/(end-start))
        hits = [k for k in keywords if k.casefold() in excerpt.casefold()]
        keyword_score = len(hits)/len(keywords) if keywords else 0.0
        components = []
        if metrics:
            components.append((audio_score, weights["audio"]))
        if meta["video"] is not None:
            components.append((scene_score, weights["scene"]))
        if transcript:
            components.append((speech, weights["speech"]))
        if keywords and transcript:
            components.append((keyword_score, weights["keyword"]))
        score = sum(s*w for s,w in components) / sum(w for _,w in components) if components else 0
        yield {"id": f"{asset['id'][:16]}-{round(start*1000)}-{round(end*1000)}",
               "asset_id": asset["id"], "source_name": asset["name"],
               "start": round(start, 6), "end": round(end, 6), "score": round(score, 4),
               "evidence": {"rms_activity": round(audio_score, 3) if metrics else None,
                            "scene_changes": cuts if meta["video"] is not None else None,
                            "speech_coverage": round(speech, 3) if transcript else None,
                            "keyword_hits": hits}, "excerpt": excerpt[:1200],
               "media_type": "video" if meta["video"] is not None else "audio"}


def make_review(project, manifest, dest):
    payload = json.dumps({"run_id": manifest["run_id"], "project": manifest["project"],
                          "candidate_ids": [c["id"] for c in manifest["candidates"]]}, ensure_ascii=False).replace("<", "\\u003c")
    cards = []
    for c in manifest["candidates"]:
        outputs = asset_outputs(project, c["asset_id"])
        media = outputs["proxy"] if c["media_type"] == "video" else outputs["audio_proxy"]
        tag = "video" if c["media_type"] == "video" else "audio"
        # Relative file URI, percent-encode special filename characters.
        src = "../02_PROXIES/" + media.name
        start, end = c["start"], c["end"]
        cards.append(f"""<article><label><input type="checkbox" data-id="{c['id']}"> Approve</label>
<h2>{html.escape(c['source_name'])}</h2><p>{start:.2f}s – {end:.2f}s · heuristic score {c['score']:.3f}</p>
<{tag} controls preload="metadata" src="{src}#t={start},{end}" style="width:100%"></{tag}>
<p>{html.escape(json.dumps(c['evidence'], ensure_ascii=False))}</p><p>{html.escape(c['excerpt'] or 'No transcript excerpt available.')}</p></article>""")
    content = """<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Bronstein • Review</title><style>body{font:16px system-ui;background:#171717;color:#eee;max-width:1000px;margin:auto;padding:24px}
article{border:1px solid #555;padding:18px;margin:20px 0;border-radius:8px;background:#222}h1{letter-spacing:.12em}h2{overflow-wrap:anywhere}
button{font:inherit;padding:10px 14px;cursor:pointer}video{max-height:420px}p{overflow-wrap:anywhere}label{font-weight:700}</style>
<h1>BRONSTEIN / REVIEW</h1><p>Candidate windows are suggestions, not final editorial judgments. Playback uses local proxies; originals are never changed.</p>
<button id="save">Download approved selection JSON</button><span id="count"></span>""" + "\n".join(cards) + f"""
<script type="application/json" id="data">{payload}</script><script>
const data=JSON.parse(document.getElementById('data').textContent);
const boxes=[...document.querySelectorAll('input[data-id]')];
function chosen(){{return boxes.filter(b=>b.checked).map(b=>b.dataset.id)}}
function update(){{document.getElementById('count').textContent=' '+chosen().length+' selected'}}
boxes.forEach(b=>b.addEventListener('change',update));update();
document.getElementById('save').onclick=()=>{{if(!chosen().length){{alert('Select at least one candidate.');return;}}
const out={{run_id:data.run_id,project:data.project,candidate_ids:chosen()}};
const url=URL.createObjectURL(new Blob([JSON.stringify(out,null,2)],{{type:'application/json'}}));
let a=document.createElement('a');a.href=url;a.download='bronstein-selection-'+data.run_id+'.json';a.click();setTimeout(()=>URL.revokeObjectURL(url),1000);}};
</script></html>"""
    dest.write_text(content, encoding="utf-8")


def rank(project, *, count=20, window=30, stride=10, keywords=None, brief="", profile="balanced", max_per_source=None):
    keywords = [k.strip() for k in (keywords or []) if k.strip()]
    all_candidates = []
    gaps = []
    with connect(project) as con:
        for asset in active_assets(con):
            aid = asset["id"]
            out = asset_outputs(project, aid)
            if not stage_done(con, aid, "probe") or not stage_done(con, aid, "proxy") or not out["probe"].is_file():
                gaps.append(asset["name"] + ": process first")
                continue
            meta = read_json(out["probe"])
            proxy = out["proxy"] if meta["video"] is not None else out["audio_proxy"]
            if not proxy.is_file():
                gaps.append(asset["name"] + ": proxy missing; rerun process")
                continue
            metrics = read_json(out["metrics"]) if stage_done(con, aid, "metrics") and out["metrics"].is_file() else []
            scenes = read_json(out["scenes"]) if stage_done(con, aid, "scenes") and out["scenes"].is_file() else []
            transcript = read_json(out["transcript"])["segments"] if stage_done(con, aid, "transcription") and out["transcript"].is_file() else []
            if not transcript and keywords:
                gaps.append(asset["name"] + ": no transcript; keyword scoring unavailable")
            all_candidates.extend(candidates(asset, meta, metrics, scenes, transcript, window, stride, keywords, profile))
    all_candidates.sort(key=lambda c: (-c["score"], c["asset_id"], c["start"]))
    selected = []
    for c in all_candidates:
        if max_per_source and sum(s["asset_id"] == c["asset_id"] for s in selected) >= max_per_source:
            continue
        if any(c["asset_id"] == s["asset_id"] and c["start"] < s["end"] and c["end"] > s["start"] for s in selected):
            continue
        selected.append(c)
        if len(selected) >= count:
            break
    if not selected:
        raise EngineError("No candidates. Ingest and process footage first.")
    rid = run_id()
    obj = {"version": VERSION, "project": project.name, "run_id": rid, "brief": brief,
           "method": "deterministic heuristic ranking; brief is retained as context, not interpreted semantically",
           "parameters": {"count": count, "window": window, "stride": stride, "keywords": keywords, "profile": profile, "max_per_source": max_per_source},
           "limitations": gaps, "candidates": selected}
    dest = project / "06_SELECTED_MOMENTS" / f"{rid}.json"
    write_json(dest, obj)
    make_review(project, obj, dest.with_suffix(".html"))
    return dest, dest.with_suffix(".html"), len(selected)


def manifest_for(project, rid):
    if not re.fullmatch(r"\d{8}-\d{6}-[0-9a-f]{8}", rid):
        raise EngineError("Invalid run identifier")
    path = project / "06_SELECTED_MOMENTS" / f"{rid}.json"
    if not path.is_file():
        raise EngineError(f"Unknown candidate run: {rid}")
    manifest = read_json(path)
    if manifest.get("project") != project.name or manifest.get("run_id") != rid:
        raise EngineError("Run manifest project/id mismatch")
    return manifest


def approve(project, rid, ids):
    manifest = manifest_for(project, rid)
    valid = {c["id"] for c in manifest["candidates"]}
    if not ids or len(set(ids)) != len(ids) or any(i not in valid for i in ids):
        raise EngineError("Provide unique candidate IDs from that run")
    dest = project / "06_SELECTED_MOMENTS" / f"selection-{run_id()}.json"
    write_json(dest, {"run_id": rid, "project": project.name, "candidate_ids": ids})
    return dest


def roughcut(project, root, selection_path, *, width=1280, height=720, fps=30):
    check_tools("ffmpeg", "ffprobe")
    selection = read_json(selection_path)
    if selection.get("project") != project.name:
        raise EngineError("Selection belongs to a different project")
    manifest = manifest_for(project, selection.get("run_id", ""))
    candidates_by_id = {c["id"]: c for c in manifest["candidates"]}
    ids = selection.get("candidate_ids", [])
    if not ids or len(set(ids)) != len(ids) or any(i not in candidates_by_id for i in ids):
        raise EngineError("Selection contains no candidates, duplicates, or unknown IDs")
    rid = run_id()
    published = project / "07_ROUGH_CUTS" / rid
    dest = published.with_name("." + rid + ".partial")
    dest.mkdir(parents=True, exist_ok=False)
    logdir = root / "07_LOGS" / project.name / "roughcuts" / rid
    timeline = []
    with connect(project) as con:
        # Preflight the entire selection before rendering clips.
        prepared = []
        for i in ids:
            c = candidates_by_id[i]
            src = source_for(con, project, c["asset_id"])
            metadata = read_json(asset_outputs(project, c["asset_id"])["probe"])
            start, end = float(c["start"]), float(c["end"])
            if not (0 <= start < end <= metadata["duration"] + .001):
                raise EngineError("Invalid source interval")
            prepared.append((c, src, metadata, start, end))
        for n, (c, src, metadata, start, end) in enumerate(prepared, 1):
            dur = end-start
            v, a = metadata["video"], metadata["audio"]
            clip = dest / f"clip-{n:03}.mp4"
            args = ["-ss", f"{start:.6f}", *ffmpeg_input(src)]
            if v is None:
                args += ["-f", "lavfi", "-i", f"color=c=black:s={width}x{height}:r={fps}"]
                vmap = "1:v:0"
            else:
                vmap = f"0:{v}"
            if a is None:
                args += ["-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo"]
                amap = "1:a:0"
            else:
                amap = f"0:{a}"
            args += ["-map", vmap, "-map", amap, "-t", f"{dur:.6f}",
                     "-vf", f"scale={width}:{height}:force_original_aspect_ratio=decrease:force_divisible_by=2,pad={width}:{height}:(ow-iw)/2:(oh-ih)/2,setsar=1,fps={fps}",
                     "-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-pix_fmt", "yuv420p",
                     "-af", "aresample=async=1:first_pts=0,apad", "-c:a", "aac", "-b:a", "160k", "-ar", "48000", "-ac", "2", "-movflags", "+faststart"]
            log(f"RENDER {n}/{len(ids)} {c['source_name']} {start:.2f}–{end:.2f}s")
            ffmpeg_atomic(args, clip, logdir / f"clip-{n:03}.log")
            timeline.append({"order": n, "candidate_id": c["id"], "asset_id": c["asset_id"],
                             "source": str(src), "source_in_seconds": start, "source_out_seconds": end,
                             "clip": clip.name, "rationale": c["evidence"]})
    concat = dest / "concat.txt"
    concat.write_text("".join(f"file 'clip-{n:03}.mp4'\n" for n in range(1,len(ids)+1)), encoding="utf-8")
    final = dest / "roughcut.mp4"
    ffmpeg_atomic(["-f", "concat", "-safe", "1", *ffmpeg_input(concat), "-c", "copy", "-movflags", "+faststart"],
                  final, logdir / "concat.log")
    timeline_obj = {"project": project.name, "source_run": manifest["run_id"], "render_id": rid,
                    "format": {"width":width,"height":height,"fps":fps}, "clips":timeline}
    write_json(dest / "timeline.json", timeline_obj)
    timeline_dir = project / "08_EDITING_TIMELINES"
    write_json(timeline_dir / f"{rid}.json", timeline_obj)
    with (timeline_dir / f"{rid}.csv").open("w", encoding="utf-8", newline="") as file:
        fields = ["order","candidate_id","asset_id","source","source_in_seconds","source_out_seconds","clip"]
        writer = csv.DictWriter(file, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(timeline)
    dest.rename(published)
    return published / final.name
