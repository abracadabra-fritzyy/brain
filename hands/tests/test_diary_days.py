"""bin/lib/diary_days.py: the days chain hashes a page's bytes, so a page
whose line endings are CRLF (or a lone CR) verifies against its chain
entry instead of reading as a page that moved."""

import hashlib
import sys
import tempfile
import types
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "bin" / "lib"))
try:
    import teeny_hands  # noqa: F401
except ImportError:
    # diary_days only needs hand.Refused at import time for verify(); the
    # real package may not be on the path in a bare test run.
    hand = types.SimpleNamespace()

    class Refused(Exception):
        def __init__(self, reason, **detail):
            super().__init__(reason)
            self.reason = reason
            self.detail = detail

    hand.Refused = Refused
    pkg = types.ModuleType("teeny_hands")
    pkg.hand = hand
    sys.modules["teeny_hands"] = pkg

import diary_days  # noqa: E402


class DiaryDaysVerifyTest(unittest.TestCase):
    def _chain(self, root: Path, page_bytes: bytes) -> None:
        (root / "days").mkdir()
        (root / "days" / "2026-12-01.md").write_bytes(page_bytes)
        line = diary_days.canonical({
            "seq": 1,
            "date": "2026-12-01",
            "sha256": hashlib.sha256(page_bytes).hexdigest(),
            "prev": diary_days.GENESIS,
        })
        (root / "days" / "chain.jsonl").write_text(line + "\n", encoding="ascii")
        (root / "days" / "head.json").write_text(
            diary_days.canonical({"seq": 1, "hash": diary_days.line_hash(line)}) + "\n",
            encoding="ascii",
        )

    def test_a_page_verifies_by_its_bytes_whatever_its_line_endings(self):
        for page_bytes in (b"# Day\r\n\r\nIt rained.\r\n",
                           b"# Day\rIt rained.\r",
                           b"# Day\n\nIt rained.\n"):
            with self.subTest(page_bytes=page_bytes), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                self._chain(root, page_bytes)
                seq, _prev, dates = diary_days.verify(root)
                self.assertEqual((seq, dates), (1, {"2026-12-01"}))

    def test_a_page_that_moved_still_breaks_the_chain(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self._chain(root, b"# Day\r\n\r\nIt rained.\r\n")
            (root / "days" / "2026-12-01.md").write_bytes(b"# Day\r\n\r\nIt poured.\r\n")
            with self.assertRaises(diary_days.hand.Refused):
                diary_days.verify(root)


if __name__ == "__main__":
    unittest.main()
