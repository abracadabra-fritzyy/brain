"""deploy/langfuse/init.sh mints the Langfuse secrets once, as a pair.

It promises never to overwrite either file. A dangling symlink named
langfuse.env is not "nothing there": the old `-e` test missed it and the
secrets were written through the link, outside secrets/. And a failure
between the two writes left half the pair behind, which the same refusal
then kept forever. The script now refuses links too, mints into temporary
files, and links both into place (rolling the first back if the second
cannot land).
"""

from __future__ import annotations

import os
import shutil
import stat
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
INIT = ROOT / "deploy" / "langfuse" / "init.sh"
BASH = shutil.which("bash")


@unittest.skipIf(BASH is None, "bash is required")
class LangfuseInitTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        script_dir = self.root / "deploy" / "langfuse"
        script_dir.mkdir(parents=True)
        self.script = script_dir / "init.sh"
        shutil.copyfile(INIT, self.script)
        self.secrets = self.root / "secrets"
        self.secrets.mkdir()

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def run_init(self) -> subprocess.CompletedProcess:
        env = dict(os.environ, TEENY_SECRETS=str(self.secrets))
        return subprocess.run([BASH, str(self.script)], capture_output=True,
                              text=True, env=env)

    def test_a_dangling_link_is_refused_not_written_through(self) -> None:
        outside = self.root / "outside.env"
        (self.secrets / "langfuse.env").symlink_to(outside)
        result = self.run_init()
        self.assertNotEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertFalse(outside.exists(), "secrets were minted through the link")
        self.assertFalse((self.secrets / "langfuse-otlp.env").exists())

    def test_both_files_land_together_at_mode_600(self) -> None:
        result = self.run_init()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        for name in ("langfuse.env", "langfuse-otlp.env"):
            path = self.secrets / name
            self.assertTrue(path.is_file(), name)
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600, name)
        # No temporary minting files are left behind.
        self.assertEqual(sorted(p.name for p in self.secrets.iterdir()),
                         ["langfuse-otlp.env", "langfuse.env"])
        # And a second run still refuses to overwrite the pair.
        again = self.run_init()
        self.assertNotEqual(again.returncode, 0)



    def test_a_destination_that_becomes_a_directory_rolls_back(self) -> None:
        # Race: the otlp destination appears as a directory after the
        # refusal check but before linking. Plain `ln` would succeed by
        # creating the link inside that directory and report success with
        # only one of the pair in place; `ln -T` must fail and roll back.
        shim = self.root / "shim"
        shim.mkdir()
        real_chmod = shutil.which("chmod")
        (shim / "chmod").write_text(
            "#!/bin/sh\n"
            'mkdir -p "$TEENY_SECRETS/langfuse-otlp.env"\n'
            f'exec {real_chmod} "$@"\n')
        (shim / "chmod").chmod(0o755)
        env = dict(os.environ, TEENY_SECRETS=str(self.secrets),
                   PATH=f"{shim}:{os.environ['PATH']}")
        result = subprocess.run([BASH, str(self.script)], capture_output=True,
                                text=True, env=env)
        self.assertNotEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertFalse((self.secrets / "langfuse.env").exists(),
                         "first file was not rolled back")
        otlp = self.secrets / "langfuse-otlp.env"
        self.assertTrue(otlp.is_dir())
        self.assertEqual(list(otlp.iterdir()), [],
                         "link was created inside the destination directory")

    def test_retry_removes_staging_aliases_of_the_minted_pair(self) -> None:
        # A run forcibly stopped after linking both finals but before its
        # EXIT trap leaves hidden staging names hard-linked to the pair;
        # the retry must remove those aliases (same inode) while still
        # refusing to overwrite, and must not touch an unrelated file
        # that merely matches the staging pattern.
        env_file = self.secrets / "langfuse.env"
        otlp_file = self.secrets / "langfuse-otlp.env"
        env_file.write_text("POSTGRES_PASSWORD=x\n")
        otlp_file.write_text("LANGFUSE_OTLP_AUTH=y\n")
        env_alias = self.secrets / ".langfuse.env.AbC123"
        otlp_alias = self.secrets / ".langfuse-otlp.env.XyZ789"
        os.link(env_file, env_alias)
        os.link(otlp_file, otlp_alias)
        unrelated = self.secrets / ".langfuse.env.keepme"
        unrelated.write_text("not ours\n")
        result = self.run_init()
        self.assertNotEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertFalse(env_alias.exists(), "staging alias of langfuse.env left behind")
        self.assertFalse(otlp_alias.exists(), "staging alias of langfuse-otlp.env left behind")
        self.assertTrue(unrelated.exists(), "unrelated staging-pattern file removed")
        self.assertEqual(env_file.read_text(), "POSTGRES_PASSWORD=x\n")
        self.assertEqual(otlp_file.read_text(), "LANGFUSE_OTLP_AUTH=y\n")

    def test_retry_preserves_symlinked_final_targets(self) -> None:
        # A final supplied through a symlink to a staging-pattern name is
        # refused untouched: -ef follows the link, so alias cleanup must
        # not delete the backing file and leave the link dangling. Both
        # finals are covered, with the other final a regular file.
        for final, other in (("langfuse.env", "langfuse-otlp.env"),
                             ("langfuse-otlp.env", "langfuse.env")):
            with self.subTest(final=final):
                for path in self.secrets.iterdir():
                    path.unlink()
                backing = self.secrets / f".{final}.keepme"
                backing.write_text("credentials\n")
                (self.secrets / final).symlink_to(backing)
                (self.secrets / other).write_text("other\n")
                result = self.run_init()
                self.assertNotEqual(result.returncode, 0,
                                    result.stdout + result.stderr)
                self.assertTrue(backing.exists(),
                                f"backing file of symlinked {final} removed")
                self.assertEqual(backing.read_text(), "credentials\n")
                self.assertTrue((self.secrets / final).is_symlink())

    def test_retry_preserves_staging_symlink_to_final(self) -> None:
        # A staging-pattern symlink pointing at a regular final is an
        # operator reference, not a hard-link alias: -f/-ef follow the
        # link, so cleanup must skip symlinks and leave the name (and
        # the final it points at) untouched on a refused retry.
        env_file = self.secrets / "langfuse.env"
        otlp_file = self.secrets / "langfuse-otlp.env"
        env_file.write_text("env\n")
        otlp_file.write_text("otlp\n")
        link = self.secrets / ".langfuse.env.keepme"
        link.symlink_to(env_file)
        result = self.run_init()
        self.assertNotEqual(result.returncode, 0,
                            result.stdout + result.stderr)
        self.assertTrue(link.is_symlink(), "staging symlink to final removed")
        self.assertEqual(env_file.read_text(), "env\n")
        self.assertEqual(otlp_file.read_text(), "otlp\n")

    def test_retry_preserves_lone_staging_hard_link(self) -> None:
        # Same inode does not prove the initializer made the second
        # name: after a normal finish, an operator hard link matching
        # the staging pattern is -ef a final too. A killed run leaves
        # the staging aliases of both finals (covered above), so a lone
        # staging-pattern hard link beside the complete pair must be
        # preserved on a refused retry, for either final.
        env_file = self.secrets / "langfuse.env"
        otlp_file = self.secrets / "langfuse-otlp.env"
        for final, other in ((env_file, otlp_file), (otlp_file, env_file)):
            with self.subTest(final=final.name):
                for path in self.secrets.iterdir():
                    path.unlink()
                final.write_text("final\n")
                other.write_text("other\n")
                keep = self.secrets / f".{final.name}.keepme"
                os.link(final, keep)
                result = self.run_init()
                self.assertNotEqual(result.returncode, 0,
                                    result.stdout + result.stderr)
                self.assertTrue(keep.exists(),
                                "lone staging-pattern hard link removed")
                self.assertEqual(keep.read_text(), "final\n")
                self.assertEqual(final.read_text(), "final\n")
                self.assertEqual(other.read_text(), "other\n")

    def test_script_is_executable(self) -> None:
        self.assertTrue(INIT.stat().st_mode & stat.S_IXUSR, 'script must keep its executable bit (100755)')


if __name__ == "__main__":
    unittest.main()
