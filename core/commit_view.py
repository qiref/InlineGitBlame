"""Collapsible Commit Diff view document builder and inline action renderers."""

from dataclasses import dataclass, field
from typing import Dict, List, Optional, Set, Tuple

from .formatter import format_timestamp
from .models import CommitDetail, FileChange
from .renderer import _build_font_family_css

_SEPARATOR = "=" * 78


@dataclass
class CommitViewSession:
    """Mutable session state for an open collapsible Commit Diff view."""

    repo_root: str
    detail: CommitDetail
    expanded: Set[int] = field(default_factory=set)
    loading: Set[int] = field(default_factory=set)
    patches: Dict[int, str] = field(default_factory=dict)
    errors: Dict[int, str] = field(default_factory=dict)
    bulk_loading: bool = False
    copied_hash: bool = False
    file_header_lines: Dict[int, int] = field(default_factory=dict)
    file_line_ranges: Dict[int, Tuple[int, int]] = field(default_factory=dict)

    def file_index_at_line(self, row: int) -> Optional[int]:
        for idx, (start_row, end_row) in self.file_line_ranges.items():
            if start_row <= row <= end_row:
                return idx
        return None


@dataclass(frozen=True)
class RenderedCommitDocument:
    text: str
    toolbar_line: int
    file_header_lines: Dict[int, int]
    file_line_ranges: Dict[int, Tuple[int, int]]


def _format_file_stats(change: FileChange) -> str:
    if change.is_binary:
        return "(binary)"
    if change.insertions is not None and change.deletions is not None:
        return "(+{} -{})".format(change.insertions, change.deletions)
    return ""


def _format_file_header(change: FileChange, is_expanded: bool, is_loading: bool) -> str:
    if is_loading:
        marker = "[~]"
    elif is_expanded:
        marker = "[v]"
    else:
        marker = "[>]"

    status = (change.status or "M")[0].upper()
    if change.old_path:
        path_display = "{} -> {}".format(change.old_path, change.path)
    else:
        path_display = change.path

    stats = _format_file_stats(change)
    if stats:
        return "{} {}  {}  {}".format(marker, status, path_display, stats)
    return "{} {}  {}".format(marker, status, path_display)


def build_commit_document(
    session: CommitViewSession,
    date_format: str = "%Y-%m-%d %H:%M:%S",
) -> RenderedCommitDocument:
    """Build the full text and line-index map for a collapsible Commit Diff view."""
    detail = session.detail
    lines: List[str] = []

    lines.append("Commit: {}".format(detail.commit_hash))
    author_line = "Author: {}".format(detail.author or "Unknown")
    if detail.author_mail:
        author_line += " <{}>".format(detail.author_mail)
    lines.append(author_line)

    date_str = format_timestamp(detail.author_time, date_format)
    if detail.author_tz:
        date_str = "{} {}".format(date_str, detail.author_tz)
    lines.append("Date:   {}".format(date_str))

    if len(detail.parents) > 1:
        lines.append("Merge:  {}".format(" ".join(p[:8] for p in detail.parents)))

    lines.append("")
    # Indent commit message by 4 spaces (like `git show`) so lines starting with `- `
    # or `+ ` inside commit messages are never mis-highlighted as diff hunks.
    lines.append("    {}".format(detail.subject or "(no commit message)"))
    if detail.body.strip():
        lines.append("")
        for body_line in detail.body.strip().splitlines():
            lines.append("    {}".format(body_line) if body_line.strip() else "")

    lines.append("")
    lines.append(_SEPARATOR)
    toolbar_line = len(lines)
    lines.append(
        "Changed Files ({})  +{} -{}".format(
            detail.total_files,
            detail.total_insertions,
            detail.total_deletions,
        )
    )
    lines.append(_SEPARATOR)
    lines.append("")

    file_header_lines: Dict[int, int] = {}
    file_line_ranges: Dict[int, Tuple[int, int]] = {}

    if not detail.files:
        lines.append("    (No file changes in this commit)")
        lines.append("")
    else:
        for idx, change in enumerate(detail.files):
            is_expanded = idx in session.expanded
            is_loading = idx in session.loading
            start_row = len(lines)
            file_header_lines[idx] = start_row
            lines.append(_format_file_header(change, is_expanded, is_loading))
            end_row = start_row

            if is_expanded:
                err = session.errors.get(idx)
                patch = session.patches.get(idx)
                if err:
                    lines.append("    [Error] {}".format(err))
                    end_row = len(lines) - 1
                    lines.append("")
                elif patch:
                    patch_lines = patch.rstrip("\r\n").splitlines()
                    if patch_lines:
                        lines.extend(patch_lines)
                        end_row = len(lines) - 1
                    lines.append("")
                else:
                    lines.append("    Loading diff...")
                    end_row = len(lines) - 1
                    lines.append("")

            file_line_ranges[idx] = (start_row, end_row)

        lines.append("")
        lines.append(
            "Tip: Click [Expand] or press Enter on any file to toggle its diff; "
            "Shift+Enter opens it in a separate tab."
        )

    text = "\n".join(lines) + "\n"
    return RenderedCommitDocument(
        text=text,
        toolbar_line=toolbar_line,
        file_header_lines=file_header_lines,
        file_line_ranges=file_line_ranges,
    )


def render_toolbar_phantom(
    expanded_count: int,
    total_files: int,
    *,
    bulk_loading: bool = False,
    copied: bool = False,
    font_face: str = "",
) -> str:
    font_css = _build_font_family_css(font_face)
    copied_html = (
        ' <span class="ok">Copied</span>' if copied else ""
    )

    if bulk_loading:
        actions_html = '<span class="muted">Loading diffs...</span>'
    else:
        buttons: List[str] = []
        if total_files > 0:
            if expanded_count < total_files:
                buttons.append('<a class="btn" href="action:expand_all">Expand All</a>')
            if expanded_count > 0:
                buttons.append('<a class="btn" href="action:collapse_all">Collapse All</a>')
        buttons.append('<a class="btn-subtle" href="action:copy_hash">Copy Hash</a>')
        actions_html = " ".join(buttons) + copied_html

    return (
        '<body id="igb-commit-toolbar">'
        "<style>"
        "body {{ margin: 0; padding: 0; }}"
        "span.wrap {{ {font_css} font-size: 0.92rem; padding-left: 16px; }}"
        "a.btn {{ text-decoration: none; color: var(--bluish);"
        " background-color: color(var(--bluish) alpha(0.14));"
        " padding: 1px 7px; border-radius: 3px; }}"
        "a.btn-subtle {{ text-decoration: none; color: color(var(--foreground) alpha(0.8));"
        " background-color: color(var(--foreground) alpha(0.08));"
        " padding: 1px 7px; border-radius: 3px; }}"
        "span.muted {{ color: color(var(--foreground) alpha(0.55)); font-style: italic; }}"
        "span.ok {{ color: var(--greenish); font-weight: bold; }}"
        "</style>"
        '<span class="wrap">{actions}</span>'
        "</body>"
    ).format(font_css=font_css, actions=actions_html)


def render_file_action_phantom(
    file_idx: int,
    *,
    is_expanded: bool,
    is_loading: bool = False,
    font_face: str = "",
) -> str:
    font_css = _build_font_family_css(font_face)
    if is_loading:
        inner = '<span class="muted">Loading...</span>'
    else:
        toggle_label = "Collapse" if is_expanded else "Expand"
        toggle_cls = "btn-active" if is_expanded else "btn"
        inner = (
            '<a class="{cls}" href="action:toggle:{idx}">{label}</a> '
            '<a class="btn-subtle" href="action:open_tab:{idx}">Open Tab</a>'
        ).format(cls=toggle_cls, idx=file_idx, label=toggle_label)

    return (
        '<body id="igb-file-actions">'
        "<style>"
        "body {{ margin: 0; padding: 0; }}"
        "span.wrap {{ {font_css} font-size: 0.9rem; padding-left: 14px; }}"
        "a.btn {{ text-decoration: none; color: var(--bluish);"
        " background-color: color(var(--bluish) alpha(0.12));"
        " padding: 0px 6px; border-radius: 3px; }}"
        "a.btn-active {{ text-decoration: none; color: var(--yellowish);"
        " background-color: color(var(--yellowish) alpha(0.14));"
        " padding: 0px 6px; border-radius: 3px; }}"
        "a.btn-subtle {{ text-decoration: none; color: color(var(--foreground) alpha(0.72));"
        " background-color: color(var(--foreground) alpha(0.08));"
        " padding: 0px 6px; border-radius: 3px; }}"
        "span.muted {{ color: color(var(--foreground) alpha(0.55)); font-style: italic; }}"
        "</style>"
        '<span class="wrap">{inner}</span>'
        "</body>"
    ).format(font_css=font_css, inner=inner)
