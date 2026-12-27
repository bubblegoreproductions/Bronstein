import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from bronstein import engine as e

APP = Path(__file__).resolve().parents[1] / "run.py"


class PureTests(unittest.TestCase):
    def test_keyword_window_ranking(self):
        asset = {"id": "b" * 64, "name": "local interview.mov"}
        meta = {"duration": 30.0, "video": 0}
        segments = [{"start": 12.5, "end": 17.5, "text": "An unexpected philosophical thought."}]
        rows = list(e.candidates(asset, meta, [], [], segments, 10, 10, ["philosophical"], "dialogue"))
        self.assertEqual(max(rows, key=lambda r:r["score"])["start"], 10)
        self.assertEqual(rows[1]["evidence"]["keyword_hits"], ["philosophical"])

    def test_project_name_guard(self):
        for name in ["../escape", "PROJECT_TEMPLATE", "/tmp/escape", ""]:
            with self.assertRaises(e.EngineError):
                e.project_path(Path("/tmp"), name)


@unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "FFmpeg required")
class IntegrationTests(unittest.TestCase):
    def test_end_to_end(self):
        import sys
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            root = base / "BRONSTEIN"
            original = base / "External Footage"
            original.mkdir()

            def cli(*args, check=True):
                run = subprocess.run([sys.executable, str(APP), "--root", str(root), *map(str,args)],
                                     capture_output=True, text=True)
                if check:
                    self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
                return run

            def ff(*args):
                subprocess.run(["ffmpeg", "-nostdin", "-v", "error", *map(str,args)], check=True,
                               capture_output=True)

            video = original / "video with spaces.mp4"
            ff("-f","lavfi","-i","testsrc2=s=160x120:r=15:d=6",
               "-f","lavfi","-i","sine=frequency=440:duration=6", "-c:v","libx264",
               "-pix_fmt","yuv420p","-c:a","aac", video)
            silent = original / "silent.mp4"
            ff("-f","lavfi","-i","color=c=red:s=160x120:r=15:d=3",
               "-f","lavfi","-i","color=c=blue:s=160x120:r=15:d=3",
               "-filter_complex","[0:v][1:v]concat=n=2:v=1:a=0[out]","-map","[out]",
               "-c:v","libx264","-pix_fmt","yuv420p",silent)
            audio = original / "audio only.wav"
            ff("-f","lavfi","-i","sine=frequency=880:duration=6","-c:a","pcm_s16le",audio)
            duplicate = original / "duplicate.mp4"
            shutil.copyfile(video,duplicate)
            originals = {p:e.sha(p) for p in original.iterdir()}

            cli("init","Test Project")
            project = root / "01_PROJECTS" / "Test Project"
            self.assertTrue(all((project/d).is_dir() for d in e.PROJECT_DIRS))
            cli("ingest","Test Project",original)
            status = json.loads(cli("status","Test Project").stdout)
            self.assertEqual((status["assets"],status["sources"]),(3,4))
            self.assertEqual(json.loads(cli("ingest","Test Project",original).stdout)["unchanged"],4)
            cli("process","Test Project")
            with e.connect(project) as con:
                cache_before = [tuple(r) for r in con.execute("SELECT asset_id,name,updated FROM stages ORDER BY asset_id,name")]
                silent_id = e.sha(silent)
                scenes = e.read_json(e.asset_outputs(project,silent_id)["scenes"])
                self.assertTrue(any(2.5 < t < 3.5 for t in scenes),scenes)
            self.assertIn("cached",cli("process","Test Project").stdout)
            with e.connect(project) as con:
                cache_after = [tuple(r) for r in con.execute("SELECT asset_id,name,updated FROM stages ORDER BY asset_id,name")]
                self.assertEqual(cache_before,cache_after)
            # Missing generated proxy must trigger regeneration.
            path = e.asset_outputs(project,e.sha(video))["proxy"]
            path.unlink()
            cli("process","Test Project")
            self.assertTrue(path.is_file())
            cli("rank","Test Project","--window",3,"--stride",2,"--count",3,"--max-per-source",1)
            manifest = next((project/"06_SELECTED_MOMENTS").glob("*.json"))
            data = e.read_json(manifest)
            self.assertEqual(len(data["candidates"]),3)
            self.assertEqual(len({c["asset_id"] for c in data["candidates"]}),3)
            self.assertTrue(manifest.with_suffix(".html").is_file())
            sel = Path(cli("approve","Test Project",data["run_id"],"--all").stdout.strip())
            cli("roughcut","Test Project",sel,"--width",320,"--height",180,"--fps",15)
            final = next((project/"07_ROUGH_CUTS").glob("*/roughcut.mp4"))
            info = e.probe(final)
            self.assertAlmostEqual(info["duration"],9,delta=.3)
            self.assertEqual(len(e.read_json(final.parent/"timeline.json")["clips"]),3)
            self.assertEqual({p:e.sha(p) for p in original.iterdir()},originals)
            # Offline source is detected before rendering instead of silently using proxies.
            offline = base/"offline"
            original.rename(offline)
            result = cli("roughcut","Test Project",sel,"--width",320,"--height",180,check=False)
            self.assertNotEqual(result.returncode,0)
            self.assertIn("No matching source online",result.stderr)


if __name__ == "__main__":
    unittest.main()
