# Contributing to InlineGitBlame

Thank you for your interest in contributing to **InlineGitBlame**!

## Architecture Overview

```
InlineGitBlame/
├── plugin.py             # Sublime Text entry point (EventListener, Commands, BlameController)
├── core/
│   ├── models.py         # Immutable dataclasses (BlameInfo, CommitDetail, FileChange, DiffResult)
│   ├── config.py         # Typed settings loader with validation and bounds clamping
│   ├── cache.py          # Thread-safe bounded LRU + TTL cache
│   ├── git_client.py     # Subprocess Git runner, porcelain/diff-tree parsers, patch splitter
│   ├── formatter.py      # Template rendering, timestamp formatting, width/body truncation
│   ├── renderer.py       # Theme-adaptive MiniHTML rendering for inline phantoms & popups
│   └── commit_view.py    # Collapsible Commit Diff document & inline action builders
└── tests/                # Unit, real-Git integration, and mocked Sublime lifecycle tests
```

### Design Principles

- **Zero third-party dependencies**: Standard library + Sublime Text 4 API only.
- **Python 3.8+ compatibility**: Keep syntax compatible with Python 3.8 through 3.14 (use `typing` generics like `List`, `Dict`, `Optional`, `Tuple`).
- **Non-blocking UI**: All Git commands run in background worker threads with timeouts and cancellation tokens; `GIT_OPTIONAL_LOCKS=0` prevents index lock contention.
- **English-only UI & docs**: Keep all user-facing strings, settings, and comments in English.

## Running Tests

Requires Python 3.8+ and `git` on your `PATH`:

```bash
python3 -m unittest discover -s tests -t . -v
```

Verify Python 3.8 AST compatibility:

```bash
python3 -c '
import ast, glob
for path in sorted(glob.glob("**/*.py", recursive=True)):
    with open(path, encoding="utf-8") as fh:
        ast.parse(fh.read(), filename=path, feature_version=(3, 8))
print("Python 3.8 AST check passed")
'
```

## Local Development in Sublime Text

Clone or symlink the repository into your Sublime Text `Packages/` directory as `InlineGitBlame`:

- **macOS**: `~/Library/Application Support/Sublime Text/Packages/InlineGitBlame`
- **Linux**: `~/.config/sublime-text/Packages/InlineGitBlame`
- **Windows**: `%APPDATA%\Sublime Text\Packages\InlineGitBlame`

`plugin.py` automatically reloads `core.*` submodules when saved, so changes take effect immediately without restarting Sublime Text.

## Pull Request Checklist

- [ ] All unit and integration tests pass (`python3 -m unittest discover -s tests -t . -v`).
- [ ] New behavior is covered by tests.
- [ ] Code is compatible with Python 3.8+.
- [ ] No global keybindings are added to `Default.sublime-keymap` without strict view context.
- [ ] `README.md` and `InlineGitBlame.sublime-settings` are updated if settings or commands changed.
