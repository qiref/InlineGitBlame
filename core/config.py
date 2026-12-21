"""Typed configuration loader with validation and safe defaults."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable, Mapping, Optional, Tuple


def _as_bool(value: Any, default: bool) -> bool:
    if isinstance(value, bool):
        return value
    return default


def _as_int(value: Any, default: int, min_val: int, max_val: int) -> int:
    if isinstance(value, bool):
        return default
    try:
        parsed = int(value)
    except (TypeError, ValueError):
        return default
    return max(min_val, min(max_val, parsed))


def _as_float(value: Any, default: float, min_val: float, max_val: float) -> float:
    if isinstance(value, bool):
        return default
    try:
        parsed = float(value)
    except (TypeError, ValueError):
        return default
    return max(min_val, min(max_val, parsed))


def _as_str(value: Any, default: str) -> str:
    if isinstance(value, str):
        return value
    return default


def _as_str_tuple(value: Any, default: Tuple[str, ...]) -> Tuple[str, ...]:
    if isinstance(value, (list, tuple)):
        return tuple(str(item) for item in value if isinstance(item, str) and item)
    return default


@dataclass(frozen=True)
class PhantomStyle:
    opacity: float = 0.45
    italic: bool = True
    padding_left: int = 24
    font_size: str = ""
    prefix: str = ""

    @classmethod
    def from_dict(cls, raw: Any) -> PhantomStyle:
        if not isinstance(raw, Mapping):
            return cls()
        return cls(
            opacity=_as_float(raw.get("opacity"), 0.45, 0.1, 1.0),
            italic=_as_bool(raw.get("italic"), True),
            padding_left=_as_int(raw.get("padding_left"), 24, 0, 200),
            font_size=_as_str(raw.get("font_size"), "").strip(),
            prefix=_as_str(raw.get("prefix"), ""),
        )


VALID_DISPLAY_MODES: Tuple[str, ...] = ("inline", "status_bar", "both", "none")


def normalize_display_mode(value: Any) -> Optional[str]:
    if not isinstance(value, str):
        return None
    mode = value.strip().lower()
    if mode == "status_bar_only":
        return "status_bar"
    if mode in VALID_DISPLAY_MODES:
        return mode
    return None


def _resolve_display_mode(getter: Callable[[str, Any], Any]) -> str:
    mode = normalize_display_mode(getter("display_mode", None))
    if mode in ("status_bar", "both", "none"):
        return mode

    # Backward compatibility for legacy `show_inline` / `show_in_status_bar` settings
    raw_inline = getter("show_inline", None)
    raw_status_bar = getter("show_in_status_bar", None)
    if isinstance(raw_status_bar, str) and raw_status_bar.strip().lower() in ("only", "status_bar", "status_bar_only"):
        return "status_bar"

    if isinstance(raw_inline, bool) or isinstance(raw_status_bar, bool):
        show_inline = raw_inline if isinstance(raw_inline, bool) else True
        show_sb = raw_status_bar if isinstance(raw_status_bar, bool) else False
        if show_inline and show_sb:
            return "both"
        if show_sb:
            return "status_bar"
        if show_inline:
            return "inline"
        return "none"

    return "inline"


@dataclass(frozen=True)
class PluginConfig:
    enabled: bool = True
    display_mode: str = "inline"
    inline_format: str = "{author}, {time} ({short_hash})"
    status_bar_format: str = ""
    uncommitted_text: str = "You, Uncommitted"
    time_format: str = "absolute"
    auto_absolute_after_days: int = 30
    date_format: str = "%Y-%m-%d %H:%M:%S"
    detail_date_format: str = "%Y-%m-%d %H:%M:%S"
    max_summary_length: int = 60
    debounce_ms: int = 180
    show_popup_on_hover: bool = True
    git_executable: str = "git"
    git_blame_args: Tuple[str, ...] = ()
    git_timeout_seconds: float = 3.0
    git_detail_timeout_seconds: float = 5.0
    max_dirty_buffer_bytes: int = 2 * 1024 * 1024
    max_diff_bytes: int = 2 * 1024 * 1024
    max_expand_all_files: int = 50
    max_popup_files: int = 6
    max_popup_body_lines: int = 5
    hide_when_selecting: bool = False
    prevent_wrap: bool = True
    phantom_style: PhantomStyle = field(default_factory=PhantomStyle)
    popup_max_width: int = 680
    popup_max_height: int = 560
    excluded_syntaxes: Tuple[str, ...] = ("Diff",)
    debug: bool = False

    @property
    def show_inline(self) -> bool:
        return self.display_mode in ("inline", "both")

    @property
    def show_in_status_bar(self) -> bool:
        return self.display_mode in ("status_bar", "both")

    @classmethod
    def from_getter(cls, getter: Callable[[str, Any], Any]) -> PluginConfig:
        time_format = _as_str(getter("time_format", "absolute"), "absolute").lower()
        if time_format not in ("absolute", "relative", "auto"):
            time_format = "absolute"

        return cls(
            enabled=_as_bool(getter("enabled", True), True),
            display_mode=_resolve_display_mode(getter),
            inline_format=_as_str(
                getter("inline_format", "{author}, {time} ({short_hash})"),
                "{author}, {time} ({short_hash})",
            ),
            status_bar_format=_as_str(getter("status_bar_format", ""), ""),
            uncommitted_text=_as_str(getter("uncommitted_text", "You, Uncommitted"), "You, Uncommitted"),
            time_format=time_format,
            auto_absolute_after_days=_as_int(getter("auto_absolute_after_days", 30), 30, 1, 3650),
            date_format=_as_str(
                getter("date_format", "%Y-%m-%d %H:%M:%S"),
                "%Y-%m-%d %H:%M:%S",
            ) or "%Y-%m-%d %H:%M:%S",
            detail_date_format=_as_str(
                getter("detail_date_format", "%Y-%m-%d %H:%M:%S"),
                "%Y-%m-%d %H:%M:%S",
            ) or "%Y-%m-%d %H:%M:%S",
            max_summary_length=_as_int(getter("max_summary_length", 60), 60, 10, 500),
            debounce_ms=_as_int(getter("debounce_ms", 180), 180, 0, 5000),
            show_popup_on_hover=_as_bool(getter("show_popup_on_hover", True), True),
            git_executable=_as_str(getter("git_executable", "git"), "git").strip() or "git",
            git_blame_args=_as_str_tuple(getter("git_blame_args", []), ()),
            git_timeout_seconds=_as_float(getter("git_timeout_seconds", 3.0), 3.0, 0.5, 30.0),
            git_detail_timeout_seconds=_as_float(
                getter("git_detail_timeout_seconds", 5.0),
                5.0,
                0.5,
                60.0,
            ),
            max_dirty_buffer_bytes=_as_int(
                getter("max_dirty_buffer_bytes", 2 * 1024 * 1024),
                2 * 1024 * 1024,
                1024,
                50 * 1024 * 1024,
            ),
            max_diff_bytes=_as_int(
                getter("max_diff_bytes", 2 * 1024 * 1024),
                2 * 1024 * 1024,
                4096,
                50 * 1024 * 1024,
            ),
            max_expand_all_files=_as_int(getter("max_expand_all_files", 50), 50, 1, 500),
            max_popup_files=_as_int(getter("max_popup_files", 6), 6, 1, 50),
            max_popup_body_lines=_as_int(getter("max_popup_body_lines", 5), 5, 0, 30),
            hide_when_selecting=_as_bool(getter("hide_when_selecting", False), False),
            prevent_wrap=_as_bool(getter("prevent_wrap", True), True),
            phantom_style=PhantomStyle.from_dict(getter("phantom_style", {})),
            popup_max_width=_as_int(getter("popup_max_width", 680), 680, 240, 1600),
            popup_max_height=_as_int(getter("popup_max_height", 560), 560, 160, 1200),
            excluded_syntaxes=_as_str_tuple(getter("excluded_syntaxes", ["Diff"]), ("Diff",)),
            debug=_as_bool(getter("debug", False), False),
        )

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> PluginConfig:
        return cls.from_getter(data.get)
