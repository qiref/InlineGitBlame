import time
import unittest

from core.config import PhantomStyle, PluginConfig
from core.models import BlameInfo, CommitDetail, FileChange, UNCOMMITTED_HASH
from core.renderer import render_commit_popup, render_inline_phantom


def _blame(**overrides):
    data = dict(
        commit_hash="deadbeef1234567890abcdef1234567890abcdef",
        author="Alice <Admin>",
        author_mail="alice@example.com",
        author_time=1700000000,
        author_tz="+0800",
        committer="Alice",
        committer_time=1700000000,
        summary="fix: escape <b>html</b> & quotes",
        filename="app/main.py",
        line_no=10,
        orig_line_no=10,
    )
    data.update(overrides)
    return BlameInfo(**data)


class TestRenderer(unittest.TestCase):
    def test_inline_phantom_inherits_global_font_and_escapes_html(self):
        style = PhantomStyle(opacity=0.5, italic=True, padding_left=20, font_size="")
        html_out = render_inline_phantom(
            "Alice <Admin>, 2026-12-15 14:30:00",
            style,
            clickable=True,
            font_face="JetBrains Mono",
        )
        self.assertIn('href="action:show_detail"', html_out)
        self.assertIn("Alice &lt;Admin&gt;, 2026-12-15 14:30:00", html_out)
        self.assertIn('font-family: "JetBrains Mono", monospace;', html_out)
        self.assertIn("font-size: 1rem;", html_out)
        self.assertIn("alpha(0.50)", html_out)
        self.assertIn("padding-left: 20px;", html_out)

    def test_inline_phantom_fallback_font_and_custom_size(self):
        style = PhantomStyle(italic=False, font_size="0.9rem")
        html_out = render_inline_phantom("Bob, 2026-12-15 10:00:00", style, clickable=False)
        self.assertNotIn("href=", html_out)
        self.assertIn("font-family: monospace;", html_out)
        self.assertIn("font-size: 0.9rem;", html_out)
        self.assertIn("font-style: normal;", html_out)

    def test_popup_uncommitted(self):
        cfg = PluginConfig()
        html_out = render_commit_popup(_blame(commit_hash=UNCOMMITTED_HASH), None, cfg)
        self.assertIn("Uncommitted Changes", html_out)
        self.assertIn('href="action:working_diff"', html_out)

    def test_popup_loading_and_loaded_detail(self):
        cfg = PluginConfig(max_popup_files=2)
        b = _blame()
        expected_ts = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(b.author_time))

        loading_html = render_commit_popup(b, None, cfg, loading=True, font_face="Menlo")
        self.assertIn("Loading commit details...", loading_html)
        self.assertIn("deadbeef", loading_html)
        self.assertIn(expected_ts, loading_html)
        self.assertNotIn("ago)", loading_html)
        self.assertIn('font-family: "Menlo", monospace;', loading_html)
        self.assertIn("&lt;b&gt;html&lt;/b&gt; &amp; quotes", loading_html)
        self.assertIn('href="action:copy_hash"', loading_html)
        self.assertIn('href="action:commit_diff"', loading_html)
        self.assertIn('href="action:file_diff"', loading_html)

        detail = CommitDetail(
            commit_hash=b.commit_hash,
            author="Alice <Admin>",
            author_mail="alice@example.com",
            author_time=1700000000,
            author_tz="+0800",
            committer="Alice",
            committer_mail="alice@example.com",
            committer_time=1700000000,
            subject="fix: escape <b>html</b> & quotes",
            body="Line 1\nLine 2 with <tag>",
            parents=("1111111", "2222222"),
            files=(
                FileChange(status="M", path="app/main.py", insertions=5, deletions=2),
                FileChange(status="R", path="new.py", old_path="old.py", insertions=1, deletions=1),
                FileChange(status="A", path="bin.dat", is_binary=True),
            ),
            total_files=3,
            total_insertions=6,
            total_deletions=3,
        )
        loaded_html = render_commit_popup(
            b,
            detail,
            cfg,
            copied_label="Copied full hash",
            current_file_rel="app/main.py",
        )
        self.assertIn("Merge (2)", loaded_html)
        self.assertIn("Copied full hash", loaded_html)
        self.assertIn("Line 1<br>Line 2 with &lt;tag&gt;", loaded_html)
        self.assertIn("file-row file-current", loaded_html)
        self.assertIn("old.py -&gt; new.py", loaded_html)
        self.assertIn('href="action:file_diff_idx:0"', loaded_html)
        self.assertIn("... and 1 more file(s)", loaded_html)

    def test_popup_truncates_long_body_and_prioritizes_current_file(self):
        cfg = PluginConfig(max_popup_files=2, max_popup_body_lines=3)
        b = _blame(filename="src/z_current.go")
        long_body = "\n".join("Paragraph line {}".format(i) for i in range(25))
        detail = CommitDetail(
            commit_hash=b.commit_hash,
            author="Alice",
            author_mail="alice@example.com",
            author_time=1700000000,
            author_tz="+0800",
            committer="Alice",
            committer_mail="alice@example.com",
            committer_time=1700000000,
            subject="Big refactor commit",
            body=long_body,
            parents=("1111111",),
            files=(
                FileChange(status="M", path="src/a.go", insertions=1, deletions=0),
                FileChange(status="M", path="src/b.go", insertions=2, deletions=0),
                FileChange(status="M", path="src/z_current.go", insertions=10, deletions=3),
            ),
            total_files=3,
            total_insertions=13,
            total_deletions=3,
        )
        html_out = render_commit_popup(b, detail, cfg, current_file_rel="src/z_current.go")
        self.assertIn("Message truncated - open Commit Diff for full details", html_out)
        self.assertNotIn("Paragraph line 20", html_out)
        # Current file (original index 2) is prioritized to top with its ORIGINAL index 2 preserved
        self.assertIn('href="action:file_diff_idx:2"', html_out)
        self.assertIn("src/z_current.go", html_out)
        self.assertIn("... and 1 more file(s) - open Commit Diff", html_out)


if __name__ == "__main__":
    unittest.main()
