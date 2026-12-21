# InlineGitBlame

[![CI](https://github.com/qiref/InlineGitBlame/actions/workflows/ci.yml/badge.svg)](https://github.com/qiref/InlineGitBlame/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)
[![Sublime Text 4](https://img.shields.io/badge/Sublime%20Text-4-orange.svg)](https://www.sublimetext.com/)

Lightweight, zero-dependency inline Git blame plugin for **Sublime Text 4** — inspect commit authorship, details, and collapsible commit diffs directly inside the editor without switching to an external Git client.

## Screenshots

### Inline Ghost Text
Minimalist end-of-line annotation inheriting your global editor font and automatically preventing line wrap:

![Inline Git Blame Ghost Text](docs/images/inline-blame.png)

### Hover Detail Popup
Hover or click the inline annotation to inspect commit details, copy hashes, or jump straight to diffs — all in one compact popup without scrollbars:

![Commit Detail Hover Popup](docs/images/hover-popup.png)

### Collapsible Commit Diff View
Full untruncated commit message with changed files collapsed by default — click `[Expand]` or press `Enter` on any file to load its diff inline, or `[Open Tab]` for a dedicated tab:

![Collapsible Commit Diff View](docs/images/commit-diff.png)

## Features

- **Inline Ghost Text & Optional Status Bar Mode**: Displays commit author, timestamp, and short hash at the end of the active line (`Author, YYYY-MM-DD HH:MM:SS (short_hash)`), automatically inheriting your global editor `font_face` and `font_size`. Prefer a distraction-free editor? Switch `"display_mode"` to `"status_bar"` (status bar only), `"both"`, or `"none"` (on-demand popups via key bindings / Command Palette).
- **Wrap-Safe Layout**: Automatically fits or truncates the inline annotation when `word_wrap` is enabled so long lines never wrap onto a second visual line, falling back to the status bar when a line fills the entire wrap width.
- **No-Scroll Commit Detail Popup**: Hover over the inline ghost text, click it, or run **Show Commit Details** to open a compact popup showing:
  - Commit short hash with one-click **Copy Hash** / **Copy Short**
  - Author, email, and exact timestamp (`YYYY-MM-DD HH:MM:SS`)
  - Bounded commit message preview and current-file-prioritized changed files list
  - Direct actions: **Open Commit Diff**, **Open File Diff**, per-file diff, or **View Working Diff** for uncommitted lines
  - Hover triggers only on the line margin/phantom (`HOVER_MARGIN`), never colliding with LSP symbol hovers
- **Collapsible Commit Diff View**: Opening a commit diff renders the full untruncated commit message and a complete changed files list with **all file diffs collapsed by default**:
  - Click `[Expand]` / `[Collapse]` (or press `Enter` on any file or inside its expanded diff) to load and toggle that single file's syntax-highlighted diff on demand
  - Click `[Open Tab]` (or press `Shift+Enter`) to inspect any file in its own dedicated diff tab
  - Toolbar actions for `[Expand All]`, `[Collapse All]`, and `[Copy Hash]`
- **Production Hardening**:
  - Non-blocking background Git execution with debouncing, cooperative cancellation, and bounded worker pool
  - `GIT_OPTIONAL_LOCKS=0` and `GIT_TERMINAL_PROMPT=0` to prevent lock contention with CLI Git or Sublime Merge
  - Isolates user diff tools (`--no-ext-diff --no-color`) and GPG signature headers (`-c log.showSignature=false`)
  - Tracks unsaved edits accurately via `git blame --contents -`
  - Auto-invalidates cached blames when commits or checkouts happen outside Sublime Text
  - Byte-capped streaming diff reader so huge commits never freeze the editor

## Requirements

- **Sublime Text 4** (Build 4000+, Python 3.8 / 3.14 plugin host)
- **Git** installed on your system (`git` on `PATH`, or configured via `git_executable`)

## Installation

### Via Package Control (Recommended)

1. Open the Command Palette (`Cmd+Shift+P` on macOS, `Ctrl+Shift+P` on Windows/Linux).
2. Run `Package Control: Install Package`.
3. Search for **`InlineGitBlame`** and press `Enter`.

### Manual Installation

Clone this repository into your Sublime Text `Packages` folder as `InlineGitBlame`:

- **macOS**:
  ```bash
  git clone https://github.com/qiref/InlineGitBlame.git \
    "$HOME/Library/Application Support/Sublime Text/Packages/InlineGitBlame"
  ```
- **Linux**:
  ```bash
  git clone https://github.com/qiref/InlineGitBlame.git \
    "$HOME/.config/sublime-text/Packages/InlineGitBlame"
  ```
- **Windows (PowerShell)**:
  ```powershell
  git clone https://github.com/qiref/InlineGitBlame.git `
    "$env:APPDATA\Sublime Text\Packages\InlineGitBlame"
  ```

## Configuration

Open the Command Palette and run **`Preferences: InlineGitBlame Settings`** (or navigate to `Preferences -> Package Settings -> InlineGitBlame -> Settings`). Settings reload automatically on save.

### Common Settings

| Setting | Default | Description |
| --- | --- | --- |
| `enabled` | `true` | Enable or disable automatic git blame updates globally (on-demand commands still work) |
| `display_mode` | `"inline"` | Where to display automatic blame: `"inline"`, `"status_bar"` (status bar only), `"both"`, or `"none"` (on-demand only) |
| `inline_format` | `"{author}, {time} ({short_hash})"` | Template for inline ghost text (`{author}`, `{author_mail}`, `{time}`, `{relative_time}`, `{date}`, `{short_hash}`, `{hash}`, `{summary}`, `{line}`) |
| `status_bar_format` | `""` | Optional template for the status bar indicator (empty uses `"Git Blame: "` + `inline_format`) |
| `uncommitted_text` | `"You, Uncommitted"` | Text shown for uncommitted / newly modified lines |
| `time_format` | `"absolute"` | `"absolute"`, `"relative"`, or `"auto"` |
| `date_format` | `"%Y-%m-%d %H:%M:%S"` | `strftime` format for inline timestamps |
| `detail_date_format` | `"%Y-%m-%d %H:%M:%S"` | `strftime` format for popup & commit view timestamps |
| `debounce_ms` | `180` | Cursor movement debounce delay in milliseconds |
| `show_popup_on_hover` | `true` | Show commit detail popup on mouse hover over the inline text |
| `prevent_wrap` | `true` | Prevent inline text from wrapping in `word_wrap` views |
| `max_popup_body_lines` | `5` | Max visual lines of commit body shown in the hover popup (`0` hides body) |
| `max_popup_files` | `6` | Max changed files listed in the hover popup |
| `max_expand_all_files` | `50` | Max files expanded at once via `[Expand All]` |
| `git_executable` | `"git"` | Path to Git binary |
| `git_blame_args` | `[]` | Extra flags for `git blame` (e.g. `["-w"]`, `["-M"]`, `["-C"]`) |
| `phantom_style` | `{opacity: 0.45, italic: true, padding_left: 24, font_size: "", prefix: ""}` | Styling of inline ghost text (empty `font_size` inherits global editor size) |

## Commands

Available via the Command Palette:

- `Inline Git Blame: Show Commit Details`
- `Inline Git Blame: Open Commit Diff`
- `Inline Git Blame: Open File Commit Diff`
- `Inline Git Blame: Copy Commit Hash`
- `Inline Git Blame: Set Display Mode` (interactive picker: `Inline`, `Status Bar Only`, `Inline + Status Bar`, `None (On-Demand)`)
- `Inline Git Blame: Toggle Globally`
- `Inline Git Blame: Toggle for Current View`
- `Inline Git Blame: Refresh Cache`
- `Inline Git Blame: Diagnostics`
- `Preferences: InlineGitBlame Settings`
- `Preferences: InlineGitBlame Key Bindings`

### Keyboard Navigation in the Commit Diff View

Only active inside the read-only `Commit: <hash>` tab (never overrides global keybindings):

- `Enter` — Expand or collapse the file diff under the cursor
- `Shift+Enter` — Open the file diff under the cursor in a separate tab

### Optional Global Key Bindings

No global keybindings are registered by default. You can add your own in `Preferences -> Key Bindings`:

**macOS**:
```json
[
    { "keys": ["super+alt+b"], "command": "inline_git_blame_show_detail" },
    { "keys": ["super+alt+d"], "command": "inline_git_blame_open_commit_diff" },
    { "keys": ["super+alt+shift+b"], "command": "inline_git_blame_toggle" }
]
```

**Windows / Linux**:
```json
[
    { "keys": ["ctrl+alt+b"], "command": "inline_git_blame_show_detail" },
    { "keys": ["ctrl+alt+d"], "command": "inline_git_blame_open_commit_diff" },
    { "keys": ["ctrl+alt+shift+b"], "command": "inline_git_blame_toggle" }
]
```

## Troubleshooting

Run **`Inline Git Blame: Diagnostics`** from the Command Palette to inspect the detected Python runtime, Git executable path, active view eligibility, font configuration, and live blame latency.

## License

[MIT](LICENSE)
