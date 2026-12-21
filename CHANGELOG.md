# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [1.1.0] - 2026-12-21

### Added

- Unified `display_mode` setting (`"inline"`, `"status_bar"`, `"both"`, `"none"`) with a first-class status-bar-only option (`"status_bar"`) and optional `status_bar_format` template, plus backward compatibility for `show_inline` and `show_in_status_bar`.
- Command Palette & CLI command `Inline Git Blame: Set Display Mode` (`inline_git_blame_set_display_mode`) with an interactive `ListInputHandler` picker that persists the selected mode to user settings, along with a `Display Mode` submenu under `Preferences -> Package Settings -> InlineGitBlame`.

### Changed

- Added `from __future__ import annotations` across all plugin modules to defer type-hint evaluation at import time.
- Adopted Python 3.8-compatible f-strings across core and controller modules for cleaner string formatting.
- Placed the status bar indicator under key `"zz_inline_git_blame"` so it sorts to the rightmost position in Sublime Text's plugin status bar area (after Vim mode, LSP, and other shorter indicators).

### Fixed

- Suppressed inline phantoms on empty/whitespace-only lines (e.g. Vim `o`/`O` new lines) and fell back to the status bar when the caret touches EOF on a file without a trailing newline, preventing Sublime Text from shifting the caret past the inline blame text; also cleared visible inline phantoms synchronously on `on_modified` during typing.
- Refreshed active views across all visible window split groups on settings reload so editing settings in split view updates visible code panes immediately.
- Reset the runtime global toggle override when toggling back to match `enabled` or when `enabled` is changed in settings.
- Guarded hover popups with actual rendered inline phantom state (`has_inline_phantom`) and skipped background blame queries when `display_mode` is `"none"`.
- Improved `Inline Git Blame: Diagnostics` to report accurate `display_mode`, `has_phantom`, `status_bar_text`, `popup_visible`, and `live_status_bar_preview` values.

## [1.0.2] - 2026-12-18

### Changed

- Updated Settings Command Palette caption to `Preferences: InlineGitBlame Settings` and added `Key Bindings` entries (opening in split view via `edit_settings`) to both `Main.sublime-menu` and `Default.sublime-commands` for Package Control review compliance.
- Removed `Context.sublime-menu` to keep the editor context menu uncluttered (all actions remain available via hover, inline click, and the Command Palette).
- Referenced `subprocess.CREATE_NO_WINDOW` directly on Windows to satisfy static package-reviewer checks.

## [1.0.1] - 2026-12-18

### Added

- Retina screenshots in `README.md` showcasing inline ghost text, the hover detail popup, and the collapsible Commit Diff view.

### Fixed

- Hardened repository cache-invalidation signatures on Windows by reading the `HEAD` ref commit SHA directly in addition to file stats.
- Fixed POSIX relative path normalization on Windows during on-demand commit detail / diff lookup and guarded against cross-drive paths.
- Fixed bulk `[Expand All]` truncation handling so files omitted by `max_diff_bytes` can be collapsed and re-expanded individually to fetch their patches.
- Guarded popup navigation against stale commit details and preserved error state when copying hashes.
- Hardened streaming Git subprocess cleanup on unexpected errors, normalized `OSError` into `GitError`, and made view-state locking consistent across controller methods.
- Fixed Windows test teardown for read-only `.git/objects` files and updated the GitHub Actions Python matrix for `ubuntu-latest`.

### Changed

- Updated repository URLs and documentation to `qiref/InlineGitBlame`.
- Standardized module boundaries (`build_font_family_css`), type annotations, import ordering, and PEP 8 style across all source and test files.

## [1.0.0] - 2026-12-18

### Added

- Inline ghost text Git blame annotation at the end of the active line (`{author}, {time} ({short_hash})`), inheriting the editor's global `font_face` and `font_size`.
- Automatic wrap-prevention (`prevent_wrap`) for `word_wrap` views with graceful truncation and status-bar fallback.
- Compact, no-scroll commit detail popup triggered on mouse hover over the inline annotation, click, or Command Palette:
  - One-click **Copy Hash** / **Copy Short** with confirmation feedback.
  - Visual-line-bounded commit message preview and current-file-prioritized changed files list.
  - Direct actions for **Open Commit Diff**, **Open File Diff**, per-file diff, and **View Working Diff** for uncommitted lines.
- Interactive collapsible **Commit Diff** view (`Commit: <short_hash>`) showing full commit metadata, untruncated commit message, and changed files collapsed by default with on-demand per-file expansion (`[Expand]` / `[Collapse]` / `[Expand All]` / `[Collapse All]` / `[Open Tab]`, plus `Enter` and `Shift+Enter` keyboard navigation).
- Production Git execution hardening: `GIT_OPTIONAL_LOCKS=0`, `GIT_TERMINAL_PROMPT=0`, `--no-ext-diff`, `--no-color`, `-c core.quotepath=false`, `-c log.showSignature=false`, cooperative request cancellation, dirty-buffer support via `--contents -`, filesystem repo-state cache invalidation, and byte-capped streaming diff reads.
- Diagnostics command (`Inline Git Blame: Diagnostics`) and full cross-platform test suite (macOS, Linux, Windows).

[1.1.0]: https://github.com/qiref/InlineGitBlame/compare/v1.0.2...v1.1.0
[1.0.2]: https://github.com/qiref/InlineGitBlame/compare/v1.0.1...v1.0.2
[1.0.1]: https://github.com/qiref/InlineGitBlame/compare/v1.0.0...v1.0.1
[1.0.0]: https://github.com/qiref/InlineGitBlame/releases/tag/v1.0.0
