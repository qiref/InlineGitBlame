import os
import shutil
import stat
import subprocess
import sys
import tempfile
import time
import unittest

from core.git_client import CancelToken, GitClient, get_repo_state_signature
from core.models import UNCOMMITTED_HASH


def _remove_tree(path):
    def _on_error(func, fpath, _exc):
        try:
            os.chmod(fpath, stat.S_IWRITE | stat.S_IREAD)
            func(fpath)
        except OSError:
            pass

    for _ in range(5):
        if not os.path.exists(path):
            return
        try:
            if sys.version_info >= (3, 12):
                shutil.rmtree(path, onexc=_on_error)
            else:
                shutil.rmtree(path, onerror=_on_error)
            return
        except OSError:
            time.sleep(0.05)
    shutil.rmtree(path, ignore_errors=True)


def _run_git(cwd, *args, env_extra=None):
    env = os.environ.copy()
    env.update({
        "GIT_AUTHOR_NAME": "Alice Dev",
        "GIT_AUTHOR_EMAIL": "alice@example.com",
        "GIT_COMMITTER_NAME": "Alice Dev",
        "GIT_COMMITTER_EMAIL": "alice@example.com",
        "GIT_AUTHOR_DATE": "1700000000 +0800",
        "GIT_COMMITTER_DATE": "1700000000 +0800",
    })
    if env_extra:
        env.update(env_extra)
    proc = subprocess.run(
        ["git"] + list(args),
        cwd=cwd,
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        check=True,
    )
    return proc.stdout.decode("utf-8", errors="replace").strip()


class TestGitClientIntegration(unittest.TestCase):
    def setUp(self):
        self.tmpdir_path = tempfile.mkdtemp(prefix="igb_git_test_")
        self.repo = os.path.realpath(self.tmpdir_path)
        _run_git(self.repo, "init", "-b", "main")
        self.client = GitClient("git")

    def tearDown(self):
        _remove_tree(self.tmpdir_path)

    def _write(self, rel_path, content):
        full = os.path.join(self.repo, rel_path)
        os.makedirs(os.path.dirname(full), exist_ok=True)
        if isinstance(content, bytes):
            with open(full, "wb") as fh:
                fh.write(content)
        else:
            with open(full, "w", encoding="utf-8", newline="\n") as fh:
                fh.write(content)
        return full

    def test_root_commit_blame_detail_and_diff(self):
        f1 = self._write("hello.py", "line1\nline2\nline3\n")
        _run_git(self.repo, "add", "hello.py")
        _run_git(self.repo, "commit", "-m", "feat: initial commit\n\nDetailed commit body here.")
        commit_hash = _run_git(self.repo, "rev-parse", "HEAD")

        blame = self.client.blame_line(f1, 2)
        self.assertIsNotNone(blame)
        self.assertEqual(blame.commit_hash, commit_hash)
        self.assertEqual(blame.author, "Alice Dev")
        self.assertEqual(blame.author_mail, "alice@example.com")
        self.assertEqual(blame.author_time, 1700000000)
        self.assertEqual(blame.summary, "feat: initial commit")
        self.assertFalse(blame.is_uncommitted)

        detail = self.client.get_commit_detail(self.repo, commit_hash)
        self.assertEqual(detail.subject, "feat: initial commit")
        self.assertEqual(detail.body, "Detailed commit body here.")
        self.assertEqual(detail.total_files, 1)
        self.assertEqual(detail.total_insertions, 3)
        self.assertEqual(detail.total_deletions, 0)
        self.assertEqual(detail.files[0].status, "A")
        self.assertEqual(detail.files[0].path, "hello.py")

        diff = self.client.get_commit_diff(self.repo, commit_hash)
        self.assertIn("+line2", diff.content)
        self.assertFalse(diff.truncated)

        file_diff = self.client.get_commit_diff(self.repo, commit_hash, rel_path="hello.py")
        self.assertIn("hello.py", file_diff.title)
        self.assertIn("+line1", file_diff.content)

        # Single-file patch & bulk patch helpers
        patch = self.client.get_file_patch(self.repo, commit_hash, "hello.py")
        self.assertIn("diff --git a/hello.py b/hello.py", patch)
        self.assertIn("+line2", patch)

        bulk = self.client.get_commit_patches_bulk(self.repo, commit_hash, detail.files)
        self.assertIn("hello.py", bulk)
        self.assertIn("+line3", bulk["hello.py"])

    def test_dirty_buffer_and_working_diff(self):
        f1 = self._write("app.py", "alpha\nbeta\n")
        _run_git(self.repo, "add", "app.py")
        _run_git(self.repo, "commit", "-m", "initial")

        # Unsaved buffer inserts a new line at line 1, shifting 'alpha' to line 2
        dirty_bytes = b"NEW UNSAVED LINE\nalpha\nbeta\n"
        b1 = self.client.blame_line(f1, 1, change_count=1, dirty_content=dirty_bytes)
        self.assertIsNotNone(b1)
        self.assertTrue(b1.is_uncommitted)
        self.assertEqual(b1.commit_hash, UNCOMMITTED_HASH)

        b2 = self.client.blame_line(f1, 2, change_count=1, dirty_content=dirty_bytes)
        self.assertIsNotNone(b2)
        self.assertFalse(b2.is_uncommitted)
        self.assertEqual(b2.summary, "initial")

        # Save modification on disk and verify working diff
        self._write("app.py", "alpha\nbeta modified\n")
        wdiff = self.client.get_working_diff(self.repo, "app.py")
        self.assertIn("+beta modified", wdiff.content)

    def test_rename_unicode_binary_and_merge_commit(self):
        # Commit 1: Chinese path + binary file + file to rename
        self._write("目录/中文.txt", "第一行\n第二行\n")
        self._write("old_name.py", "def foo():\n    return 1\n")
        self._write("logo.bin", b"\x00\x01\x02\x03\xff\xfe")
        _run_git(self.repo, "add", ".")
        _run_git(self.repo, "commit", "-m", "feat: 添加中文文件和二进制")
        c1 = _run_git(self.repo, "rev-parse", "HEAD")

        d1 = self.client.get_commit_detail(self.repo, c1)
        paths = {f.path: f for f in d1.files}
        self.assertIn("目录/中文.txt", paths)
        self.assertTrue(paths["logo.bin"].is_binary)

        # Commit 2: Rename old_name.py -> new_name.py
        _run_git(self.repo, "mv", "old_name.py", "new_name.py")
        _run_git(self.repo, "commit", "-m", "refactor: rename file")
        c2 = _run_git(self.repo, "rev-parse", "HEAD")

        d2 = self.client.get_commit_detail(self.repo, c2)
        self.assertEqual(d2.files[0].status, "R")
        self.assertEqual(d2.files[0].old_path, "old_name.py")
        self.assertEqual(d2.files[0].path, "new_name.py")

        # Blame line 1 of new_name.py points back to c1 with filename="old_name.py"
        new_full = os.path.join(self.repo, "new_name.py")
        b = self.client.blame_line(new_full, 1)
        self.assertEqual(b.commit_hash, c1)
        self.assertEqual(b.filename, "old_name.py")

        # File diff using blame.filename works cleanly across rename!
        fdiff = self.client.get_commit_diff(self.repo, b.commit_hash, rel_path=b.filename)
        self.assertIn("def foo()", fdiff.content)

        # Create a merge commit
        _run_git(self.repo, "checkout", "-b", "feature")
        self._write("feat.py", "x = 1\n")
        _run_git(self.repo, "add", "feat.py")
        _run_git(self.repo, "commit", "-m", "feat branch commit")

        _run_git(self.repo, "checkout", "main")
        self._write("main_only.py", "y = 2\n")
        _run_git(self.repo, "add", "main_only.py")
        _run_git(self.repo, "commit", "-m", "main branch commit")

        _run_git(self.repo, "merge", "--no-ff", "feature", "-m", "merge feature")
        merge_hash = _run_git(self.repo, "rev-parse", "HEAD")

        mdetail = self.client.get_commit_detail(self.repo, merge_hash)
        self.assertEqual(len(mdetail.parents), 2)
        self.assertTrue(any(f.path == "feat.py" for f in mdetail.files))

    def test_diff_truncation_cap(self):
        self._write("big.txt", "\n".join("line {:04d} abcdefghij".format(i) for i in range(500)) + "\n")
        self._write("second.txt", "second file content\n")
        _run_git(self.repo, "add", "big.txt", "second.txt")
        _run_git(self.repo, "commit", "-m", "big file")
        h = _run_git(self.repo, "rev-parse", "HEAD")

        res = self.client.get_commit_diff(self.repo, h, max_bytes=1024)
        self.assertTrue(res.truncated)
        self.assertIn("Diff truncated at 1024 bytes", res.content)

        # Bulk patch fetch truncated at 1024 bytes omits second.txt instead of caching a fake patch
        detail = self.client.get_commit_detail(self.repo, h)
        bulk = self.client.get_commit_patches_bulk(self.repo, h, detail.files, max_bytes=1024)
        self.assertIn("big.txt", bulk)
        self.assertNotIn("second.txt", bulk)
        # Fetching second.txt individually still loads its real patch
        single = self.client.get_file_patch(self.repo, h, "second.txt")
        self.assertIn("+second file content", single)

    def test_repo_signature_invalidates_after_new_commit(self):
        f1 = self._write("a.txt", "v1\n")
        _run_git(self.repo, "add", "a.txt")
        _run_git(self.repo, "commit", "-m", "commit one")
        b1 = self.client.blame_line(f1, 1)
        self.assertEqual(b1.summary, "commit one")

        sig1 = get_repo_state_signature(os.path.join(self.repo, ".git"))

        self._write("a.txt", "v2\n")
        _run_git(self.repo, "add", "a.txt")
        _run_git(
            self.repo,
            "commit",
            "-m",
            "commit two",
            env_extra={"GIT_AUTHOR_DATE": "1700001000 +0800", "GIT_COMMITTER_DATE": "1700001000 +0800"},
        )
        sig2 = get_repo_state_signature(os.path.join(self.repo, ".git"))
        self.assertNotEqual(sig1, sig2)

        b2 = self.client.blame_line(f1, 1)
        self.assertEqual(b2.summary, "commit two")

    def test_non_git_untracked_and_cancelled(self):
        with tempfile.TemporaryDirectory() as non_git:
            nf = os.path.join(non_git, "test.txt")
            with open(nf, "w", encoding="utf-8") as fh:
                fh.write("hello\n")
            self.assertIsNone(self.client.find_repo(nf))
            self.assertIsNone(self.client.blame_line(nf, 1))

        # Untracked file in git repo
        untracked = self._write("untracked.py", "print(1)\n")
        self.assertIsNone(self.client.blame_line(untracked, 1))

        # Pre-cancelled token
        f1 = self._write("ok.py", "a = 1\n")
        _run_git(self.repo, "add", "ok.py")
        _run_git(self.repo, "commit", "-m", "ok")
        token = CancelToken()
        token.cancel()
        self.assertIsNone(self.client.blame_line(f1, 1, cancel_token=token))


if __name__ == "__main__":
    unittest.main()
