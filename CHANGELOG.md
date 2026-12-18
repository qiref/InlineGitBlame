# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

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

[1.0.0]: https://github.com/qiref/sublime-inline-git-blame/releases/tag/v1.0.0
