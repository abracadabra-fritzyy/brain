"""bin/lib/inbound_config.py: the inbound sources' tables written into the
core's config every boot, their prompts the playbooks' bodies."""

from __future__ import annotations

import importlib.util
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location("inbound_config", REPO / "bin" / "lib" / "inbound_config.py")
inbound_config = importlib.util.module_from_spec(spec)
spec.loader.exec_module(inbound_config)  # type: ignore[union-attr]


class InboundConfigTest(unittest.TestCase):
    def prompt_of(self, playbook: str) -> str:
        with tempfile.TemporaryDirectory() as tmp:
            brain = Path(tmp)
            (brain / "playbooks").mkdir()
            (brain / "playbooks" / "mentions.md").write_text(playbook)
            return inbound_config.prompt(brain)

    def test_a_playbook_body_holding_plus_plus_plus_keeps_what_follows_it(self):
        # Only the first two +++ are the front matter's fences. A third one
        # in the body (a separator, a quoted fence, C+++) is the playbook's
        # own text: what follows it is still part of the prompt.
        got = self.prompt_of(
            "+++\ntitle = \"mentions\"\n+++\nFirst rule.\n+++\nSecond rule.\n"
        )
        self.assertIn("First rule.\n+++\nSecond rule.", got)
        self.assertNotIn("title =", got)

    def test_a_playbook_without_front_matter_is_kept_whole(self):
        got = self.prompt_of("First rule.\n+++\nSecond rule.\n")
        self.assertIn("First rule.\n+++\nSecond rule.", got)


if __name__ == "__main__":
    unittest.main()
