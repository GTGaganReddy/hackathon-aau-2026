"""Code interpreter: inputs prepared, outputs offered, paths cannot escape, and (when Docker is up) a real run."""

import asyncio
import tempfile
import time
import unittest
from pathlib import Path

from app import sandbox


class SandboxTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        (self.root / "s1").mkdir()
        self.src = self.root / "s1" / "abc.docx"
        self.src.write_bytes(b"word file")

    def tearDown(self):
        self.tmp.cleanup()

    def test_prepare_inputs_under_their_names(self):
        final = self.root / "final.pdf"
        final.write_bytes(b"%PDF")
        work = sandbox.prepare(self.root, "s1", [
            {"file_id": "abc", "filename": "Vertrag.docx", "path": str(self.src)},
            {"file_id": "def456", "filename": "Vertrag.docx", "path": str(self.src)}], [(final, "Vertrag_final.pdf")])
        self.assertTrue((work / "inputs" / "Vertrag.docx").is_file())
        self.assertTrue((work / "inputs" / "Vertrag_def456.docx").is_file())   # same name twice: both kept
        self.assertTrue((work / "inputs" / "final" / "Vertrag_final.pdf").is_file())
        self.assertTrue((work / "out").is_dir())

    def test_outputs_and_no_path_escape(self):
        work = sandbox.prepare(self.root, "s1", [])
        (work / "out" / "old.txt").write_text("x")
        t = time.time()
        time.sleep(0.05)
        (work / "out" / "sub").mkdir()
        (work / "out" / "sub" / "new.pdf").write_bytes(b"%PDF")
        names = [f["name"] for f in sandbox.outputs(self.root, "s1", since=t)]
        self.assertEqual(names, ["sub/new.pdf"])
        self.assertEqual(sandbox.outputs(self.root, "s1", since=t)[0]["url"], "/api/sessions/s1/work/out/sub/new.pdf")
        self.assertTrue(sandbox.output_path(self.root, "s1", "sub/new.pdf").is_file())
        for bad in ("../inputs/Vertrag.docx", "../../s1/abc.docx", "nothing.pdf"):
            with self.assertRaises(KeyError):
                sandbox.output_path(self.root, "s1", bad)

    def test_real_run_in_docker(self):
        if not sandbox.status().get("ready"):
            self.skipTest("Docker or the sandbox image is not available")
        sandbox.prepare(self.root, "s1", [])
        r = asyncio.run(sandbox.run_code(self.root, "s1", "import os\nopen('out/hello.txt','w').write('hi')\nprint(os.getuid())"))
        self.assertEqual(r["exit_code"], 0, r)
        self.assertNotEqual(r["stdout"].strip(), "0")                     # not root inside the box
        self.assertIn("out/hello.txt", r["files_changed"])
        r = asyncio.run(sandbox.run_code(self.root, "s1", "ls /work; cat /etc/hostname >/dev/null; ls /host 2>&1 | head -1", "bash"))
        self.assertIn("out", r["stdout"])                                   # sees its work folder, nothing of the host


if __name__ == "__main__":
    unittest.main()
