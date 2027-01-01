import contextlib
from datetime import date, timedelta
import io
import json
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest.mock import patch

from bronstein import chat
from bronstein import deliver as d
from bronstein import editor as ed
from bronstein import engine as e
from bronstein.cli import main
from bronstein.desk import DEFAULTS, Desk

LINES = [(0, 5, "Welcome back to the workshop."), (5.5, 11, "Today we are framing a small wall."),
         (11.5, 17, "The goose walked in and took my sandwich."), (17.5, 22, "Nobody said a word for a while."),
         (34, 39, "So I offered the goose a job."), (39.5, 44, "It starts on Monday."),
         (46, 51, "Measure the stud twice before you cut."), (51.5, 57, "That is the whole lesson.")]


class MockOllama(BaseHTTPRequestHandler):
    calls, mode = [], "good"

    def log_message(self, *args):
        pass

    def reply(self, payload):
        data = json.dumps(payload).encode()
        self.send_response(200)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        self.reply({"models": [{"name": DEFAULTS["editor_model"], "digest": "abc"}]})

    def do_POST(self):
        payload = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        self.calls.append(payload)
        if self.mode == "broken":
            return self.reply({"message": {"content": "not json"}, "done": True})
        text = payload["messages"][1]["content"].split("<<<\n")[1].split("\n>>>")[0]
        goose = "goose" in text
        answer = {"observed": "A person talks.", "quote": " ".join(text.split()[:4]), "why": "It is funny." if goose else "Plain.",
                  "complete": True, "fit": 9 if goose else 3, "hook": 8 if goose else 3,
                  "title": "Goose Takes My Sandwich" if goose else "Framing A Small Wall", "caption": "It happened."}
        if self.mode == "invents":
            answer["quote"] = "words nobody ever said"
        if text == "(no speech)":
            answer["quote"] = ""
        self.reply({"message": {"content": json.dumps(answer)}, "done": True})


def moment(start, end, asset="a" * 64, text="One two three four."):
    return {"id": f"{asset[:16]}-{start * 1000}-{end * 1000}", "asset_id": asset, "start": start, "end": end, "excerpt": text}


class PureTests(unittest.TestCase):
    def asset(self, **changes):
        return {"id": "a" * 64, "name": "x.mov", "duration": 60.0, "video": True, "metrics": [], "scenes": [],
                "segments": [{"start": a, "end": b, "text": t} for a, b, t in LINES], **changes}

    def test_spoken_windows_keep_whole_sentences(self):
        found = list(ed.spoken_windows(self.asset(), 8, 24))
        self.assertTrue(found)
        for start, end, clean in found:
            self.assertTrue(clean)
            for a, b, _ in LINES:
                self.assertFalse(a < start < b or a < end < b, (start, end))

    def test_quiet_and_still_moments_reach_the_pool(self):
        # One unbroken camera take: only the missing speech marks the pause.
        metrics = [{"t": t, "rms_db": -60 if 22 <= t < 34 else -20, "peak_db": -10} for t in range(60)]
        pool, _ = ed.build_pool([self.asset(metrics=metrics)], 8, 24, 6)
        self.assertTrue(any(m["start"] == 22 and m["end"] == 34 for m in pool), pool)
        self.assertTrue(all(ed.alike(a, b) <= .5 for a in pool for b in pool if a is not b))

    def test_silent_footage_still_yields_moments(self):
        pool, _ = ed.build_pool([self.asset(segments=[], scenes=[5.0])], 8, 24, 10)
        self.assertGreaterEqual(len(pool), 2)

    def test_opinions_are_checked_outside_the_model(self):
        good = {"observed": "", "quote": "two three", "why": "", "complete": True, "fit": 8, "hook": 8, "title": "A B C", "caption": ""}
        m = moment(0, 10)
        self.assertTrue(ed.check_opinion(good, m)["quote_verified"])
        invented = ed.check_opinion({**good, "quote": "never said this"}, m)
        self.assertFalse(invented["quote_verified"])
        self.assertLess(invented["score"], ed.check_opinion(good, m)["score"])
        for bad in ({"fit": 11}, {"fit": "8"}, {"complete": "yes"}, {"title": 3}):
            with self.assertRaises(ValueError):
                ed.check_opinion({**good, **bad}, m)
        self.assertTrue(any("3 to 5" in f for f in ed.check_opinion({**good, "title": "One"}, m)["flags"]))

    def test_picks_may_touch_but_not_collide(self):
        def scored(start, end, score, text):
            return {**moment(start, end, text=text), "score": score}
        picks = ed.choose([scored(0, 10.4, .9, "red barn door"), scored(10.1, 20, .8, "blue goose walks"),
                           scored(5, 15, .7, "green hammer falls")], 3)
        self.assertEqual([p["start"] for p in picks], [0, 10.1])

    def test_bounds(self):
        m = moment(30, 50)
        self.assertEqual(ed.check_bounds(m, 32, 48, 100, 60), (32, 48))
        for start, end in ((5, 50), (30, 90), (50, 30), (30, 30.5), ("30", 50), (30, float("nan"))):
            with self.assertRaises(ValueError):
                ed.check_bounds(m, start, end, 100, 60)

    def test_captions_stay_inside_the_clip(self):
        chunks = list(d.caption_chunks(self.asset()["segments"], 11.3, 22.4))
        self.assertEqual(" ".join(t for _, _, t in chunks), "The goose walked in and took my sandwich. Nobody said a word for a while.")
        self.assertTrue(all(0 <= a < b <= 11.2 for a, b, _ in chunks))
        self.assertNotIn("{", d.ass_file([(0, 1, r"{\b1}hi")], "Arial", "FFCC00").split("[Events]")[1])

    def test_desk_settings_are_checked(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            with self.assertRaises(e.EngineError):
                Desk(root, "missing")
            with self.assertRaises(e.EngineError):
                Desk.create(root, "../escape")
            desk = Desk.create(root, "night-show")
            for bad in ({"clips": 0}, {"post_times": ["25:00"]}, {"typo": 1}, {"timezone": "Mars/Base"}, {"captions": 1}):
                e.write_json(desk.file, {**DEFAULTS, **bad})
                with self.assertRaises(e.EngineError, msg=bad):
                    Desk(root, "night-show")


@unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "FFmpeg required")
class WorkflowTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        base = Path(temp.name)
        self.root = base / "BRONSTEIN's root"
        self.video = base / "long form.mp4"
        subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc2=s=320x180:r=15:d=60", "-f", "lavfi",
                        "-i", "sine=frequency=300:duration=60", "-pix_fmt", "yuv420p", str(self.video)], check=True)
        MockOllama.calls, MockOllama.mode = [], "good"
        server = ThreadingHTTPServer(("127.0.0.1", 0), MockOllama)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        # Stand-in for Whisper: same output files, known lines.
        transcript = {"language": "en", "engine": "test", "segments": [{"start": a, "end": b, "text": t} for a, b, t in LINES]}
        for p in (patch.object(chat, "ENDPOINT", f"http://127.0.0.1:{server.server_port}"),
                  patch.object(e, "transcribe", lambda *a: transcript)):
            p.start()
            self.addCleanup(p.stop)
        if "finished_files" not in self.id():  # full size is checked once; elsewhere a small frame keeps tests quick
            for name, value in (("W", 270), ("H", 480)):
                small = patch.object(d, name, value)
                small.start()
                self.addCleanup(small.stop)
        e.write_json(self.root / "00_SYSTEM" / "Configuration" / "bronstein.local.json", {"model_dir": "fake"})
        self.run_cli("init", "SHOW")
        self.run_cli("desk", "night-show", "--create")
        self.desk_file = self.root / "00_SYSTEM/Editorial_Rules/desks/night-show/desk.json"
        e.write_json(self.desk_file, {**DEFAULTS, "clips": 3, "min_seconds": 8, "max_seconds": 24, "pool": 8})
        self.project = self.root / "01_PROJECTS" / "SHOW"

    def run_cli(self, *args, ok=True):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = main(["--root", str(self.root), *map(str, args)])
        self.assertEqual(code == 0, ok, out.getvalue() + err.getvalue())
        return out.getvalue() + err.getvalue()

    def weekly(self, *args, ok=True):
        return self.run_cli("weekly", "SHOW", self.video, "--desk", "night-show", "--brief", "absurd humor", *args, ok=ok)

    def page(self, output):
        return Path(re.search(r"^(?:Review|Packet): (/.*)", output, re.M)[1])

    def review(self, page, verdicts, **changes):
        manifest = e.read_json(page.with_suffix(".json"))
        rows = [{"id": c["id"], "verdict": v, **changes} for c, v in zip(manifest["candidates"], verdicts)]
        path = self.root / f"review-{len(list(self.root.glob('review-*')))}.json"
        e.write_json(path, {"run_id": manifest["run_id"], "project": "SHOW", "decisions": rows})
        return path

    def deliveries(self):
        return [p for p in (self.project / "09_FINAL_EXPORTS").iterdir() if not p.name.startswith(".")]

    def test_weekly_to_finished_files(self):
        before = e.sha(self.video)
        page = self.page(self.weekly())
        picks = e.read_json(page.with_suffix(".json"))["candidates"]
        self.assertIn("goose", picks[0]["excerpt"])
        self.assertTrue(all(c["quote_verified"] for c in picks if c["excerpt"]))
        self.assertTrue(any("images" in c["messages"][1] for c in MockOllama.calls), "silent stretch should be judged on stills")
        self.assertIn("absurd humor", page.read_text())
        # Duplicate submission: same file and brief does no new work.
        calls = len(MockOllama.calls)
        self.assertEqual(self.page(self.weekly()), page)
        self.assertEqual(len(MockOllama.calls), calls)

        review = self.review(page, ["exceptional", "reject"], note="more of this", framing="fit")
        result = self.run_cli("finish", "SHOW", review, "--start-date", date.today() + timedelta(days=3))
        folder = self.deliveries()[0]
        delivery = e.read_json(folder / "delivery.json")
        self.assertEqual((len(delivery["clips"]), delivery["published"]), (1, False))
        clip = delivery["clips"][0]
        info = e.probe(folder / clip["file"])
        size = next((s["width"], s["height"]) for s in info["raw_ffprobe"]["streams"] if s["codec_type"] == "video")
        self.assertEqual(size, (1080, 1920))
        self.assertAlmostEqual(info["duration"], clip["end"] - clip["start"], delta=.15)
        self.assertTrue((folder / clip["cover"]).stat().st_size and list(folder.glob("*-thumbnail.jpg")) and list(folder.glob("*.srt")))
        self.assertEqual({p["platform"] for p in delivery["posts"]}, {"instagram", "youtube_shorts"})
        self.assertIn("DRAFT", (folder / "posts.csv").read_text())
        # Same review again: nothing re-rendered, re-planned or re-learned.
        self.assertIn("already delivered", self.run_cli("finish", "SHOW", review))
        desk = Desk(self.root, "night-show")
        self.assertEqual((len(self.deliveries()), len(desk.posts()), len(desk.rulings())), (1, 2, 2))
        self.assertEqual(desk.scoreboard()["local"]["kept_percent"], 50)
        # The ruling reaches the next prompt.
        self.weekly()
        self.assertIn("more of this", MockOllama.calls[-1]["messages"][1]["content"])
        # A near-identical cut is delivered but never planned twice.
        manifest = e.read_json(page.with_suffix(".json"))
        again = self.review(page, ["approve"], start=manifest["candidates"][0]["start"] + .5)
        self.assertIn("already planned", self.run_cli("finish", "SHOW", again))
        self.assertEqual(len(Desk(self.root, "night-show").posts()), 2)
        self.assertEqual(e.sha(self.video), before)

    def test_model_failures_stop_safely_and_resume(self):
        MockOllama.mode = "broken"
        self.assertIn("three times in a row", self.weekly(ok=False))
        self.assertFalse(list((self.project / "06_SELECTED_MOMENTS").glob("*.html")))
        MockOllama.mode = "invents"
        manifest = e.read_json(self.page(self.weekly()).with_suffix(".json"))
        self.assertTrue(any("does not match the transcript" in f for c in manifest["candidates"] for f in c["flags"]))

    def test_failed_render_resumes_without_repeating_finished_clips(self):
        page = self.page(self.weekly())
        review = self.review(page, ["approve", "approve"])
        real, made = d.render_clip, []

        def flaky(src, meta, clip, dest, *rest):
            if len(made) == 1:
                made.append("fail")
                raise e.EngineError("disk full")
            made.append(dest.name)
            return real(src, meta, clip, dest, *rest)
        with patch.object(d, "render_clip", flaky):
            self.assertIn("disk full", self.run_cli("finish", "SHOW", review, ok=False))
            self.assertEqual((self.deliveries(), Desk(self.root, "night-show").posts()), ([], []))
            self.run_cli("finish", "SHOW", review)
        self.assertEqual(len(made), 3)
        self.assertEqual(len(self.deliveries()), 1)

    def test_basic_ffmpeg_still_delivers_and_v1_commands_accept_editor_runs(self):
        page = self.page(self.weekly("--editor", "signals"))
        self.assertEqual(MockOllama.calls, [])
        with patch.object(d, "filters", lambda: set()):  # FFmpeg built without text support
            output = self.run_cli("finish", "SHOW", self.review(page, ["approve"]))
        self.assertIn("captions are in the .srt files", output)
        self.assertIn("covers have no title", output)
        self.assertTrue(list(self.deliveries()[0].glob("*.mp4")) and list(self.deliveries()[0].glob("*-cover.jpg")))
        picks = e.read_json(page.with_suffix(".json"))["candidates"]
        selection = self.run_cli("approve", "SHOW", page.stem, picks[0]["id"]).strip()
        self.assertIn("Rough cut:", self.run_cli("roughcut", "SHOW", selection, "--width", 320, "--height", 180))

    def test_missing_information_is_refused(self):
        self.assertIn("Not a readable", self.run_cli("weekly", "SHOW", self.root / "gone.mp4", ok=False))
        self.assertIn("does not exist", self.run_cli("weekly", "SHOW", self.video, "--desk", "nobody", ok=False))
        page = self.page(self.weekly())
        self.assertIn("needs a title", self.run_cli("finish", "SHOW", self.review(page, ["approve"], title=" "), ok=False))
        self.assertIn("verdict must be", self.run_cli("finish", "SHOW", self.review(page, ["maybe"]), ok=False))
        review = self.review(page, ["approve"])
        self.video.rename(self.video.with_name("offline.mp4"))
        self.assertIn("No matching source online", self.run_cli("finish", "SHOW", review, ok=False))
        self.assertIn("nothing was rendered", self.run_cli("finish", "SHOW", self.review(page, ["reject"])))

    def test_claude_packet_decision_and_blind_compare(self):
        self.assertIn("--share-with-claude", self.weekly("--editor", "claude", ok=False))
        self.assertEqual(MockOllama.calls, [])
        packet_path = self.page(self.weekly("--editor", "claude", "--share-with-claude"))
        packet = e.read_json(packet_path)
        self.assertEqual(MockOllama.calls, [], "the Claude seat must not call any model by itself")
        for m in packet["moments"]:
            for f in m["frames"]:
                self.assertTrue((packet_path.parent / f["file"]).is_file())
        self.assertNotIn(str(self.video.parent), packet_path.read_text(), "no local paths in the packet")
        m = next(m for m in packet["moments"] if "goose" in m["excerpt"])
        pick = {"moment_id": m["id"], "start": m["start"], "end": m["end"] - 1, "observed": "A goose story.", "quote": "the goose",
                "why": "Deadpan.", "complete": True, "fit": 9, "hook": 9, "title": "A Goose Gets Hired", "caption": "Meet the crew."}
        decision = packet_path.parent / "decision.json"
        self.assertIn("has not answered", self.run_cli("decide", "SHOW", packet["run_id"], ok=False))
        e.write_json(decision, {"run_id": packet["run_id"], "picks": [{**pick, "moment_id": "made-up"}, {**pick, "end": 500}]})
        problems = self.run_cli("decide", "SHOW", packet["run_id"], ok=False)
        self.assertIn("pick 1", problems)
        self.assertIn("pick 2", problems)
        e.write_json(decision, {"run_id": packet["run_id"], "picks": [pick]})
        self.run_cli("decide", "SHOW", packet["run_id"])
        local = self.page(self.weekly()).stem
        blind = self.page(self.run_cli("compare", "SHOW", local, packet["run_id"]))
        merged = e.read_json(blind.with_suffix(".json"))["candidates"]
        self.assertIn(["claude", "local"], [c["editors"] for c in merged])
        self.assertNotRegex(blind.read_text(), r"(?:claude|local) editor")
        self.run_cli("finish", "SHOW", self.review(blind, ["reject"] * len(merged)))
        self.assertEqual(set(Desk(self.root, "night-show").scoreboard()), {"claude", "local"})


if __name__ == "__main__":
    unittest.main()
