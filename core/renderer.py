"""MiniHTML rendering for inline phantoms and commit detail popups."""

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
        return 'font-family: "{}", monospace;'.format(safe_face)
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
    font_size_css = "font-size: {};".format(style.font_size or "1rem")
    base_css = (
        "{font_family}"
        "{font_size}"
        "color: color(var(--foreground) alpha({opacity:.2f}));"
        "font-style: {font_style};"
        "padding-left: {padding}px;"
    ).format(
        font_family=font_family_css,
        font_size=font_size_css,
        opacity=style.opacity,
        font_style=font_style,
        padding=style.padding_left,
    )

    escaped = _esc(text)
    if clickable:
        return (
            '<body id="inline-git-blame">'
            "<style>"
            "body {{ margin: 0; padding: 0; }}"
            "a.igb-inline {{ {base_css} text-decoration: none; }}"
            "</style>"
            '<a class="igb-inline" href="action:show_detail">{text}</a>'
            "</body>"
        ).format(base_css=base_css, text=escaped)

    return (
        '<body id="inline-git-blame">'
        "<style>"
        "body {{ margin: 0; padding: 0; }}"
        "span.igb-inline {{ {base_css} }}"
        "</style>"
        '<span class="igb-inline">{text}</span>'
        "</body>"
    ).format(base_css=base_css, text=escaped)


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
        return "st-{}".format(code)
    return "st-other"


def _render_file_row(
    idx: int,
    change: FileChange,
    current_file_rel: Optional[str],
) -> str:
    status_code = _esc((change.status or "M")[0].upper())
    st_cls = _status_css_class(change.status)

    if change.old_path:
        display_path = "{} -&gt; {}".format(
            _esc(truncate_path(change.old_path, max_cols=24)),
            _esc(truncate_path(change.path, max_cols=28)),
        )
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
            ' <span class="stats-add">+{ins}</span>'
            ' <span class="stats-del">-{dels}</span>'
        ).format(ins=change.insertions, dels=change.deletions)
    else:
        stat_html = ""

    return (
        '<div class="{row_cls}">'
        '<span class="{st_cls}">{status}</span> '
        '<a class="file-link" href="action:file_diff_idx:{idx}">{path}</a>'
        "{stat}"
        "</div>"
    ).format(
        row_cls=row_cls,
        st_cls=st_cls,
        status=status_code,
        idx=idx,
        path=display_path,
        stat=stat_html,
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
            "<style>{style}</style>"
            '<div class="card">'
            '<div class="header">'
            '<span class="uncommitted-badge">Uncommitted Changes</span>'
            "</div>"
            '<div class="meta">Line {line} has local modifications not yet committed.</div>'
            '<div class="actions">'
            '<a class="btn" href="action:working_diff">View Working Diff</a>'
            "</div>"
            "</div>"
            "</body>"
        ).format(style=popup_style, line=blame.line_no)

    author = detail.author if detail else blame.author
    author_mail = detail.author_mail if detail else blame.author_mail
    author_time = detail.author_time if detail else blame.author_time
    subject = detail.subject if detail else blame.summary
    body = detail.body if detail else ""

    abs_time = format_timestamp(author_time, config.detail_date_format)

    merge_html = ""
    if detail and len(detail.parents) > 1:
        merge_html = ' <span class="merge-badge">Merge ({})</span>'.format(len(detail.parents))

    copied_html = ""
    if copied_label:
        copied_html = '<span class="copied-badge">&#10003; {}</span>'.format(_esc(copied_label))

    mail_html = " &lt;{}&gt;".format(_esc(author_mail)) if author_mail else ""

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
            body_html = '<div class="body-text">{}</div>'.format("".join(parts))

    files_section = ""
    if loading:
        files_section = (
            '<div class="divider"></div>'
            '<div class="muted">Loading commit details...</div>'
        )
    elif error:
        files_section = (
            '<div class="divider"></div>'
            '<div class="error">{}</div>'
        ).format(_esc(error))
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
                "... and {} more file(s) - open Commit Diff</a></div>".format(remaining)
            )
        files_section = (
            '<div class="divider"></div>'
            '<div class="section-title">'
            "Changed Files ({total}) &nbsp;"
            '<span class="stats-add">+{ins}</span> '
            '<span class="stats-del">-{dels}</span>'
            "</div>"
            "{rows}"
        ).format(
            total=detail.total_files,
            ins=detail.total_insertions,
            dels=detail.total_deletions,
            rows="".join(rows),
        )

    return (
        '<body id="inline-git-blame-popup">'
        "<style>{style}</style>"
        '<div class="card">'
        '<div class="header">'
        '<span class="hash-badge">{short_hash}</span>{merge_html} '
        '<a class="btn-subtle" href="action:copy_hash">Copy Hash</a> '
        '<a class="btn-subtle" href="action:copy_short_hash">Copy Short</a>'
        "{copied_html}"
        "</div>"
        '<div class="meta">'
        '<span class="author">{author}</span>{mail_html}<br>'
        "{abs_time}"
        "</div>"
        '<div class="divider"></div>'
        '<div class="subject">{subject}</div>'
        "{body_html}"
        '<div class="actions">'
        '<a class="btn" href="action:commit_diff">Open Commit Diff</a> '
        '<a class="btn" href="action:file_diff">Open File Diff</a>'
        "</div>"
        "{files_section}"
        "</div>"
        "</body>"
    ).format(
        style=popup_style,
        short_hash=_esc(blame.short_hash),
        merge_html=merge_html,
        copied_html=copied_html,
        author=_esc(author or "Unknown"),
        mail_html=mail_html,
        abs_time=_esc(abs_time),
        subject=_esc(subject_preview),
        body_html=body_html,
        files_section=files_section,
    )
