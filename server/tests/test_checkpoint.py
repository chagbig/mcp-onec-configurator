# -*- coding: utf-8 -*-
"""№36 (v1.21): checkpoint — точка отката агента. Fake-мост: cfg_archive_cf
заглушён откликом, md_journal отсутствует (journal_recent=0 — честная
деградация); проверяются: имя/метка, state prev-связка, label-санитизация."""
from __future__ import annotations

import json
import os
import sys
import time
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))


class TestCheckpoint(unittest.TestCase):
    def setUp(self) -> None:
        from mcp_snegopat.config import Config
        from mcp_snegopat.server import Toolkit
        from fake_bridge import FakeBridge
        self.tmp = tempfile.TemporaryDirectory(prefix="mcp-chk-")
        self.root = Path(self.tmp.name)
        self.fake = FakeBridge(self.root, pid=os.getpid()).start()
        self.cfg = Config(root=self.root, journal_path=self.root / "journal.jsonl")
        self.tk = Toolkit(self.cfg)
        for _ in range(300):
            if self.tk.bridge.live_sessions():
                break
            time.sleep(0.01)
        else:
            self.fail("подставной мост не поднялся за 3 с")
        # cfg_archive_cf у fake-моста не реализован — подменяем ответ op
        self.orig_call = self.tk.bridge.call

        def call(pid, op, args, timeout=None):
            if op == "cfg_archive_cf":
                return {"file": r"Y:\Snegopat-mcp\backups\mcp-20261119-100000.cf",
                        "sent": True}
            return self.orig_call(pid, op, args, timeout=timeout)

        self.tk.bridge.call = call

    def tearDown(self) -> None:
        self.fake.stop()
        self.tmp.cleanup()

    def test_checkpoint_shapes_and_state(self) -> None:
        r1 = self.tk.checkpoint(label="перед правками")
        self.assertTrue(r1["checkpoint"].startswith("checkpoint-"))
        self.assertIn("перед_правками", r1["checkpoint"])  # label санитизирован
        self.assertEqual(r1["prev"], None)
        self.assertTrue(r1["cf"].endswith(".cf"))
        self.assertEqual(r1["journal_recent"], 0)  # fake-мост без md_journal
        r2 = self.tk.checkpoint(label="после правок")
        self.assertEqual(r2["prev"],
                         r"Y:\Snegopat-mcp\backups\mcp-20261119-100000.cf")
        self.assertTrue(r2["checkpoint"] != r1["checkpoint"])

    def test_state_file_written(self) -> None:
        self.tk.checkpoint(label="x")
        state = self.root / "checkpoint.last.json"
        data = json.loads(state.read_text(encoding="utf-8-sig"))
        self.assertIn("file", data)
        self.assertIn("label", data)

    def test_label_sanitized(self) -> None:
        r = self.tk.checkpoint(label="abc/def:ghi*jkl")
        self.assertNotIn("/", r["checkpoint"])
        self.assertNotIn(":", r["checkpoint"])


if __name__ == "__main__":
    unittest.main()
