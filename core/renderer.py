"""MiniHTML rendering for inline phantoms and commit detail popups."""

from __future__ import annotations

import html
from typing import List, Optional, Tuple

from .config import PhantomStyle, PluginConfig
from .formatter import (
    format_timestamp,
    truncate_by_columns,
    truncate_commit_body,
    truncate_path,
)
from .models import BlameInfo, CommitDetail, FileChange


def _esc(text: str) -> str:
    return html.escape(text, quote=True)


def _sanitize_font_face(font_face: str) -> str:
    return (
        font_face.replace("\\", "")
        .replace('"', "")
        .replace("'", "")
        .replace(";", "")
        .replace("{", "")
        .replace("}", "")
        .strip()
    )


def build_font_family_css(font_face: str) -> str:
    """Build a sanitized MiniHTML font-family CSS declaration."""
    safe_face = _sanitize_font_face(font_face) if font_face else ""
    if safe_face:
        return f'font-family: "{safe_face}", monospace;'
    return "font-family: monospace;"


def render_inline_phantom(
    text: str,
    style: PhantomStyle,
    clickable: bool = True,
    font_face: str = "",
) -> str:
    font_style = "italic" if style.italic else "normal"
    font_family_css = build_font_family_css(font_face)
    # 1rem in Sublime Text minihtml equals the active view's global font_size
    # and scales automatically with editor zoom.
    font_size_css = f"font-size: {style.font_size or '1rem'};"
    base_css = (
        f"{font_family_css}"
        f"{font_size_css}"
        f"color: color(var(--foreground) alpha({style.opacity:.2f}));"
        f"font-style: {font_style};"
        f"padding-left: {style.padding_left}px;"
    )

    escaped = _esc(text)
    if clickable:
        return (
            '<body id="inline-git-blame">'
            "<style>"
            "body { margin: 0; padding: 0; }"
            f"a.igb-inline {{ {base_css} text-decoration: none; }}"
            "</style>"
            f'<a class="igb-inline" href="action:show_detail">{escaped}</a>'
            "</body>"
        )

    return (
        '<body id="inline-git-blame">'
        "<style>"
        "body { margin: 0; padding: 0; }"
        f"span.igb-inline {{ {base_css} }}"
        "</style>"
        f'<span class="igb-inline">{escaped}</span>'
        "</body>"
    )


_POPUP_STYLE_TEMPLATE = """
body {{
    margin: 0;
    padding: 0;
    font-family: system;
    color: var(--foreground);
    background-color: var(--background);
}}
.card {{
    padding: 10px 14px;
}}
.header {{
    margin-bottom: 6px;
}}
.hash-badge {{
    {mono_font_css}
    font-weight: bold;
    color: var(--bluish);
    background-color: color(var(--foreground) alpha(0.08));
    padding: 1px 6px;
    border-radius: 3px;
}}
.uncommitted-badge {{
    font-weight: bold;
    color: var(--yellowish);
    background-color: color(var(--yellowish) alpha(0.14));
    padding: 1px 6px;
    border-radius: 3px;
}}
.merge-badge {{
    color: var(--purplish);
    background-color: color(var(--purplish) alpha(0.14));
    padding: 1px 5px;
    border-radius: 3px;
    font-size: 0.88rem;
}}
.copied-badge {{
    color: var(--greenish);
    font-weight: bold;
    font-size: 0.9rem;
    padding-left: 6px;
}}
.meta {{
    color: color(var(--foreground) alpha(0.75));
    font-size: 0.92rem;
    margin-bottom: 8px;
}}
.author {{
    font-weight: bold;
    color: var(--foreground);
}}
.divider {{
    border-top: 1px solid color(var(--foreground) alpha(0.14));
    margin: 8px 0;
}}
.subject {{
    font-weight: bold;
    font-size: 1.02rem;
    margin-bottom: 4px;
}}
.body-text {{
    color: color(var(--foreground) alpha(0.88));
    font-size: 0.94rem;
    margin-top: 4px;
}}
.actions {{
    margin-top: 8px;
    margin-bottom: 4px;
}}
a.btn {{
    text-decoration: none;
    color: var(--bluish);
    background-color: color(var(--bluish) alpha(0.12));
    padding: 2px 8px;
    border-radius: 3px;
    font-size: 0.9rem;
}}
a.btn-subtle {{
    text-decoration: none;
    color: color(var(--foreground) alpha(0.82));
    background-color: color(var(--foreground) alpha(0.08));
    padding: 2px 7px;
    border-radius: 3px;
    font-size: 0.88rem;
}}
.section-title {{
    font-size: 0.88rem;
    font-weight: bold;
    color: color(var(--foreground) alpha(0.72));
    margin-bottom: 4px;
}}
.stats-add {{
    color: var(--greenish);
    {mono_font_css}
    font-size: 0.88rem;
}}
.stats-del {{
    color: var(--redish);
    {mono_font_css}
    font-size: 0.88rem;
}}
.file-row {{
    {mono_font_css}
    font-size: 0.88rem;
    margin: 2px 0;
}}
.file-current {{
    font-weight: bold;
}}
a.file-link {{
    text-decoration: none;
    color: var(--foreground);
}}
.st-A {{ color: var(--greenish); font-weight: bold; }}
.st-M {{ color: var(--bluish); font-weight: bold; }}
.st-D {{ color: var(--redish); font-weight: bold; }}
.st-R {{ color: var(--purplish); font-weight: bold; }}
.st-other {{ color: var(--yellowish); font-weight: bold; }}
.muted {{
    color: color(var(--foreground) alpha(0.55));
    font-size: 0.88rem;
    font-style: italic;
}}
a.more-link {{
    text-decoration: none;
    color: color(var(--bluish) alpha(0.85));
    font-size: 0.86rem;
    font-style: italic;
}}
.error {{
    color: var(--redish);
    font-size: 0.9rem;
}}
"""


def _status_css_class(status: str) -> str:
    code = (status or "M")[0].upper()
    if code in ("A", "M", "D", "R"):
        return f"st-{code}"
    return "st-other"


def _render_file_row(
    idx: int,
    change: FileChange,
    current_file_rel: Optional[str],
) -> str:
    status_code = _esc((change.status or "M")[0].upper())
    st_cls = _status_css_class(change.status)

    if change.old_path:
        old_disp = _esc(truncate_path(change.old_path, max_cols=24))
        new_disp = _esc(truncate_path(change.path, max_cols=28))
        display_path = f"{old_disp} -&gt; {new_disp}"
    else:
        display_path = _esc(truncate_path(change.path, max_cols=54))

    is_current = bool(
        current_file_rel
        and (change.path == current_file_rel or change.old_path == current_file_rel)
    )
    row_cls = "file-row file-current" if is_current else "file-row"

    if change.is_binary:
        stat_html = ' <span class="muted">(binary)</span>'
    elif change.insertions is not None and change.deletions is not None:
        stat_html = (
            f' <span class="stats-add">+{change.insertions}</span>'
            f' <span class="stats-del">-{change.deletions}</span>'
        )
    else:
        stat_html = ""

    return (
        f'<div class="{row_cls}">'
        f'<span class="{st_cls}">{status_code}</span> '
        f'<a class="file-link" href="action:file_diff_idx:{idx}">{display_path}</a>'
        f"{stat_html}"
        "</div>"
    )


def _select_popup_files(
    files: Tuple[FileChange, ...],
    max_files: int,
    current_file_rel: Optional[str],
) -> List[Tuple[int, FileChange]]:
    """Select up to `max_files` entries, prioritizing the current file while preserving original indices."""
    indexed = list(enumerate(files))
    if len(indexed) <= max_files or not current_file_rel:
        return indexed[:max_files]

    current_items = [
        item for item in indexed
        if item[1].path == current_file_rel or item[1].old_path == current_file_rel
    ]
    other_items = [
        item for item in indexed
        if not (item[1].path == current_file_rel or item[1].old_path == current_file_rel)
    ]
    return (current_items + other_items)[:max_files]


def render_commit_popup(
    blame: BlameInfo,
    detail: Optional[CommitDetail],
    config: PluginConfig,
    *,
    loading: bool = False,
    error: Optional[str] = None,
    copied_label: Optional[str] = None,
    current_file_rel: Optional[str] = None,
    font_face: str = "",
) -> str:
    popup_style = _POPUP_STYLE_TEMPLATE.format(
        mono_font_css=build_font_family_css(font_face)
    )

    if blame.is_uncommitted:
        return (
            '<body id="inline-git-blame-popup">'
            f"<style>{popup_style}</style>"
            '<div class="card">'
            '<div class="header">'
            '<span class="uncommitted-badge">Uncommitted Changes</span>'
            "</div>"
            f'<div class="meta">Line {blame.line_no} has local modifications not yet committed.</div>'
            '<div class="actions">'
            '<a class="btn" href="action:working_diff">View Working Diff</a>'
            "</div>"
            "</div>"
            "</body>"
        )

    author = detail.author if detail else blame.author
    author_mail = detail.author_mail if detail else blame.author_mail
    author_time = detail.author_time if detail else blame.author_time
    subject = detail.subject if detail else blame.summary
    body = detail.body if detail else ""

    abs_time = format_timestamp(author_time, config.detail_date_format)

    merge_html = ""
    if detail and len(detail.parents) > 1:
        merge_html = f' <span class="merge-badge">Merge ({len(detail.parents)})</span>'

    copied_html = ""
    if copied_label:
        copied_html = f'<span class="copied-badge">&#10003; {_esc(copied_label)}</span>'

    mail_html = f" &lt;{_esc(author_mail)}&gt;" if author_mail else ""

    subject_preview = truncate_by_columns(subject or "(no commit message)", max_cols=110)

    body_html = ""
    if body.strip():
        line_cols = max(44, int((config.popup_max_width - 40) / 9.2))
        body_preview, body_truncated = truncate_commit_body(
            body,
            max_visual_lines=config.max_popup_body_lines,
            line_width_cols=line_cols,
        )
        parts = []
        if body_preview:
            parts.append(_esc(body_preview).replace("\n", "<br>"))
        if body_truncated:
            parts.append(
                '<div><a class="more-link" href="action:commit_diff">'
                "Message truncated - open Commit Diff for full details</a></div>"
            )
        if parts:
            body_html = f'<div class="body-text">{"".join(parts)}</div>'

    files_section = ""
    if loading:
        files_section = (
            '<div class="divider"></div>'
            '<div class="muted">Loading commit details...</div>'
        )
    elif error:
        files_section = (
            '<div class="divider"></div>'
            f'<div class="error">{_esc(error)}</div>'
        )
    elif detail:
        displayed = _select_popup_files(
            detail.files,
            config.max_popup_files,
            current_file_rel,
        )
        rows = [
            _render_file_row(orig_idx, ch, current_file_rel)
            for orig_idx, ch in displayed
        ]
        remaining = detail.total_files - len(displayed)
        if remaining > 0:
            rows.append(
                '<div><a class="more-link" href="action:commit_diff">'
                f"... and {remaining} more file(s) - open Commit Diff</a></div>"
            )
        rows_html = "".join(rows)
        files_section = (
            '<div class="divider"></div>'
            '<div class="section-title">'
            f"Changed Files ({detail.total_files}) &nbsp;"
            f'<span class="stats-add">+{detail.total_insertions}</span> '
            f'<span class="stats-del">-{detail.total_deletions}</span>'
            "</div>"
            f"{rows_html}"
        )

    short_hash_esc = _esc(blame.short_hash)
    author_esc = _esc(author or "Unknown")
    abs_time_esc = _esc(abs_time)
    subject_esc = _esc(subject_preview)

    return (
        '<body id="inline-git-blame-popup">'
        f"<style>{popup_style}</style>"
        '<div class="card">'
        '<div class="header">'
        f'<span class="hash-badge">{short_hash_esc}</span>{merge_html} '
        '<a class="btn-subtle" href="action:copy_hash">Copy Hash</a> '
        '<a class="btn-subtle" href="action:copy_short_hash">Copy Short</a>'
        f"{copied_html}"
        "</div>"
        '<div class="meta">'
        f'<span class="author">{author_esc}</span>{mail_html}<br>'
        f"{abs_time_esc}"
        "</div>"
        '<div class="divider"></div>'
        f'<div class="subject">{subject_esc}</div>'
        f"{body_html}"
        '<div class="actions">'
        '<a class="btn" href="action:commit_diff">Open Commit Diff</a> '
        '<a class="btn" href="action:file_diff">Open File Diff</a>'
        "</div>"
        f"{files_section}"
        "</div>"
        "</body>"
    )
