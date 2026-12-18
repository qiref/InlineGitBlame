# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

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

[1.0.2]: https://github.com/qiref/InlineGitBlame/compare/v1.0.1...v1.0.2
[1.0.1]: https://github.com/qiref/InlineGitBlame/compare/v1.0.0...v1.0.1
[1.0.0]: https://github.com/qiref/InlineGitBlame/releases/tag/v1.0.0
