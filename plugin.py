"""Sublime Text 4 plugin entry point for InlineGitBlame."""

from __future__ import annotations

import importlib
import json
import os
import sys
import threading
import time
import traceback
import unicodedata
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Callable, Dict, Optional, Tuple

import sublime
import sublime_plugin

_CORE_SUBMODULES = (
    ".core.models",
    ".core.cache",
    ".core.config",
    ".core.formatter",
    ".core.renderer",
    ".core.commit_view",
    ".core.git_client",
)
if __package__:
    for _sub in _CORE_SUBMODULES:
        _full = __package__ + _sub
        if _full in sys.modules:
            importlib.reload(sys.modules[_full])

from .core.commit_view import (
    CommitViewSession,
    build_commit_document,
    render_file_action_phantom,
    render_toolbar_phantom,
)
from .core.config import PhantomStyle, PluginConfig, normalize_display_mode
from .core.formatter import (
    fit_inline_text_to_width,
    format_inline_text,
    format_status_bar_text,
)
from .core.git_client import CancelToken, GitClient
from .core.models import BlameInfo, CommitDetail, DiffResult
from .core.renderer import render_commit_popup, render_inline_phantom

SETTINGS_FILE = "InlineGitBlame.sublime-settings"
PREFS_FILE = "Preferences.sublime-settings"
SETTINGS_CHANGE_KEY = "inline_git_blame_reload"
PREFS_CHANGE_KEY = "inline_git_blame_prefs_reload"
PHANTOM_KEY = "inline_git_blame_phantom"
COMMIT_PHANTOM_KEY = "inline_git_blame_commit_actions"
# Prefixed with "zz_" so Sublime Text places blame at the rightmost end of the plugin status bar zone,
# keeping shorter indicators (e.g. Vim mode, LSP) stable on the left.
STATUS_KEY = "zz_inline_git_blame"
DIFF_VIEW_SETTING_KEY = "inline_git_blame_diff_key"
COMMIT_VIEW_SETTING_KEY = "inline_git_blame_commit_view"
DIFF_SYNTAX = "Packages/InlineGitBlame/InlineGitBlame.sublime-syntax"
DISPLAY_MODE_OPTIONS = (
    ("inline", "Inline", "Inline ghost text at the end of the active line"),
    ("status_bar", "Status Bar Only", "Status bar indicator without inline ghost text"),
    ("both", "Inline + Status Bar", "Show both inline ghost text and status bar indicator"),
    ("none", "None (On-Demand)", "Hide automatic annotations; trigger popups via commands"),
)
_DISPLAY_MODE_LABELS = {key: label for key, label, _ in DISPLAY_MODE_OPTIONS}


class _ViewState:
    __slots__ = (
        "phantom_set",
        "has_inline_phantom",
        "seq",
        "last_key",
        "last_eof_conflict",
        "active_cancel",
        "current_blame",
        "current_repo_root",
        "current_rel_path",
        "current_detail",
        "current_detail_error",
        "disabled_override",
        "popup_seq",
    )

    def __init__(self) -> None:
        self.phantom_set: Optional[sublime.PhantomSet] = None
        self.has_inline_phantom: bool = False
        self.seq: int = 0
        self.last_key: Optional[Tuple[str, int, int]] = None
        self.last_eof_conflict: bool = False
        self.active_cancel: Optional[CancelToken] = None
        self.current_blame: Optional[BlameInfo] = None
        self.current_repo_root: Optional[str] = None
        self.current_rel_path: Optional[str] = None
        self.current_detail: Optional[CommitDetail] = None
        self.current_detail_error: Optional[str] = None
        self.disabled_override: Optional[bool] = None
        self.popup_seq: int = 0


def _relative_posix_path(file_path: str, repo_root: str) -> Optional[str]:
    try:
        rel = os.path.relpath(os.path.realpath(file_path), repo_root).replace("\\", "/")
    except ValueError:
        return None
    if rel.startswith(".."):
        return None
    return rel


class BlameController:
    """Coordinates editor events, background git execution, phantoms, popups, and diff views."""

    def __init__(self, git_client: Optional[GitClient] = None) -> None:
        self._lock = threading.RLock()
        self._views: Dict[int, _ViewState] = {}
        self._commit_views: Dict[int, CommitViewSession] = {}
        self._commit_phantoms: Dict[int, sublime.PhantomSet] = {}
        self._config = PluginConfig()
        self._git = git_client or GitClient(self._config.git_executable)
        self._executor = ThreadPoolExecutor(max_workers=2, thread_name_prefix="igb")
        self._global_enabled_override: Optional[bool] = None
        self._shutting_down = False
        self._settings: Optional[sublime.Settings] = None
        self._prefs: Optional[sublime.Settings] = None
        self._last_font_sig: Tuple[Any, Any] = (None, None)

    @property
    def config(self) -> PluginConfig:
        return self._config

    @property
    def git(self) -> GitClient:
        return self._git

    def _log(self, msg: str) -> None:
        if self._config.debug:
            print(f"[InlineGitBlame] {msg}")

    def start(self) -> None:
        self._settings = sublime.load_settings(SETTINGS_FILE)
        self._settings.clear_on_change(SETTINGS_CHANGE_KEY)
        self._settings.add_on_change(SETTINGS_CHANGE_KEY, self.reload_settings)

        self._prefs = sublime.load_settings(PREFS_FILE)
        self._last_font_sig = (
            self._prefs.get("font_face"),
            self._prefs.get("font_size"),
        )
        self._prefs.clear_on_change(PREFS_CHANGE_KEY)
        self._prefs.add_on_change(PREFS_CHANGE_KEY, self._on_prefs_changed)

        self.reload_settings()

        window = sublime.active_window()
        if window:
            view = window.active_view()
            if view:
                self.schedule_blame(view, force=True)

    def shutdown(self, wait: bool = False) -> None:
        with self._lock:
            self._shutting_down = True
            for state in self._views.values():
                if state.active_cancel:
                    state.active_cancel.cancel()
                if state.phantom_set is not None:
                    try:
                        state.phantom_set.update([])
                    except Exception:
                        pass
            self._views.clear()
            for ps in self._commit_phantoms.values():
                try:
                    ps.update([])
                except Exception:
                    pass
            self._commit_phantoms.clear()
            self._commit_views.clear()

        for window in sublime.windows():
            for view in window.views():
                try:
                    view.erase_status(STATUS_KEY)
                except Exception:
                    pass

        if self._settings is not None:
            try:
                self._settings.clear_on_change(SETTINGS_CHANGE_KEY)
            except Exception:
                pass
            self._settings = None

        if self._prefs is not None:
            try:
                self._prefs.clear_on_change(PREFS_CHANGE_KEY)
            except Exception:
                pass
            self._prefs = None

        try:
            self._executor.shutdown(wait=wait)
        except Exception:
            pass

    def _on_prefs_changed(self) -> None:
        if self._shutting_down or self._prefs is None:
            return
        new_sig = (self._prefs.get("font_face"), self._prefs.get("font_size"))
        if new_sig != self._last_font_sig:
            self._last_font_sig = new_sig
            self.refresh_all_active_views()

    def _resolve_font_face(self, view: sublime.View) -> str:
        face = view.settings().get("font_face")
        if not face and self._prefs is not None:
            face = self._prefs.get("font_face")
        return face.strip() if isinstance(face, str) else ""

    def reload_settings(self) -> None:
        if self._settings is None:
            self._settings = sublime.load_settings(SETTINGS_FILE)
        new_cfg = PluginConfig.from_getter(self._settings.get)
        with self._lock:
            prev_enabled = self._config.enabled
            self._config = new_cfg
            if new_cfg.enabled != prev_enabled:
                self._global_enabled_override = None
            self._git.update_executable(new_cfg.git_executable)

        self._log(
            f"Settings reloaded (enabled={new_cfg.enabled}, "
            f"display_mode={new_cfg.display_mode!r}, "
            f"format={new_cfg.inline_format!r})"
        )
        self.refresh_all_active_views()

    def _get_state(self, view: sublime.View) -> _ViewState:
        vid = view.id()
        with self._lock:
            state = self._views.get(vid)
            if state is None:
                state = _ViewState()
                self._views[vid] = state
            return state

    def on_view_closed(self, view: sublime.View) -> None:
        vid = view.id()
        with self._lock:
            state = self._views.pop(vid, None)
            self._commit_views.pop(vid, None)
            self._commit_phantoms.pop(vid, None)
        if state and state.active_cancel:
            state.active_cancel.cancel()

    def is_enabled_for_view(self, view: sublime.View) -> bool:
        state = self._get_state(view)
        if state.disabled_override is not None:
            return state.disabled_override
        if self._global_enabled_override is not None:
            return self._global_enabled_override
        return self._config.enabled

    def set_display_mode(self, mode: str) -> bool:
        canonical = normalize_display_mode(mode)
        if canonical is None:
            sublime.status_message(f"InlineGitBlame: Invalid display_mode {mode!r}")
            return False

        if self._settings is None:
            self._settings = sublime.load_settings(SETTINGS_FILE)

        self._settings.set("display_mode", canonical)
        if hasattr(self._settings, "erase"):
            self._settings.erase("show_inline")
            self._settings.erase("show_in_status_bar")
        if hasattr(sublime, "save_settings"):
            sublime.save_settings(SETTINGS_FILE)

        self.reload_settings()
        label = _DISPLAY_MODE_LABELS.get(canonical, canonical)
        sublime.status_message(f"InlineGitBlame: Display mode set to {label}")
        return True

    def toggle_global(self) -> bool:
        current = (
            self._global_enabled_override
            if self._global_enabled_override is not None
            else self._config.enabled
        )
        new_state = not current
        self._global_enabled_override = None if new_state == self._config.enabled else new_state
        with self._lock:
            for st in self._views.values():
                st.disabled_override = None

        if not new_state:
            self.clear_all_phantoms()
        else:
            self.refresh_all_active_views()

        state_label = "Enabled" if new_state else "Disabled"
        sublime.status_message(f"InlineGitBlame: {state_label}")
        return new_state

    def toggle_view(self, view: sublime.View) -> bool:
        new_state = not self.is_enabled_for_view(view)
        state = self._get_state(view)
        with self._lock:
            state.disabled_override = new_state
        if not new_state:
            self.clear_view(view)
        else:
            self.schedule_blame(view, force=True)

        state_label = "Enabled" if new_state else "Disabled"
        sublime.status_message(f"InlineGitBlame (current view): {state_label}")
        return new_state

    def _has_automatic_display(self) -> bool:
        return self._config.show_inline or self._config.show_in_status_bar

    def refresh_all_active_views(self) -> None:
        seen_ids = set()
        for window in sublime.windows():
            views = []
            if hasattr(window, "num_groups") and hasattr(window, "active_view_in_group"):
                for group in range(window.num_groups()):
                    group_view = window.active_view_in_group(group)
                    if group_view is not None:
                        views.append(group_view)
            active = window.active_view()
            if active is not None:
                views.append(active)

            for view in views:
                vid = view.id()
                if vid in seen_ids:
                    continue
                seen_ids.add(vid)
                if self.is_enabled_for_view(view) and self._has_automatic_display():
                    self.schedule_blame(view, force=True)
                else:
                    self.clear_view(view)

    def clear_all_phantoms(self) -> None:
        phantom_sets = []
        with self._lock:
            for state in self._views.values():
                state.seq += 1
                state.last_key = None
                state.last_eof_conflict = False
                state.has_inline_phantom = False
                if state.active_cancel:
                    state.active_cancel.cancel()
                    state.active_cancel = None
                if state.phantom_set is not None:
                    phantom_sets.append(state.phantom_set)
        for ps in phantom_sets:
            try:
                ps.update([])
            except Exception:
                pass

        for window in sublime.windows():
            for view in window.views():
                try:
                    view.erase_status(STATUS_KEY)
                except Exception:
                    pass

    def clear_view(self, view: sublime.View) -> None:
        if not view or not view.is_valid():
            return
        state = self._get_state(view)
        with self._lock:
            state.seq += 1
            state.last_key = None
            state.last_eof_conflict = False
            state.has_inline_phantom = False
            if state.active_cancel:
                state.active_cancel.cancel()
                state.active_cancel = None
            ps = state.phantom_set
        if ps is not None:
            try:
                ps.update([])
            except Exception:
                pass
        try:
            view.erase_status(STATUS_KEY)
        except Exception:
            pass

    def is_eligible_view(self, view: Optional[sublime.View]) -> bool:
        if view is None or not view.is_valid():
            return False
        if view.is_scratch():
            return False
        if view.settings().get("is_widget"):
            return False
        if hasattr(view, "element") and view.element() is not None:
            return False

        file_path = view.file_name()
        if not file_path or not os.path.isfile(file_path):
            return False

        if view.size() == 0:
            return False

        if self._config.excluded_syntaxes:
            syntax_name = ""
            if hasattr(view, "syntax"):
                syn = view.syntax()
                if syn is not None and hasattr(syn, "name"):
                    syntax_name = syn.name
            if not syntax_name:
                syn_path = str(view.settings().get("syntax", ""))
                syntax_name = os.path.splitext(os.path.basename(syn_path))[0]
            if syntax_name in self._config.excluded_syntaxes:
                return False

        return True

    def _is_vim_normal_mode(self, view: sublime.View) -> bool:
        return bool(view.settings().get("command_mode"))

    def _get_single_cursor_line(self, view: sublime.View) -> Optional[int]:
        sel = view.sel()
        if len(sel) != 1:
            return None
        region = sel[0]
        is_vim_normal = self._is_vim_normal_mode(view)
        is_vim_caret = is_vim_normal and abs(region.b - region.a) <= 1
        if self._config.hide_when_selecting and not region.empty() and not is_vim_caret:
            return None
        pt = region.begin() if is_vim_caret else region.b
        row, _ = view.rowcol(pt)
        return row + 1

    def _get_line_region(self, view: sublime.View, line_no: int) -> Optional[sublime.Region]:
        max_row, _ = view.rowcol(view.size())
        if line_no - 1 > max_row:
            return None
        pt = view.text_point(line_no - 1, 0)
        return view.line(pt)

    def _is_blank_line(self, view: sublime.View, line_region: sublime.Region) -> bool:
        # Sublime Text shifts the caret after a LAYOUT_INLINE phantom on empty lines
        # (`line_start == line_end`), and whitespace-only newly opened lines (e.g. Vim `o`/`O`)
        # should not display inline ghost text.
        if line_region.empty():
            return True
        return not view.substr(line_region).strip()

    def _has_eof_caret_conflict(self, view: sublime.View, line_region: sublime.Region) -> bool:
        # Sublime Text shifts/stretches a caret touching `view.size()` past a LAYOUT_INLINE phantom
        # on the final line when the file has no trailing newline (sublimehq/sublime_text#2871).
        line_end = line_region.end()
        if line_end != view.size():
            return False
        sel = view.sel()
        if len(sel) != 1:
            return False
        region = sel[0]
        return region.a == line_end or region.b == line_end

    def clear_inline_phantom_immediately(self, view: sublime.View) -> None:
        """Synchronously clear a visible inline phantom on edit so typed text never lands after it."""
        if self._shutting_down or not view or not view.is_valid():
            return
        with self._lock:
            state = self._views.get(view.id())
            if state is None or not state.has_inline_phantom:
                return
            state.has_inline_phantom = False
            state.last_key = None
            state.last_eof_conflict = False
            state.seq += 1
            if state.active_cancel:
                state.active_cancel.cancel()
                state.active_cancel = None
            ps = state.phantom_set
        if ps is not None:
            try:
                ps.update([])
            except Exception:
                pass

    def on_selection_modified(self, view: sublime.View) -> None:
        self.schedule_blame(view, force=False)

    def on_modified(self, view: sublime.View) -> None:
        self.schedule_blame(view, force=False)

    def on_hover(self, view: sublime.View, point: int, hover_zone: int) -> None:
        if self._shutting_down or not self._config.show_popup_on_hover or not self._config.show_inline:
            return
        if hover_zone not in (sublime.HOVER_MARGIN, sublime.HOVER_TEXT):
            return
        if not self.is_enabled_for_view(view) or not self.is_eligible_view(view):
            return
        if view.is_popup_visible():
            return

        state = self._get_state(view)
        with self._lock:
            has_phantom = state.has_inline_phantom
        if not has_phantom:
            return

        active_line = self._get_single_cursor_line(view)
        if active_line is None:
            return

        hover_row, _ = view.rowcol(point)
        if hover_row + 1 != active_line:
            return

        line_end = view.line(point).end()
        # HOVER_MARGIN fires to the right of the line (where the inline phantom sits).
        # For HOVER_TEXT, only trigger at `line_end` so we never hijack LSP symbol hovers.
        if hover_zone == sublime.HOVER_TEXT and point != line_end:
            return

        self.show_commit_popup(view, location=line_end, trigger="hover")

    def schedule_blame(self, view: sublime.View, *, force: bool = False) -> None:
        if self._shutting_down:
            return

        if (
            not self.is_enabled_for_view(view)
            or not self._has_automatic_display()
            or not self.is_eligible_view(view)
        ):
            self.clear_view(view)
            return

        line_no = self._get_single_cursor_line(view)
        if line_no is None:
            self.clear_view(view)
            return

        line_region = self._get_line_region(view, line_no)
        if line_region is None:
            self.clear_view(view)
            return

        is_blank = self._is_blank_line(view, line_region)
        if is_blank and not self._config.show_in_status_bar:
            self.clear_view(view)
            return

        eof_conflict = (
            not is_blank
            and self._config.show_inline
            and self._has_eof_caret_conflict(view, line_region)
        )

        file_path = view.file_name()
        if not file_path:
            return
        change_count = view.change_count()
        key = (file_path, change_count, line_no)

        state = self._get_state(view)
        with self._lock:
            if not force and state.last_key == key and state.last_eof_conflict == eof_conflict:
                return
            state.last_key = key
            state.last_eof_conflict = eof_conflict
            state.seq += 1
            state.has_inline_phantom = False
            seq = state.seq
            if state.active_cancel:
                state.active_cancel.cancel()
                state.active_cancel = None
            ps = state.phantom_set

        if ps is not None:
            try:
                ps.update([])
            except Exception:
                pass
        try:
            view.erase_status(STATUS_KEY)
        except Exception:
            pass

        delay_ms = 0 if force else self._config.debounce_ms
        sublime.set_timeout_async(
            lambda: self._dispatch_blame(view, file_path, line_no, change_count, seq),
            delay_ms,
        )

    def _dispatch_blame(
        self,
        view: sublime.View,
        file_path: str,
        line_no: int,
        change_count: int,
        seq: int,
    ) -> None:
        if self._shutting_down or not view.is_valid():
            return

        state = self._get_state(view)
        with self._lock:
            if state.seq != seq:
                return
            cancel_token = CancelToken()
            state.active_cancel = cancel_token
            cfg = self._config

        dirty_content: Optional[bytes] = None
        if view.is_dirty():
            if view.size() > cfg.max_dirty_buffer_bytes:
                self._log("Skipping dirty blame: buffer size exceeds limit")
                return
            dirty_content = view.substr(sublime.Region(0, view.size())).encode("utf-8")

        try:
            self._executor.submit(
                self._worker_blame,
                view,
                file_path,
                line_no,
                change_count,
                seq,
                dirty_content,
                cfg,
                cancel_token,
            )
        except RuntimeError:
            pass

    def _worker_blame(
        self,
        view: sublime.View,
        file_path: str,
        line_no: int,
        change_count: int,
        seq: int,
        dirty_content: Optional[bytes],
        cfg: PluginConfig,
        cancel_token: CancelToken,
    ) -> None:
        if self._shutting_down or cancel_token.is_cancelled:
            return
        try:
            repo = self._git.find_repo(file_path, timeout=min(cfg.git_timeout_seconds, 2.0))
            if not repo or cancel_token.is_cancelled:
                return
            repo_root, _ = repo
            rel_path = _relative_posix_path(file_path, repo_root)
            if not rel_path:
                return

            blame = self._git.blame_line(
                file_path,
                line_no,
                change_count=change_count,
                dirty_content=dirty_content,
                blame_args=cfg.git_blame_args,
                timeout=cfg.git_timeout_seconds,
                cancel_token=cancel_token,
            )
        except Exception as exc:
            self._log(f"blame failed: {exc}")
            return

        if self._shutting_down or cancel_token.is_cancelled or blame is None:
            return

        sublime.set_timeout(
            lambda: self._apply_blame_result(
                view, file_path, line_no, change_count, seq, blame, repo_root, rel_path
            ),
            0,
        )

    def _compute_available_width(
        self,
        view: sublime.View,
        line_start: int,
        line_end: int,
    ) -> Optional[float]:
        """Return available horizontal DIPs on the current line before word-wrap, or None if not wrapped."""
        if not self._config.prevent_wrap:
            return None
        if not (
            hasattr(view, "viewport_extent")
            and hasattr(view, "text_to_layout")
            and hasattr(view, "em_width")
        ):
            return None

        word_wrap = view.settings().get("word_wrap")
        if word_wrap is False or str(word_wrap).lower() == "false":
            return None
        if str(word_wrap).lower() == "auto":
            if hasattr(view, "match_selector") and view.match_selector(0, "source"):
                return None

        em = float(view.em_width() or 0.0)
        if em <= 0.0:
            return None

        viewport_w = float(view.viewport_extent()[0])
        if viewport_w <= 0.0:
            return None

        wrap_width = view.settings().get("wrap_width", 0)
        if isinstance(wrap_width, (int, float)) and wrap_width > 0:
            wrap_limit_x = min(viewport_w, float(wrap_width) * em)
        else:
            wrap_limit_x = viewport_w

        # Measure right edge of code text using `line_end - 1` so any existing phantom at `line_end` is excluded.
        if line_end > line_start:
            last_ch = view.substr(sublime.Region(line_end - 1, line_end))
            last_w = 2.0 * em if (last_ch and unicodedata.east_asian_width(last_ch) in ("W", "F")) else em
            code_end_x = float(view.text_to_layout(line_end - 1)[0]) + last_w
        else:
            code_end_x = float(view.text_to_layout(line_start)[0])

        safety_px = max(16.0, 2.0 * em)
        return wrap_limit_x - code_end_x - safety_px

    def _apply_blame_result(
        self,
        view: sublime.View,
        file_path: str,
        line_no: int,
        change_count: int,
        seq: int,
        blame: BlameInfo,
        repo_root: str,
        rel_path: str,
    ) -> None:
        if self._shutting_down or not view.is_valid():
            return
        if not self.is_enabled_for_view(view):
            return

        state = self._get_state(view)
        with self._lock:
            if state.seq != seq:
                return
            if view.file_name() != file_path or view.change_count() != change_count:
                return
            current_line = self._get_single_cursor_line(view)
            if current_line != line_no:
                return

            state.current_blame = blame
            state.current_repo_root = repo_root
            state.current_rel_path = rel_path
            state.current_detail = None
            state.current_detail_error = None

            cfg = self._config
            if cfg.show_inline and state.phantom_set is None:
                state.phantom_set = sublime.PhantomSet(view, PHANTOM_KEY)
            ps = state.phantom_set

        status_text = format_status_bar_text(blame, cfg)

        if not cfg.show_inline:
            with self._lock:
                state.has_inline_phantom = False
            if ps is not None:
                try:
                    ps.update([])
                except Exception:
                    pass
            if cfg.show_in_status_bar:
                try:
                    view.set_status(STATUS_KEY, status_text)
                except Exception:
                    pass
            else:
                try:
                    view.erase_status(STATUS_KEY)
                except Exception:
                    pass
            return

        assert ps is not None

        line_region = self._get_line_region(view, line_no)
        if line_region is None:
            return

        if self._is_blank_line(view, line_region):
            with self._lock:
                state.has_inline_phantom = False
            ps.update([])
            if cfg.show_in_status_bar:
                try:
                    view.set_status(STATUS_KEY, status_text)
                except Exception:
                    pass
            else:
                try:
                    view.erase_status(STATUS_KEY)
                except Exception:
                    pass
            return

        if self._has_eof_caret_conflict(view, line_region):
            with self._lock:
                state.has_inline_phantom = False
            ps.update([])
            try:
                view.set_status(STATUS_KEY, status_text)
            except Exception:
                pass
            return

        line_start = line_region.begin()
        line_end = line_region.end()

        font_face = self._resolve_font_face(view)
        full_text = format_inline_text(blame, cfg)
        render_text: Optional[str] = full_text
        effective_style = cfg.phantom_style

        avail_px = self._compute_available_width(view, line_start, line_end)
        if avail_px is not None:
            em = float(view.em_width() or 0.0)
            fallback_hash = None if blame.is_uncommitted else blame.short_hash
            render_text, eff_padding = fit_inline_text_to_width(
                full_text,
                avail_px=avail_px,
                em_width=em,
                padding_left=cfg.phantom_style.padding_left,
                fallback_short_hash=fallback_hash,
            )
            if eff_padding != cfg.phantom_style.padding_left:
                effective_style = PhantomStyle(
                    opacity=cfg.phantom_style.opacity,
                    italic=cfg.phantom_style.italic,
                    padding_left=eff_padding,
                    font_size=cfg.phantom_style.font_size,
                    prefix=cfg.phantom_style.prefix,
                )

        if render_text is None:
            with self._lock:
                state.has_inline_phantom = False
            ps.update([])
            try:
                view.set_status(STATUS_KEY, status_text)
            except Exception:
                pass
            return

        if cfg.show_in_status_bar:
            try:
                view.set_status(STATUS_KEY, status_text)
            except Exception:
                pass
        else:
            try:
                view.erase_status(STATUS_KEY)
            except Exception:
                pass

        content = render_inline_phantom(
            render_text,
            effective_style,
            clickable=True,
            font_face=font_face,
        )
        phantom = sublime.Phantom(
            sublime.Region(line_end, line_end),
            content,
            sublime.LAYOUT_INLINE,
            on_navigate=lambda href: self._on_phantom_navigate(view, line_end, href),
        )
        ps.update([phantom])
        with self._lock:
            state.has_inline_phantom = True

    def _on_phantom_navigate(self, view: sublime.View, location: int, href: str) -> None:
        if href == "action:show_detail":
            self.show_commit_popup(view, location=location, trigger="click")

    def _resolve_current_blame_async(
        self,
        view: sublime.View,
        callback: Callable[[BlameInfo, str, str], None],
    ) -> None:
        """Return cached current-line blame immediately or fetch it on-demand."""
        if not self.is_eligible_view(view):
            sublime.status_message("InlineGitBlame: Current file is not eligible for Git blame.")
            return

        line_no = self._get_single_cursor_line(view)
        if line_no is None:
            sel = view.sel()
            if not sel:
                return
            row, _ = view.rowcol(sel[0].begin())
            line_no = row + 1

        file_path = view.file_name()
        if not file_path:
            return
        change_count = view.change_count()

        state = self._get_state(view)
        with self._lock:
            if (
                state.current_blame is not None
                and state.current_repo_root is not None
                and state.current_rel_path is not None
                and state.last_key == (file_path, change_count, line_no)
            ):
                callback(state.current_blame, state.current_repo_root, state.current_rel_path)
                return
            cfg = self._config

        dirty_content: Optional[bytes] = None
        if view.is_dirty() and view.size() <= cfg.max_dirty_buffer_bytes:
            dirty_content = view.substr(sublime.Region(0, view.size())).encode("utf-8")

        def _fetch() -> None:
            try:
                repo = self._git.find_repo(file_path, timeout=min(cfg.git_timeout_seconds, 2.0))
                if not repo:
                    sublime.set_timeout(
                        lambda: sublime.status_message("InlineGitBlame: File is not in a Git repository."),
                        0,
                    )
                    return
                repo_root, _ = repo
                rel_path = _relative_posix_path(file_path, repo_root)
                if not rel_path:
                    return
                blame = self._git.blame_line(
                    file_path,
                    line_no,
                    change_count=change_count,
                    dirty_content=dirty_content,
                    blame_args=cfg.git_blame_args,
                    timeout=cfg.git_timeout_seconds,
                )
            except Exception as exc:
                err_text = f"InlineGitBlame: {exc}"
                sublime.set_timeout(
                    lambda: sublime.status_message(err_text),
                    0,
                )
                return

            if blame is None:
                sublime.set_timeout(
                    lambda: sublime.status_message("InlineGitBlame: No blame information for this line."),
                    0,
                )
                return

            def _finish() -> None:
                if not view.is_valid():
                    return
                with self._lock:
                    state.current_blame = blame
                    state.current_repo_root = repo_root
                    state.current_rel_path = rel_path
                    state.last_key = (file_path, change_count, line_no)
                callback(blame, repo_root, rel_path)

            sublime.set_timeout(_finish, 0)

        try:
            self._executor.submit(_fetch)
        except RuntimeError:
            pass

    def show_commit_popup(
        self,
        view: sublime.View,
        location: int = -1,
        trigger: str = "command",
    ) -> None:
        def _open(blame: BlameInfo, repo_root: str, rel_path: str) -> None:
            if not view.is_valid():
                return
            state = self._get_state(view)
            with self._lock:
                state.popup_seq += 1
                pseq = state.popup_seq
                cfg = self._config
                detail = (
                    state.current_detail
                    if state.current_detail and state.current_detail.commit_hash == blame.commit_hash
                    else None
                )
                state.current_detail_error = None

            popup_loc = location
            if popup_loc < 0:
                sel = view.sel()
                popup_loc = sel[0].b if sel else 0

            font_face = self._resolve_font_face(view)
            highlight_rel = blame.filename or rel_path
            popup_flags = sublime.COOPERATE_WITH_AUTO_COMPLETE
            if trigger == "hover":
                popup_flags |= sublime.HIDE_ON_MOUSE_MOVE_AWAY

            if blame.is_uncommitted:
                html_content = render_commit_popup(blame, None, cfg, font_face=font_face)
                view.show_popup(
                    html_content,
                    flags=popup_flags,
                    location=popup_loc,
                    max_width=cfg.popup_max_width,
                    max_height=cfg.popup_max_height,
                    on_navigate=lambda href: self._on_popup_navigate(
                        view, blame, None, repo_root, rel_path, font_face, href
                    ),
                )
                return

            html_content = render_commit_popup(
                blame,
                detail,
                cfg,
                loading=(detail is None),
                current_file_rel=highlight_rel,
                font_face=font_face,
            )
            view.show_popup(
                html_content,
                flags=popup_flags,
                location=popup_loc,
                max_width=cfg.popup_max_width,
                max_height=cfg.popup_max_height,
                on_navigate=lambda href: self._on_popup_navigate(
                    view, blame, detail, repo_root, rel_path, font_face, href
                ),
            )

            if detail is not None:
                return

            def _fetch_detail() -> None:
                err_msg: Optional[str] = None
                fetched: Optional[CommitDetail] = None
                try:
                    fetched = self._git.get_commit_detail(
                        repo_root,
                        blame.commit_hash,
                        timeout=cfg.git_detail_timeout_seconds,
                    )
                except Exception as exc:
                    err_msg = str(exc)

                def _update() -> None:
                    if self._shutting_down or not view.is_valid():
                        return
                    with self._lock:
                        if state.popup_seq != pseq:
                            return
                        if fetched is not None:
                            state.current_detail = fetched
                            state.current_detail_error = None
                        else:
                            state.current_detail_error = err_msg
                    if not view.is_popup_visible():
                        return
                    updated_html = render_commit_popup(
                        blame,
                        fetched,
                        cfg,
                        loading=False,
                        error=err_msg,
                        current_file_rel=highlight_rel,
                        font_face=font_face,
                    )
                    view.update_popup(updated_html)

                sublime.set_timeout(_update, 0)

            try:
                self._executor.submit(_fetch_detail)
            except RuntimeError:
                pass

        self._resolve_current_blame_async(view, _open)

    def _on_popup_navigate(
        self,
        view: sublime.View,
        blame: BlameInfo,
        detail: Optional[CommitDetail],
        repo_root: str,
        rel_path: str,
        font_face: str,
        href: str,
    ) -> None:
        state = self._get_state(view)
        with self._lock:
            cached_detail = (
                state.current_detail
                if state.current_detail and state.current_detail.commit_hash == blame.commit_hash
                else None
            )
            detail_error = state.current_detail_error
            cfg = self._config
        active_detail = cached_detail or detail
        highlight_rel = blame.filename or rel_path

        if href == "action:copy_hash":
            sublime.set_clipboard(blame.commit_hash)
            sublime.status_message(f"InlineGitBlame: Copied {blame.commit_hash}")
            if view.is_popup_visible():
                view.update_popup(
                    render_commit_popup(
                        blame,
                        active_detail,
                        cfg,
                        loading=(active_detail is None and detail_error is None),
                        error=detail_error,
                        copied_label="Copied full hash",
                        current_file_rel=highlight_rel,
                        font_face=font_face,
                    )
                )
            return

        if href == "action:copy_short_hash":
            sublime.set_clipboard(blame.short_hash)
            sublime.status_message(f"InlineGitBlame: Copied {blame.short_hash}")
            if view.is_popup_visible():
                view.update_popup(
                    render_commit_popup(
                        blame,
                        active_detail,
                        cfg,
                        loading=(active_detail is None and detail_error is None),
                        error=detail_error,
                        copied_label=f"Copied {blame.short_hash}",
                        current_file_rel=highlight_rel,
                        font_face=font_face,
                    )
                )
            return

        if href == "action:commit_diff":
            view.hide_popup()
            self.open_commit_diff(view, repo_root, blame.commit_hash, rel_path=None)
            return

        if href == "action:file_diff":
            view.hide_popup()
            target_path = blame.filename or rel_path
            self.open_commit_diff(view, repo_root, blame.commit_hash, rel_path=target_path)
            return

        if href.startswith("action:file_diff_idx:"):
            view.hide_popup()
            try:
                idx = int(href.split(":", 2)[2])
            except ValueError:
                return
            if active_detail and 0 <= idx < len(active_detail.files):
                ch = active_detail.files[idx]
                self.open_commit_diff(
                    view,
                    repo_root,
                    blame.commit_hash,
                    rel_path=ch.path,
                    old_path=ch.old_path,
                )
            return

        if href == "action:working_diff":
            view.hide_popup()
            self.open_working_diff(view, repo_root, rel_path)
            return

    def open_commit_diff_for_current_line(self, view: sublime.View, file_only: bool = False) -> None:
        def _open(blame: BlameInfo, repo_root: str, rel_path: str) -> None:
            if blame.is_uncommitted:
                self.open_working_diff(view, repo_root, rel_path)
            else:
                target_rel = (blame.filename or rel_path) if file_only else None
                self.open_commit_diff(view, repo_root, blame.commit_hash, rel_path=target_rel)

        self._resolve_current_blame_async(view, _open)

    def copy_commit_hash_for_current_line(self, view: sublime.View, short: bool = False) -> None:
        def _copy(blame: BlameInfo, _repo_root: str, _rel_path: str) -> None:
            if blame.is_uncommitted:
                sublime.status_message("InlineGitBlame: Line has uncommitted changes (no commit hash).")
                return
            val = blame.short_hash if short else blame.commit_hash
            sublime.set_clipboard(val)
            sublime.status_message(f"InlineGitBlame: Copied {val}")

        self._resolve_current_blame_async(view, _copy)

    def open_commit_diff(
        self,
        source_view: sublime.View,
        repo_root: str,
        commit_hash: str,
        *,
        rel_path: Optional[str] = None,
        old_path: Optional[str] = None,
    ) -> None:
        window = source_view.window() or sublime.active_window()
        if not window:
            return
        cfg = self._config

        if rel_path is None:
            self._open_collapsible_commit_view(window, repo_root, commit_hash)
            return

        diff_key = f"{repo_root}|{commit_hash}|{rel_path}"
        existing = self._find_diff_view(window, diff_key)
        if existing is not None:
            window.focus_view(existing)
            return

        sublime.status_message(f"InlineGitBlame: Loading diff for {commit_hash[:8]}...")

        def _worker() -> None:
            try:
                result = self._git.get_commit_diff(
                    repo_root,
                    commit_hash,
                    rel_path=rel_path,
                    old_path=old_path,
                    max_bytes=cfg.max_diff_bytes,
                    timeout=cfg.git_detail_timeout_seconds,
                )
            except Exception as exc:
                err_text = f"InlineGitBlame: {exc}"
                sublime.set_timeout(
                    lambda: sublime.status_message(err_text),
                    0,
                )
                return

            sublime.set_timeout(lambda: self._show_diff_view(window, diff_key, result), 0)

        try:
            self._executor.submit(_worker)
        except RuntimeError:
            pass

    def _open_collapsible_commit_view(
        self,
        window: sublime.Window,
        repo_root: str,
        commit_hash: str,
    ) -> None:
        cfg = self._config
        diff_key = f"{repo_root}|COMMIT|{commit_hash}"
        existing = self._find_diff_view(window, diff_key)
        if existing is not None and self._get_commit_session(existing) is not None:
            window.focus_view(existing)
            return

        sublime.status_message(f"InlineGitBlame: Loading commit {commit_hash[:8]}...")

        def _worker() -> None:
            try:
                detail = self._git.get_commit_detail(
                    repo_root,
                    commit_hash,
                    timeout=cfg.git_detail_timeout_seconds,
                )
            except Exception as exc:
                err_text = f"InlineGitBlame: {exc}"
                sublime.set_timeout(
                    lambda: sublime.status_message(err_text),
                    0,
                )
                return

            sublime.set_timeout(
                lambda: self._show_collapsible_commit_view(window, diff_key, repo_root, detail),
                0,
            )

        try:
            self._executor.submit(_worker)
        except RuntimeError:
            pass

    def _show_collapsible_commit_view(
        self,
        window: sublime.Window,
        diff_key: str,
        repo_root: str,
        detail: CommitDetail,
    ) -> None:
        if self._shutting_down:
            return

        commit_view = self._find_diff_view(window, diff_key)
        if commit_view is None:
            commit_view = window.new_file()
        else:
            window.focus_view(commit_view)

        commit_view.set_scratch(True)
        commit_view.set_name(f"Commit: {detail.short_hash}")
        commit_view.settings().set(DIFF_VIEW_SETTING_KEY, diff_key)
        commit_view.settings().set(COMMIT_VIEW_SETTING_KEY, True)
        commit_view.settings().set("word_wrap", False)
        try:
            commit_view.assign_syntax(DIFF_SYNTAX)
        except Exception:
            pass

        session = CommitViewSession(repo_root=repo_root, detail=detail)
        with self._lock:
            self._commit_views[commit_view.id()] = session
            self._commit_phantoms[commit_view.id()] = sublime.PhantomSet(
                commit_view,
                COMMIT_PHANTOM_KEY,
            )

        self._render_commit_view(commit_view, session, preserve_scroll=False)
        sublime.status_message(
            f"InlineGitBlame: Opened Commit {detail.short_hash} "
            f"({detail.total_files} file(s), collapsed by default)"
        )

    def _render_commit_view(
        self,
        view: sublime.View,
        session: CommitViewSession,
        *,
        preserve_scroll: bool = True,
        focus_file_idx: Optional[int] = None,
    ) -> None:
        if self._shutting_down or not view.is_valid():
            return

        vp = None
        if preserve_scroll and hasattr(view, "viewport_position"):
            try:
                vp = view.viewport_position()
            except Exception:
                vp = None

        doc = build_commit_document(session, date_format=self._config.detail_date_format)
        session.file_header_lines = doc.file_header_lines
        session.file_line_ranges = doc.file_line_ranges

        view.set_read_only(False)
        view.run_command("inline_git_blame_set_view_content", {"content": doc.text})
        view.set_read_only(True)

        self._update_commit_view_phantoms(view, session, doc.toolbar_line)

        if focus_file_idx is not None and focus_file_idx in doc.file_header_lines:
            header_pt = view.text_point(doc.file_header_lines[focus_file_idx], 0)
            view.sel().clear()
            view.sel().add(sublime.Region(header_pt, header_pt))
            if vp is not None and hasattr(view, "set_viewport_position"):
                try:
                    view.set_viewport_position(vp, False)
                except Exception:
                    pass
            else:
                view.show(header_pt)
        elif not preserve_scroll:
            view.sel().clear()
            view.sel().add(sublime.Region(0, 0))
            view.show(0)
        elif vp is not None and hasattr(view, "set_viewport_position"):
            try:
                view.set_viewport_position(vp, False)
            except Exception:
                pass

    def _update_commit_view_phantoms(
        self,
        view: sublime.View,
        session: CommitViewSession,
        toolbar_line: int,
    ) -> None:
        with self._lock:
            ps = self._commit_phantoms.get(view.id())
        if ps is None or not view.is_valid():
            return

        font_face = self._resolve_font_face(view)
        phantoms = []

        # Toolbar phantom on "Changed Files (N) +ins -del" line
        tb_pt = view.line(view.text_point(toolbar_line, 0)).end()
        tb_html = render_toolbar_phantom(
            len(session.expanded),
            len(session.detail.files),
            bulk_loading=session.bulk_loading,
            copied=session.copied_hash,
            font_face=font_face,
        )
        phantoms.append(
            sublime.Phantom(
                sublime.Region(tb_pt, tb_pt),
                tb_html,
                sublime.LAYOUT_INLINE,
                on_navigate=lambda href: self._on_commit_view_navigate(view, href),
            )
        )

        # Per-file [Expand / Collapse] [Open Tab] phantoms
        for idx, line_row in session.file_header_lines.items():
            end_pt = view.line(view.text_point(line_row, 0)).end()
            file_html = render_file_action_phantom(
                idx,
                is_expanded=(idx in session.expanded),
                is_loading=(idx in session.loading),
                font_face=font_face,
            )
            phantoms.append(
                sublime.Phantom(
                    sublime.Region(end_pt, end_pt),
                    file_html,
                    sublime.LAYOUT_INLINE,
                    on_navigate=lambda href: self._on_commit_view_navigate(view, href),
                )
            )

        ps.update(phantoms)

    def _get_commit_session(self, view: sublime.View) -> Optional[CommitViewSession]:
        with self._lock:
            return self._commit_views.get(view.id())

    def _on_commit_view_navigate(self, view: sublime.View, href: str) -> None:
        session = self._get_commit_session(view)
        if session is None or not view.is_valid():
            return

        if href == "action:expand_all":
            self.expand_all_commit_files(view)
            return

        if href == "action:collapse_all":
            self.collapse_all_commit_files(view)
            return

        if href == "action:copy_hash":
            sublime.set_clipboard(session.detail.commit_hash)
            session.copied_hash = True
            sublime.status_message(f"InlineGitBlame: Copied {session.detail.commit_hash}")
            self._render_commit_view(view, session, preserve_scroll=True)
            return

        if href.startswith("action:toggle:"):
            try:
                idx = int(href.split(":", 2)[2])
            except ValueError:
                return
            self.toggle_commit_file(view, idx)
            return

        if href.startswith("action:open_tab:"):
            try:
                idx = int(href.split(":", 2)[2])
            except ValueError:
                return
            self.open_commit_file_in_tab(view, idx)
            return

    def toggle_commit_file(self, view: sublime.View, file_idx: int) -> None:
        session = self._get_commit_session(view)
        if session is None or not view.is_valid():
            return
        if not (0 <= file_idx < len(session.detail.files)):
            return

        if file_idx in session.expanded:
            session.expanded.discard(file_idx)
            self._render_commit_view(
                view,
                session,
                preserve_scroll=True,
                focus_file_idx=file_idx,
            )
            return

        if file_idx in session.loading:
            return

        if file_idx in session.patches:
            session.errors.pop(file_idx, None)
            session.expanded.add(file_idx)
            self._render_commit_view(
                view,
                session,
                preserve_scroll=True,
                focus_file_idx=file_idx,
            )
            return

        change = session.detail.files[file_idx]
        session.loading.add(file_idx)
        session.errors.pop(file_idx, None)
        self._render_commit_view(
            view,
            session,
            preserve_scroll=True,
            focus_file_idx=file_idx,
        )

        cfg = self._config

        def _worker() -> None:
            patch: Optional[str] = None
            err_msg: Optional[str] = None
            try:
                patch = self._git.get_file_patch(
                    session.repo_root,
                    session.detail.commit_hash,
                    change.path,
                    old_path=change.old_path,
                    max_bytes=cfg.max_diff_bytes,
                    timeout=cfg.git_detail_timeout_seconds,
                )
            except Exception as exc:
                err_msg = str(exc)

            def _apply() -> None:
                if self._shutting_down or not view.is_valid():
                    return
                if self._get_commit_session(view) is not session:
                    return
                session.loading.discard(file_idx)
                if err_msg is not None:
                    session.errors[file_idx] = err_msg
                elif patch is not None:
                    session.patches[file_idx] = patch
                session.expanded.add(file_idx)
                self._render_commit_view(
                    view,
                    session,
                    preserve_scroll=True,
                    focus_file_idx=file_idx,
                )

            sublime.set_timeout(_apply, 0)

        try:
            self._executor.submit(_worker)
        except RuntimeError:
            session.loading.discard(file_idx)

    def toggle_commit_file_at_cursor(self, view: sublime.View) -> None:
        session = self._get_commit_session(view)
        if session is None or not view.is_valid():
            return
        sel = view.sel()
        if not sel:
            return
        row, _ = view.rowcol(sel[0].begin())
        idx = session.file_index_at_line(row)
        if idx is not None:
            self.toggle_commit_file(view, idx)

    def open_commit_file_in_tab(self, view: sublime.View, file_idx: int) -> None:
        session = self._get_commit_session(view)
        if session is None or not view.is_valid():
            return
        if not (0 <= file_idx < len(session.detail.files)):
            return
        ch = session.detail.files[file_idx]
        self.open_commit_diff(
            view,
            session.repo_root,
            session.detail.commit_hash,
            rel_path=ch.path,
            old_path=ch.old_path,
        )

    def open_commit_file_at_cursor_in_tab(self, view: sublime.View) -> None:
        session = self._get_commit_session(view)
        if session is None or not view.is_valid():
            return
        sel = view.sel()
        if not sel:
            return
        row, _ = view.rowcol(sel[0].begin())
        idx = session.file_index_at_line(row)
        if idx is not None:
            self.open_commit_file_in_tab(view, idx)

    def expand_all_commit_files(self, view: sublime.View) -> None:
        session = self._get_commit_session(view)
        if session is None or not view.is_valid() or session.bulk_loading:
            return

        total = len(session.detail.files)
        if total == 0:
            return

        cfg = self._config
        limit = min(total, cfg.max_expand_all_files)
        target_indices = list(range(limit))
        missing = [i for i in target_indices if i not in session.patches]

        if not missing:
            session.expanded.update(target_indices)
            self._render_commit_view(view, session, preserve_scroll=True)
            if total > limit:
                sublime.status_message(
                    f"InlineGitBlame: Expanded first {limit} of {total} files "
                    "(expand others individually)."
                )
            return

        session.bulk_loading = True
        self._render_commit_view(view, session, preserve_scroll=True)
        target_files = [session.detail.files[i] for i in missing]

        def _worker() -> None:
            fetched: Dict[str, str] = {}
            err_msg: Optional[str] = None
            try:
                fetched = self._git.get_commit_patches_bulk(
                    session.repo_root,
                    session.detail.commit_hash,
                    target_files,
                    max_bytes=cfg.max_diff_bytes,
                    timeout=max(cfg.git_detail_timeout_seconds, 8.0),
                )
            except Exception as exc:
                err_msg = str(exc)

            def _apply() -> None:
                if self._shutting_down or not view.is_valid():
                    return
                if self._get_commit_session(view) is not session:
                    return
                session.bulk_loading = False
                if err_msg is not None:
                    sublime.status_message(f"InlineGitBlame: {err_msg}")
                else:
                    for i in missing:
                        ch = session.detail.files[i]
                        if ch.path in fetched:
                            session.patches[i] = fetched[ch.path]
                            session.errors.pop(i, None)
                        else:
                            session.errors[i] = (
                                "Diff omitted because bulk output exceeded max_diff_bytes. "
                                "Collapse and re-expand this file individually to load its patch."
                            )
                    session.expanded.update(target_indices)
                    if total > limit:
                        sublime.status_message(
                            f"InlineGitBlame: Expanded first {limit} of {total} files "
                            "(expand others individually)."
                        )
                self._render_commit_view(view, session, preserve_scroll=True)

            sublime.set_timeout(_apply, 0)

        try:
            self._executor.submit(_worker)
        except RuntimeError:
            session.bulk_loading = False

    def collapse_all_commit_files(self, view: sublime.View) -> None:
        session = self._get_commit_session(view)
        if session is None or not view.is_valid():
            return
        session.expanded.clear()
        self._render_commit_view(view, session, preserve_scroll=False)

    def open_working_diff(
        self,
        source_view: sublime.View,
        repo_root: str,
        rel_path: str,
    ) -> None:
        window = source_view.window() or sublime.active_window()
        if not window:
            return
        cfg = self._config
        diff_key = f"{repo_root}|WORKTREE|{rel_path}"

        sublime.status_message("InlineGitBlame: Loading working diff...")

        def _worker() -> None:
            try:
                result = self._git.get_working_diff(
                    repo_root,
                    rel_path,
                    max_bytes=cfg.max_diff_bytes,
                    timeout=cfg.git_detail_timeout_seconds,
                )
            except Exception as exc:
                err_text = f"InlineGitBlame: {exc}"
                sublime.set_timeout(
                    lambda: sublime.status_message(err_text),
                    0,
                )
                return

            sublime.set_timeout(lambda: self._show_diff_view(window, diff_key, result), 0)

        try:
            self._executor.submit(_worker)
        except RuntimeError:
            pass

    def _find_diff_view(self, window: sublime.Window, diff_key: str) -> Optional[sublime.View]:
        for view in window.views():
            if view.is_valid() and view.settings().get(DIFF_VIEW_SETTING_KEY) == diff_key:
                return view
        return None

    def _show_diff_view(
        self,
        window: sublime.Window,
        diff_key: str,
        result: DiffResult,
    ) -> None:
        if self._shutting_down:
            return

        diff_view = self._find_diff_view(window, diff_key)
        if diff_view is None:
            diff_view = window.new_file()
        else:
            window.focus_view(diff_view)

        diff_view.set_scratch(True)
        diff_view.set_read_only(False)
        diff_view.set_name(result.title)
        diff_view.settings().set(DIFF_VIEW_SETTING_KEY, diff_key)
        diff_view.settings().set("word_wrap", False)
        diff_view.run_command(
            "inline_git_blame_set_view_content",
            {"content": result.content},
        )
        try:
            diff_view.assign_syntax(DIFF_SYNTAX)
        except Exception:
            pass
        diff_view.set_read_only(True)
        diff_view.sel().clear()
        diff_view.sel().add(sublime.Region(0, 0))
        diff_view.show(0)
        sublime.status_message(f"InlineGitBlame: Opened {result.title}")

    def collect_diagnostics(self, view: Optional[sublime.View] = None) -> Dict[str, Any]:
        target_view = view
        if target_view is None:
            win = sublime.active_window()
            if win:
                target_view = win.active_view()

        with self._lock:
            tracked_views = len(self._views)
        info: Dict[str, Any] = {
            "python_version": sys.version,
            "sublime_version": sublime.version() if hasattr(sublime, "version") else "unknown",
            "git_executable": self._git.git_path,
            "enabled": self._config.enabled,
            "display_mode": self._config.display_mode,
            "show_inline": self._config.show_inline,
            "show_in_status_bar": self._config.show_in_status_bar,
            "global_override": self._global_enabled_override,
            "inline_format": self._config.inline_format,
            "status_bar_format": self._config.status_bar_format,
            "time_format": self._config.time_format,
            "date_format": self._config.date_format,
            "show_popup_on_hover": self._config.show_popup_on_hover,
            "debounce_ms": self._config.debounce_ms,
            "tracked_views": tracked_views,
        }

        if target_view is not None and target_view.is_valid():
            file_path = target_view.file_name()
            state = self._get_state(target_view)
            line_no = self._get_single_cursor_line(target_view)
            view_info: Dict[str, Any] = {
                "file_name": file_path,
                "eligible": self.is_eligible_view(target_view),
                "enabled_for_view": self.is_enabled_for_view(target_view),
                "is_dirty": target_view.is_dirty(),
                "vim_normal_mode": self._is_vim_normal_mode(target_view),
                "font_face": self._resolve_font_face(target_view),
                "font_size": target_view.settings().get("font_size"),
                "word_wrap": target_view.settings().get("word_wrap"),
                "wrap_width": target_view.settings().get("wrap_width"),
                "viewport_extent": (
                    list(target_view.viewport_extent())
                    if hasattr(target_view, "viewport_extent")
                    else None
                ),
                "em_width": target_view.em_width() if hasattr(target_view, "em_width") else None,
                "line_end_layout": (
                    list(target_view.text_to_layout(target_view.line(target_view.text_point(line_no - 1, 0)).end()))
                    if (line_no and hasattr(target_view, "text_to_layout"))
                    else None
                ),
                "line_no": line_no,
                "has_phantom": state.has_inline_phantom,
                "status_bar_text": (
                    target_view.get_status(STATUS_KEY)
                    if hasattr(target_view, "get_status")
                    else None
                ),
                "popup_visible": (
                    target_view.is_popup_visible()
                    if hasattr(target_view, "is_popup_visible")
                    else None
                ),
                "current_blame_hash": state.current_blame.short_hash if state.current_blame else None,
                "current_blame_author": state.current_blame.author if state.current_blame else None,
                "current_repo_root": state.current_repo_root,
            }
            if file_path and os.path.isfile(file_path):
                t0 = time.monotonic()
                repo = self._git.find_repo(file_path)
                view_info["repo_detected"] = repo[0] if repo else None
                if repo and line_no:
                    b = self._git.blame_line(file_path, line_no, timeout=self._config.git_timeout_seconds)
                    view_info["live_blame_ms"] = round((time.monotonic() - t0) * 1000.0, 2)
                    view_info["live_blame_preview"] = (
                        format_inline_text(b, self._config) if b else None
                    )
                    view_info["live_status_bar_preview"] = (
                        format_status_bar_text(b, self._config) if b else None
                    )
            info["active_view"] = view_info

        return info

    def refresh_view(self, view: sublime.View, clear_all_caches: bool = False) -> None:
        if clear_all_caches:
            self._git.clear_caches()
        else:
            file_path = view.file_name()
            if file_path:
                self._git.invalidate_file(file_path)
        self.schedule_blame(view, force=True)


_controller: Optional[BlameController] = None


def get_controller() -> BlameController:
    global _controller
    if _controller is None:
        _controller = BlameController()
    return _controller


def plugin_loaded() -> None:
    global _controller
    if _controller is not None:
        _controller.shutdown()
    _controller = BlameController()
    try:
        _controller.start()
    except Exception:
        traceback.print_exc()


def plugin_unloaded() -> None:
    global _controller
    if _controller is not None:
        _controller.shutdown()
        _controller = None


class InlineGitBlameEventListener(sublime_plugin.EventListener):
    def on_selection_modified_async(self, view: sublime.View) -> None:
        get_controller().on_selection_modified(view)

    def on_modified(self, view: sublime.View) -> None:
        get_controller().clear_inline_phantom_immediately(view)

    def on_modified_async(self, view: sublime.View) -> None:
        get_controller().on_modified(view)

    def on_hover(self, view: sublime.View, point: int, hover_zone: int) -> None:
        get_controller().on_hover(view, point, hover_zone)

    def on_activated_async(self, view: sublime.View) -> None:
        get_controller().schedule_blame(view, force=True)

    def on_post_save_async(self, view: sublime.View) -> None:
        get_controller().refresh_view(view, clear_all_caches=False)

    def on_reload_async(self, view: sublime.View) -> None:
        get_controller().refresh_view(view, clear_all_caches=False)

    def on_close(self, view: sublime.View) -> None:
        get_controller().on_view_closed(view)


class InlineGitBlameSetViewContentCommand(sublime_plugin.TextCommand):
    """Internal helper TextCommand to populate read-only diff scratch views."""

    def run(self, edit: sublime.Edit, content: str = "") -> None:
        self.view.replace(edit, sublime.Region(0, self.view.size()), content)


class _DisplayModeInputHandler(sublime_plugin.ListInputHandler):
    def __init__(self, current_mode: str) -> None:
        self._current_mode = current_mode

    def name(self) -> str:
        return "mode"

    def placeholder(self) -> str:
        return "Select display mode"

    def list_items(self) -> Tuple[Any, int]:
        items = []
        selected_idx = 0
        for idx, (key, label, desc) in enumerate(DISPLAY_MODE_OPTIONS):
            suffix = " (current)" if key == self._current_mode else ""
            items.append((f"{label}{suffix} - {desc}", key))
            if key == self._current_mode:
                selected_idx = idx
        return items, selected_idx


class InlineGitBlameSetDisplayModeCommand(sublime_plugin.ApplicationCommand):
    def input(self, args: Dict[str, Any]) -> Optional[sublime_plugin.ListInputHandler]:
        if not args.get("mode"):
            return _DisplayModeInputHandler(get_controller().config.display_mode)
        return None

    def is_checked(self, mode: Optional[str] = None) -> bool:
        canonical = normalize_display_mode(mode)
        if canonical is None:
            return False
        return get_controller().config.display_mode == canonical

    def run(self, mode: Optional[str] = None) -> None:
        if mode is not None:
            get_controller().set_display_mode(mode)
            return

        window = sublime.active_window()
        if not window or not hasattr(window, "show_quick_panel"):
            return
        current_mode = get_controller().config.display_mode
        entries = [
            [f"{label} (current)" if key == current_mode else label, desc]
            for key, label, desc in DISPLAY_MODE_OPTIONS
        ]
        selected_idx = next(
            (i for i, (key, _, _) in enumerate(DISPLAY_MODE_OPTIONS) if key == current_mode),
            0,
        )

        def _on_done(choice: int) -> None:
            if 0 <= choice < len(DISPLAY_MODE_OPTIONS):
                get_controller().set_display_mode(DISPLAY_MODE_OPTIONS[choice][0])

        window.show_quick_panel(entries, _on_done, selected_index=selected_idx)


class InlineGitBlameToggleCommand(sublime_plugin.ApplicationCommand):
    def run(self) -> None:
        get_controller().toggle_global()


class InlineGitBlameToggleViewCommand(sublime_plugin.TextCommand):
    def run(self, edit: sublime.Edit) -> None:
        get_controller().toggle_view(self.view)


class InlineGitBlameShowDetailCommand(sublime_plugin.TextCommand):
    def run(self, edit: sublime.Edit) -> None:
        get_controller().show_commit_popup(self.view, trigger="command")


class InlineGitBlameOpenCommitDiffCommand(sublime_plugin.TextCommand):
    def run(self, edit: sublime.Edit, file_only: bool = False) -> None:
        get_controller().open_commit_diff_for_current_line(self.view, file_only=file_only)


class InlineGitBlameCopyHashCommand(sublime_plugin.TextCommand):
    def run(self, edit: sublime.Edit, short: bool = False) -> None:
        get_controller().copy_commit_hash_for_current_line(self.view, short=short)


class InlineGitBlameRefreshCommand(sublime_plugin.TextCommand):
    def run(self, edit: sublime.Edit) -> None:
        get_controller().refresh_view(self.view, clear_all_caches=True)
        sublime.status_message("InlineGitBlame: Cache cleared and refreshed.")


class InlineGitBlameCommitToggleFileCommand(sublime_plugin.TextCommand):
    def run(self, edit: sublime.Edit) -> None:
        get_controller().toggle_commit_file_at_cursor(self.view)


class InlineGitBlameCommitOpenFileTabCommand(sublime_plugin.TextCommand):
    def run(self, edit: sublime.Edit) -> None:
        get_controller().open_commit_file_at_cursor_in_tab(self.view)


class InlineGitBlameDiagnosticsCommand(sublime_plugin.ApplicationCommand):
    def run(self, silent: bool = False) -> None:
        ctrl = get_controller()
        report = ctrl.collect_diagnostics()
        formatted = json.dumps(report, indent=2, ensure_ascii=False)

        if silent:
            cache_dir = os.path.join(sublime.cache_path(), "InlineGitBlame")
            os.makedirs(cache_dir, exist_ok=True)
            out_path = os.path.join(cache_dir, "diagnostics.json")
            with open(out_path, "w", encoding="utf-8") as fh:
                fh.write(formatted + "\n")
            return

        window = sublime.active_window()
        if not window:
            return
        v = window.new_file()
        v.set_scratch(True)
        v.set_name("InlineGitBlame Diagnostics")
        v.run_command("inline_git_blame_set_view_content", {"content": formatted + "\n"})
        try:
            v.assign_syntax("Packages/JSON/JSON.sublime-syntax")
        except Exception:
            pass
        v.set_read_only(True)
