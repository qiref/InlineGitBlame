import unittest

from core.commit_view import (
    CommitViewSession,
    build_commit_document,
    render_file_action_phantom,
    render_toolbar_phantom,
)
from core.git_client import split_commit_patch_by_file
from core.models import CommitDetail, FileChange


def _sample_detail():
    return CommitDetail(
        commit_hash="76ccb7f09a1b2c3d4e5f6a7b8c9d0e1f2a3b4c5d",
        author="janedoe",
        author_mail="jane@example.com",
        author_time=1700000000,
        author_tz="+0800",
        committer="janedoe",
        committer_mail="jane@example.com",
        committer_time=1700000000,
        subject="feat: collapsible commit diff view",
        body="- item 1\n- item 2",
        parents=("1111111111111111111111111111111111111111",),
        files=(
            FileChange(status="A", path="src/a.go", insertions=10, deletions=0),
            FileChange(status="M", path="src/b.go", insertions=5, deletions=2),
            FileChange(status="R", path="src/new.go", old_path="src/old.go", insertions=1, deletions=1),
        ),
        total_files=3,
        total_insertions=16,
        total_deletions=3,
    )


class TestCommitView(unittest.TestCase):
    def test_default_collapsed_document_structure(self):
        session = CommitViewSession(repo_root="/tmp/repo", detail=_sample_detail())
        doc = build_commit_document(session)

        # Commit message body lines starting with `- ` are indented by 4 spaces
        self.assertIn("    - item 1", doc.text)
        self.assertIn("Changed Files (3)  +16 -3", doc.text)
        self.assertIn("[>] A  src/a.go  (+10 -0)", doc.text)
        self.assertIn("[>] M  src/b.go  (+5 -2)", doc.text)
        self.assertIn("[>] R  src/old.go -> src/new.go  (+1 -1)", doc.text)
        self.assertNotIn("diff --git", doc.text)
        self.assertEqual(len(doc.file_header_lines), 3)

    def test_expanded_file_and_line_range_lookup(self):
        session = CommitViewSession(repo_root="/tmp/repo", detail=_sample_detail())
        session.patches[1] = "diff --git a/src/b.go b/src/b.go\n@@ -1,2 +1,2 @@\n-old\n+new\n"
        session.expanded.add(1)
        doc = build_commit_document(session)
        session.file_header_lines = doc.file_header_lines
        session.file_line_ranges = doc.file_line_ranges

        self.assertIn("[>] A  src/a.go  (+10 -0)", doc.text)
        self.assertIn("[v] M  src/b.go  (+5 -2)", doc.text)
        self.assertIn("+new", doc.text)

        start_row, end_row = doc.file_line_ranges[1]
        self.assertGreater(end_row, start_row)
        # Cursor anywhere inside file 1's diff maps back to file index 1
        self.assertEqual(session.file_index_at_line(start_row), 1)
        self.assertEqual(session.file_index_at_line(end_row), 1)
        self.assertEqual(session.file_index_at_line(doc.file_header_lines[0]), 0)
        self.assertIsNone(session.file_index_at_line(0))

    def test_toolbar_and_file_action_phantoms(self):
        tb_collapsed = render_toolbar_phantom(0, 3, font_face="Menlo")
        self.assertIn('href="action:expand_all"', tb_collapsed)
        self.assertNotIn('href="action:collapse_all"', tb_collapsed)
        self.assertIn('href="action:copy_hash"', tb_collapsed)
        self.assertIn('font-family: "Menlo", monospace;', tb_collapsed)

        tb_partial = render_toolbar_phantom(1, 3, copied=True)
        self.assertIn('href="action:expand_all"', tb_partial)
        self.assertIn('href="action:collapse_all"', tb_partial)
        self.assertIn("Copied", tb_partial)

        f_collapsed = render_file_action_phantom(2, is_expanded=False)
        self.assertIn('href="action:toggle:2">Expand</a>', f_collapsed)
        self.assertIn('href="action:open_tab:2">Open Tab</a>', f_collapsed)

        f_expanded = render_file_action_phantom(2, is_expanded=True)
        self.assertIn('href="action:toggle:2">Collapse</a>', f_expanded)

        f_loading = render_file_action_phantom(2, is_expanded=False, is_loading=True)
        self.assertIn("Loading...", f_loading)

    def test_split_commit_patch_by_file(self):
        raw = (
            "diff --git a/src/a.go b/src/a.go\n"
            "--- a/src/a.go\n"
            "+++ b/src/a.go\n"
            "@@ -1 +1 @@\n"
            "-a\n+b\n"
            "diff --git a/old name.txt b/new name.txt\n"
            "similarity index 90%\n"
            "rename from old name.txt\n"
            "rename to new name.txt\n"
            "@@ -1 +1 @@\n"
            "-x\n+y\n"
            "diff --git a/bin.dat b/bin.dat\n"
            "Binary files /dev/null and b/bin.dat differ\n"
        )
        mapping = split_commit_patch_by_file(raw)
        self.assertIn("src/a.go", mapping)
        self.assertIn("+b", mapping["src/a.go"])
        self.assertIn("new name.txt", mapping)
        self.assertIn("rename to new name.txt", mapping["new name.txt"])
        self.assertIn("bin.dat", mapping)
        self.assertIn("Binary files", mapping["bin.dat"])


if __name__ == "__main__":
    unittest.main()
