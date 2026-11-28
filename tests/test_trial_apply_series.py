import os
import subprocess
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "trial-apply-series.sh"


def git(directory, *args):
    return subprocess.run(
        ["git", "-C", str(directory), *args],
        check=True,
        capture_output=True,
        text=True,
    )


def patch(old_path, new_path, body):
    return (
        f"diff --git a/{old_path} b/{new_path}\n"
        f"--- a/{old_path}\n"
        f"+++ b/{new_path}\n"
        f"{body}"
    )


class TrialApplySeriesTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="trial-apply-")
        self.root = Path(self.temporary.name)
        self.mesa = self.root / "mesa"
        self.mesa.mkdir()
        git(self.mesa, "init", "-q")
        git(self.mesa, "config", "user.name", "Test")
        git(self.mesa, "config", "user.email", "test@example.invalid")
        (self.mesa / "a.c").write_text("before\n", encoding="utf-8")
        (self.mesa / "offset.c").write_text(
            "head1\nhead2\nhead3\nanchor\nold\ntail\n", encoding="utf-8"
        )
        (self.mesa / "fail.c").write_text("unrelated\n", encoding="utf-8")
        (self.mesa / "x.h").write_text("before\n", encoding="utf-8")
        git(self.mesa, "add", ".")
        git(self.mesa, "commit", "-qm", "base")
        self.patches = self.root / "patches"
        (self.patches / "common").mkdir(parents=True)

    def tearDown(self):
        self.temporary.cleanup()

    def run_script(self, *args):
        log = self.root / "trial.log"
        env = os.environ.copy()
        env["PANVK_PATCH_ROOT"] = str(self.patches)
        result = subprocess.run(
            [str(SCRIPT), "--mesa", str(self.mesa), "--log", str(log), *args],
            capture_output=True,
            text=True,
            env=env,
        )
        return result, log.read_text(encoding="utf-8") if log.exists() else ""

    def test_classifies_ok_offset_fail(self):
        (self.patches / "common" / "001-ok.patch").write_text(
            patch("a.c", "a.c", "@@ -1 +1 @@\n-before\n+after\n"),
            encoding="utf-8",
        )
        (self.patches / "common" / "002-offset.patch").write_text(
            patch(
                "offset.c",
                "offset.c",
                "@@ -1,2 +1,2 @@\n anchor\n-old\n+new\n",
            ),
            encoding="utf-8",
        )
        (self.patches / "common" / "003-fail.patch").write_text(
            patch(
                "fail.c",
                "fail.c",
                "@@ -1 +1 @@\n-absent\n+replacement\n",
            ),
            encoding="utf-8",
        )

        result, log = self.run_script()

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("OK common/001-ok.patch", log)
        self.assertIn("OFFSET common/002-offset.patch", log)
        self.assertIn("FAIL common/003-fail.patch", log)
        self.assertIn("FAIL common/003-fail.patch :: fail.c:1", log)
        self.assertIn("SUMMARY ok=1 offset=1 fail=1 cascade=0", log)

    def test_cascade_when_created_file_missing(self):
        (self.mesa / "fail.c").write_text(
            "b.c: No such file or directory\nunrelated\n", encoding="utf-8"
        )
        git(self.mesa, "add", "fail.c")
        git(self.mesa, "commit", "-qm", "cascade fixture")
        (self.patches / "common" / "001-create-fail.patch").write_text(
            "diff --git a/b.c b/b.c\n"
            "new file mode 100644\n"
            "--- /dev/null\n"
            "+++ b/b.c\n"
            "@@ -0,0 +1 @@\n"
            "+created\n"
            "diff --git a/fail.c b/fail.c\n"
            "--- a/fail.c\n"
            "+++ b/fail.c\n"
            "@@ -1 +1 @@\n"
            "-absent\n"
            "+replacement\n",
            encoding="utf-8",
        )
        (self.patches / "common" / "002-use-created.patch").write_text(
            "diff --git a/z-missing.c b/z-missing.c\n"
            "--- a/z-missing.c\n"
            "+++ b/z-missing.c\n"
            "@@ -1 +1 @@\n"
            "-old\n"
            "+new\n"
            "diff --git a/b.c b/b.c\n"
            "--- a/b.c\n"
            "+++ b/b.c\n"
            "@@ -1 +1 @@\n"
            "-created\n"
            "+updated\n",
            encoding="utf-8",
        )
        (self.patches / "common" / "003-fail-context.patch").write_text(
            patch(
                "fail.c",
                "fail.c",
                "@@ -1,2 +1,2 @@\n b.c: No such file or directory\n-absent\n+replacement\n",
            ),
            encoding="utf-8",
        )

        result, log = self.run_script()

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("FAIL common/001-create-fail.patch", log)
        self.assertIn("FAIL-CASCADE common/002-use-created.patch", log)
        self.assertIn("FAIL common/003-fail-context.patch", log)
        self.assertIn("SUMMARY ok=0 offset=0 fail=2 cascade=1", log)

    def test_copies_family_files_after_patches(self):
        family_files = self.patches / "common" / "files"
        family_files.mkdir()
        (family_files / "x.h").write_text("#define COPIED 1\n", encoding="utf-8")
        (self.patches / "common" / "001-x.patch").write_text(
            patch("x.h", "x.h", "@@ -1 +1 @@\n-before\n+patched\n"),
            encoding="utf-8",
        )

        result, log = self.run_script()

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual((self.mesa / "x.h").read_text(encoding="utf-8"), "#define COPIED 1\n")
        self.assertIn("OK common/001-x.patch", log)
        self.assertIn("SUMMARY ok=1 offset=0 fail=0 cascade=0", log)

    def test_refuses_dirty_tree(self):
        (self.mesa / "untracked.txt").write_text("dirty\n", encoding="utf-8")

        result, _ = self.run_script()

        self.assertEqual(result.returncode, 2)

    def test_refuses_shallow_tree_without_source_pin(self):
        head = git(self.mesa, "rev-parse", "HEAD").stdout.strip()
        (self.mesa / ".git" / "shallow").write_text(head + "\n", encoding="utf-8")

        result, _ = self.run_script()

        self.assertEqual(result.returncode, 2)

    def test_accepts_shallow_candidate_with_explicit_source_pin(self):
        source_pin = git(self.mesa, "rev-parse", "HEAD").stdout.strip()
        (self.mesa / "candidate.txt").write_text("candidate\n", encoding="utf-8")
        git(self.mesa, "add", "candidate.txt")
        git(self.mesa, "commit", "-qm", "candidate")
        (self.mesa / ".git" / "shallow").write_text(source_pin + "\n")

        rejected, _ = self.run_script()
        accepted, log = self.run_script("--source-pin", source_pin)

        self.assertEqual(rejected.returncode, 2)
        self.assertEqual(accepted.returncode, 0, accepted.stderr)
        self.assertIn("SUMMARY ok=0 offset=0 fail=0 cascade=0", log)

    def test_refuses_tree_outside_allowed_roots(self):
        log = self.root / "outside.log"
        result = subprocess.run(
            [str(SCRIPT), "--mesa", str(ROOT), "--log", str(log)],
            capture_output=True,
            text=True,
            env={**os.environ, "PANVK_PATCH_ROOT": str(self.patches)},
        )

        self.assertEqual(result.returncode, 2)


if __name__ == "__main__":
    unittest.main()
