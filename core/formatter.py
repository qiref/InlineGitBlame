"""Formatting utilities for inline blame annotations and timestamps."""

from __future__ import annotations

import math
import time
import unicodedata
from typing import List, Optional, Tuple

from .config import PluginConfig
from .models import BlameInfo


class _SafeFormatDict(dict):
    def __missing__(self, key: str) -> str:
        return "{" + key + "}"


def truncate_text(text: str, max_length: int) -> str:
    if max_length <= 0 or len(text) <= max_length:
        return text
    if max_length <= 3:
        return text[:max_length]
    return text[: max_length - 3].rstrip() + "..."


def format_relative_time(
    timestamp: int,
    now: Optional[float] = None,
) -> str:
    current = time.time() if now is None else now
    diff = int(current - timestamp)
    if diff < 60:
        return "just now"
    if diff < 3600:
        return f"{diff // 60}m ago"
    if diff < 86400:
        return f"{diff // 3600}h ago"
    if diff < 86400 * 30:
        return f"{diff // 86400}d ago"
    if diff < 86400 * 365:
        return f"{diff // (86400 * 30)}mo ago"
    return f"{diff // (86400 * 365)}y ago"


def format_timestamp(timestamp: int, fmt: str) -> str:
    try:
        return time.strftime(fmt, time.localtime(timestamp))
    except (ValueError, OSError, OverflowError):
        try:
            return time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(timestamp))
        except (ValueError, OSError, OverflowError):
            return ""


def format_display_time(
    timestamp: int,
    config: PluginConfig,
    now: Optional[float] = None,
) -> str:
    if config.time_format == "relative":
        return format_relative_time(timestamp, now=now)
    if config.time_format == "auto":
        current = time.time() if now is None else now
        age_days = (current - timestamp) / 86400.0
        if age_days <= config.auto_absolute_after_days:
            return format_relative_time(timestamp, now=now)
    return format_timestamp(timestamp, config.date_format)


def _build_format_values(
    blame: BlameInfo,
    config: PluginConfig,
    now: Optional[float] = None,
) -> _SafeFormatDict:
    rel_time = format_relative_time(blame.author_time, now=now)
    abs_date = format_timestamp(blame.author_time, config.date_format)
    display_time = format_display_time(blame.author_time, config, now=now)
    summary = truncate_text(blame.summary, config.max_summary_length)

    return _SafeFormatDict(
        author=blame.author or "Unknown",
        author_mail=blame.author_mail,
        time=display_time,
        relative_time=rel_time,
        date=abs_date,
        short_hash=blame.short_hash,
        hash=blame.commit_hash,
        summary=summary,
        line=str(blame.line_no),
    )


def _render_blame_template(
    blame: BlameInfo,
    template: str,
    config: PluginConfig,
    now: Optional[float] = None,
) -> str:
    values = _build_format_values(blame, config, now=now)
    effective = template or "{author}, {time} ({short_hash})"
    try:
        return effective.format_map(values)
    except ValueError:
        return "{author}, {time} ({short_hash})".format_map(values)


def format_inline_text(
    blame: BlameInfo,
    config: PluginConfig,
    now: Optional[float] = None,
) -> str:
    prefix = config.phantom_style.prefix
    if blame.is_uncommitted:
        return f"{prefix}{config.uncommitted_text}"

    rendered = _render_blame_template(blame, config.inline_format, config, now=now)
    return f"{prefix}{rendered}"


def format_status_bar_text(
    blame: BlameInfo,
    config: PluginConfig,
    now: Optional[float] = None,
) -> str:
    """Format blame text for Sublime Text's status bar indicator."""
    if blame.is_uncommitted:
        return f"Git Blame: {config.uncommitted_text}"

    if config.status_bar_format:
        return _render_blame_template(blame, config.status_bar_format, config, now=now)

    rendered = _render_blame_template(blame, config.inline_format, config, now=now)
    return f"Git Blame: {rendered}"


def estimate_display_columns(text: str) -> float:
    cols = 0.0
    for ch in text:
        if unicodedata.east_asian_width(ch) in ("W", "F"):
            cols += 2.0
        else:
            cols += 1.0
    return cols


def _slice_by_columns(text: str, max_cols: int) -> str:
    cols = 0.0
    out = []
    for ch in text:
        w = 2.0 if unicodedata.east_asian_width(ch) in ("W", "F") else 1.0
        if cols + w > max_cols:
            break
        out.append(ch)
        cols += w
    return "".join(out)


def truncate_by_columns(text: str, max_cols: int) -> str:
    if max_cols <= 0 or estimate_display_columns(text) <= max_cols:
        return text
    if max_cols <= 3:
        return _slice_by_columns(text, max_cols)
    return _slice_by_columns(text, max_cols - 3).rstrip() + "..."


def truncate_path(path: str, max_cols: int = 56) -> str:
    """Truncate a long file path from leading directories while keeping the basename readable."""
    if estimate_display_columns(path) <= max_cols:
        return path
    parts = path.split("/")
    if len(parts) <= 1:
        return truncate_by_columns(path, max_cols)

    # Keep as many trailing segments as fit with a ".../" prefix
    kept: List[str] = [parts[-1]]
    prefix_cols = 4.0  # ".../"
    used = prefix_cols + estimate_display_columns(parts[-1])
    if used > max_cols:
        return ".../" + truncate_by_columns(parts[-1], max(6, max_cols - 4))

    for seg in reversed(parts[:-1]):
        seg_cols = estimate_display_columns(seg) + 1.0  # + "/"
        if used + seg_cols > max_cols:
            break
        kept.append(seg)
        used += seg_cols
    kept.reverse()
    return ".../" + "/".join(kept)


def truncate_commit_body(
    body: str,
    max_visual_lines: int = 5,
    line_width_cols: int = 68,
) -> Tuple[str, bool]:
    """Clamp commit body to `max_visual_lines` wrapped visual lines so the popup never scrolls.

    Returns `(preview_text, was_truncated)`.
    """
    cleaned = body.strip()
    if not cleaned:
        return "", False
    if max_visual_lines <= 0:
        return "", True

    raw_lines = cleaned.splitlines()
    out_lines: List[str] = []
    used_visual = 0
    truncated = False
    prev_blank = False

    for idx, raw_line in enumerate(raw_lines):
        line = raw_line.rstrip()
        if not line:
            if prev_blank or not out_lines:
                continue
            # Only keep a blank separator if we still have room for content after it
            if used_visual + 2 > max_visual_lines:
                truncated = any(item.strip() for item in raw_lines[idx + 1 :])
                break
            out_lines.append("")
            used_visual += 1
            prev_blank = True
            continue

        prev_blank = False
        cols = estimate_display_columns(line)
        needed_visual = max(1, int(math.ceil(cols / float(max(20, line_width_cols)))))
        remaining = max_visual_lines - used_visual

        if needed_visual <= remaining:
            out_lines.append(line)
            used_visual += needed_visual
            if used_visual >= max_visual_lines:
                if any(item.strip() for item in raw_lines[idx + 1 :]):
                    truncated = True
                break
        else:
            budget_cols = remaining * max(20, line_width_cols)
            out_lines.append(truncate_by_columns(line, budget_cols))
            truncated = True
            break

    while out_lines and not out_lines[-1]:
        out_lines.pop()

    if truncated and out_lines and not out_lines[-1].endswith("..."):
        out_lines[-1] = out_lines[-1].rstrip() + "..."

    return "\n".join(out_lines), truncated


def fit_inline_text_to_width(
    text: str,
    *,
    avail_px: float,
    em_width: float,
    padding_left: int,
    fallback_short_hash: Optional[str] = None,
) -> Tuple[Optional[str], int]:
    """Fit inline ghost text into `avail_px` so Sublime word-wrap never wraps it onto a new line.

    Returns `(fitted_text_or_None, effective_padding_left)`.
    When `None` is returned, callers should omit the inline phantom and fall back to the status bar.
    """
    if em_width <= 0:
        return text, padding_left

    char_px = em_width * 1.06
    full_px = estimate_display_columns(text) * char_px

    if padding_left + full_px <= avail_px:
        return text, padding_left

    tight_padding = min(padding_left, 10)
    if tight_padding + full_px <= avail_px:
        return text, tight_padding

    max_cols = int((avail_px - tight_padding) / char_px)
    if max_cols >= 12:
        trimmed = _slice_by_columns(text, max_cols - 3)
        # Avoid leaving an awkward unclosed parenthesis such as "(07..."
        last_open = trimmed.rfind("(")
        if last_open != -1 and ")" not in trimmed[last_open:]:
            trimmed = trimmed[:last_open]
        trimmed = trimmed.rstrip(" ,-:[")
        if trimmed:
            return trimmed + "...", tight_padding

    if fallback_short_hash and max_cols >= len(fallback_short_hash):
        return fallback_short_hash, tight_padding

    if max_cols >= 3:
        return "...", min(padding_left, 8)

    return None, padding_left
