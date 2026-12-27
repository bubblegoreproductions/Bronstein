import contextlib
import io
import json
from pathlib import Path
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest.mock import patch

from bronstein import chat as c
from bronstein.engine import EngineError
from bronstein.cli import parser


class MockOllama(BaseHTTPRequestHandler):
    requests = []
    response = {"message": {"content": "A quiet frame."}, "done": True, "done_reason": "stop"}

    def log_message(self, *args):
        pass

    def send_json(self, payload):
        data = json.dumps(payload).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        if self.path == "/api/tags":
            self.send_json({"models": [{"name": c.MODEL}]})
        else:
            self.send_error(404)

    def do_POST(self):
        payload = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        self.requests.append(payload)
        self.send_json(self.response)


class TestChat(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        base = Path(self.temp.name)
        self.root = base / "BRONSTEIN"
        self.root.mkdir()
        self.volumes = base / "Volumes"
        self.volume = self.volumes / "External"
        self.projects = self.volume / "BRONSTEIN_MEDIA" / "01_PROJECTS"
        self.projects.mkdir(parents=True)
        (self.root / "01_PROJECTS").symlink_to(self.projects, target_is_directory=True)
        self.mount = patch.object(Path, "is_mount", lambda path: path == self.volume)
        self.mount.start()
        self.addCleanup(self.mount.stop)

    def archive(self):
        return c.Archive(self.root, self.volumes)

    def test_archive_persist_and_resume(self):
        a = self.archive()
        with a.lock():
            settings = a.settings()
            self.assertEqual(settings["num_predict"], 120)
            settings["temperature"] = .6
            a.save_settings(settings)
            session = a.new_session()
            a.append(session, "reference", content="A local reference")
            a.append(session, "user", content="Hi")
            a.append(session, "assistant", content="Hello", visible="Hello", repeated=False)
            a.append(session, "user", content="Interrupted")
            a.append(session, "error", status="interrupted")
            a.append(session, "user", content="Loop")
            a.append(session, "assistant", content="full repeated text", visible="short", repeated=True)
        b = self.archive()
        self.assertEqual(b.settings()["temperature"], .6)
        self.assertEqual(b.sessions()[0], session)
        self.assertEqual(b.recent(session), ([("Hi", "Hello")], "A local reference"))
        self.assertIn("full repeated text", session.read_text())
        self.assertEqual(session.stat().st_mode & 0o777, 0o600)
        self.assertTrue(b.new_session().exists())
        self.assertTrue(session.exists())

    def test_external_only_and_disconnect(self):
        a = self.archive()
        session = a.new_session()
        with patch.object(Path, "is_mount", return_value=False):
            with self.assertRaises(EngineError):
                self.archive()
            with self.assertRaises(EngineError):
                a.append(session, "user", content="Never written")
        self.assertNotIn("Never written", session.read_text())
        self.assertFalse((self.root / "Chat").exists())

    def test_no_internal_projects(self):
        (self.root / "01_PROJECTS").unlink()
        (self.root / "01_PROJECTS").mkdir()
        with self.assertRaises(EngineError):
            self.archive()

    def test_guardrails(self):
        self.assertEqual(c.remove_loop("One phrase. One phrase. One phrase."), ("One phrase.", True))
        self.assertEqual(c.remove_loop("One original sentence."), ("One original sentence.", False))
        self.assertNotIn("\033", c.clean_terminal("hello\033[2J"))
        messages = c.context_messages(c.DEFAULTS, [("a" * 900, "b" * 900)] * 12, "Now")
        self.assertLessEqual(sum(c.byte_length(m["content"]) for m in messages), c.CONTEXT_BYTES)
        self.assertEqual(messages[-1]["content"], "Now")
        with self.assertRaises(EngineError):
            c.context_messages(c.DEFAULTS, [], "a" * 2200, "b" * 1400)

    def test_incomplete_log_is_preserved(self):
        a = self.archive()
        session = a.new_session()
        with session.open("a") as out:
            out.write('{"role":')
        contents = session.read_bytes()
        with self.assertRaises(EngineError):
            a.recent(session)
        self.assertEqual(contents, session.read_bytes())
        self.assertTrue(a.new_session().exists())

    def test_project_reference_is_explicit_and_bounded(self):
        note = self.projects / "brief.md"
        note.write_text("One quiet shot")
        self.assertEqual(c.read_reference(self.root, "01_PROJECTS/brief.md"), "One quiet shot")
        note.write_text("a" * 1401)
        with self.assertRaises(EngineError):
            c.read_reference(self.root, str(note))
        outside = self.root / "private.md"
        outside.write_text("private")
        with self.assertRaises(EngineError):
            c.read_reference(self.root, str(outside))

    def test_loopback_chat_end_to_end(self):
        MockOllama.requests.clear()
        server = ThreadingHTTPServer(("127.0.0.1", 0), MockOllama)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        archive = self.archive()
        output = io.StringIO()
        with patch.object(c, "ENDPOINT", f"http://127.0.0.1:{server.server_port}"), \
             patch.object(c, "Archive", return_value=archive), \
             patch("builtins.input", side_effect=["Hello", "/bye"]), \
             contextlib.redirect_stdout(output):
            self.assertEqual(c.chat(self.root, new=True), 0)
        self.assertIn("A quiet frame.", output.getvalue())
        self.assertEqual(archive.recent(archive.sessions()[0]), ([("Hello", "A quiet frame.")], None))
        request = MockOllama.requests[-1]
        self.assertEqual(request["model"], c.MODEL)
        self.assertFalse(request["stream"])
        self.assertEqual(request["options"]["num_predict"], 120)
        self.assertEqual(request["options"]["temperature"], .5)
        self.assertEqual(request["options"]["repeat_penalty"], 1.2)
        self.assertEqual(request["messages"][0]["role"], "system")
        with contextlib.redirect_stdout(output):
            c.show_reply("Green response", True)
        self.assertIn(c.GREEN + "Green response" + c.RESET, output.getvalue())
        self.assertEqual(parser().parse_args(["chat", "--new"]).command, "chat")


if __name__ == "__main__":
    unittest.main()
