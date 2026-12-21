import json
import os
import re
import time
import unittest

from core.config import PhantomStyle, PluginConfig
from core.formatter import (
    estimate_display_columns,
    fit_inline_text_to_width,
    format_display_time,
    format_inline_text,
    format_relative_time,
    format_status_bar_text,
    format_timestamp,
    truncate_commit_body,
    truncate_path,
    truncate_text,
)
from core.models import BlameInfo, UNCOMMITTED_HASH


def _sample_blame(**overrides):
    data = dict(
        commit_hash="a1b2c3d4e5f6a1b2c3d4e5f6a1b2c3d4e5f6a1b2",
        author="Jane Doe",
        author_mail="jane@example.com",
        author_time=1700000000,
        author_tz="+0800",
        committer="Jane Doe",
        committer_time=1700000000,
        summary="feat: add inline git blame support for sublime text 4",
        filename="src/main.py",
        line_no=42,
        orig_line_no=40,
    )
    data.update(overrides)
    return BlameInfo(**data)


class TestConfigAndFormatter(unittest.TestCase):
    def test_config_defaults_and_clamping(self):
        default_cfg = PluginConfig()
        self.assertEqual(default_cfg.time_format, "absolute")
        self.assertEqual(default_cfg.date_format, "%Y-%m-%d %H:%M:%S")
        self.assertTrue(default_cfg.show_popup_on_hover)
        self.assertEqual(default_cfg.display_mode, "inline")
        self.assertTrue(default_cfg.show_inline)
        self.assertFalse(default_cfg.show_in_status_bar)
        self.assertEqual(default_cfg.status_bar_format, "")

        cfg = PluginConfig.from_dict({
            "enabled": "not-a-bool",
            "display_mode": "status_bar",
            "status_bar_format": "{author} ({short_hash})",
            "debounce_ms": -50,
            "git_timeout_seconds": 999,
            "time_format": "invalid",
            "phantom_style": {
                "opacity": 5.0,
                "padding_left": -10,
                "italic": "yes",
            },
            "git_blame_args": ["-w", 123, "", "-M"],
        })
        self.assertTrue(cfg.enabled)
        self.assertEqual(cfg.display_mode, "status_bar")
        self.assertFalse(cfg.show_inline)
        self.assertTrue(cfg.show_in_status_bar)
        self.assertEqual(cfg.status_bar_format, "{author} ({short_hash})")

        # Display mode variants and backward compatibility with legacy boolean keys
        self.assertEqual(PluginConfig.from_dict({"display_mode": "status_bar_only"}).display_mode, "status_bar")
        self.assertEqual(PluginConfig.from_dict({"display_mode": "both"}).display_mode, "both")
        self.assertEqual(PluginConfig.from_dict({"display_mode": "none"}).display_mode, "none")
        self.assertEqual(PluginConfig.from_dict({"display_mode": "unknown"}).display_mode, "inline")
        self.assertEqual(PluginConfig.from_dict({"show_in_status_bar": True}).display_mode, "both")
        self.assertEqual(PluginConfig.from_dict({"show_in_status_bar": "only"}).display_mode, "status_bar")
        self.assertEqual(
            PluginConfig.from_dict({"show_inline": False, "show_in_status_bar": True}).display_mode,
            "status_bar",
        )
        self.assertEqual(PluginConfig.from_dict({"show_inline": False}).display_mode, "none")
        # Explicit display_mode takes precedence over legacy show_in_status_bar
        self.assertEqual(
            PluginConfig.from_dict({"display_mode": "status_bar", "show_in_status_bar": True}).display_mode,
            "status_bar",
        )
        self.assertEqual(cfg.debounce_ms, 0)
        self.assertEqual(cfg.git_timeout_seconds, 30.0)
        self.assertEqual(cfg.time_format, "absolute")
        self.assertEqual(cfg.phantom_style.opacity, 1.0)
        self.assertEqual(cfg.phantom_style.padding_left, 0)
        self.assertTrue(cfg.phantom_style.italic)
        self.assertEqual(cfg.git_blame_args, ("-w", "-M"))

    def test_relative_time_english_only(self):
        now = 1700000000
        self.assertEqual(format_relative_time(now + 100, now=now), "just now")
        self.assertEqual(format_relative_time(now - 30, now=now), "just now")
        self.assertEqual(format_relative_time(now - 180, now=now), "3m ago")
        self.assertEqual(format_relative_time(now - 7200, now=now), "2h ago")
        self.assertEqual(format_relative_time(now - 86400 * 5, now=now), "5d ago")
        self.assertEqual(format_relative_time(now - 86400 * 90, now=now), "3mo ago")
        self.assertEqual(format_relative_time(now - 86400 * 400, now=now), "1y ago")

    def test_default_inline_format_uses_full_datetime_and_short_hash(self):
        cfg = PluginConfig()
        blame = _sample_blame()
        expected_ts = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(blame.author_time))
        text = format_inline_text(blame, cfg)
        self.assertEqual(text, "Jane Doe, {} (a1b2c3d4)".format(expected_ts))
        self.assertRegex(text, r"^Jane Doe, \d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2} \([0-9a-f]{8}\)$")

    def test_auto_time_format(self):
        now = 1700000000
        cfg = PluginConfig(
            time_format="auto",
            auto_absolute_after_days=30,
            date_format="%Y-%m-%d %H:%M:%S",
        )
        self.assertEqual(format_display_time(now - 86400 * 10, cfg, now=now), "10d ago")
        old_ts = now - 86400 * 60
        rendered = format_display_time(old_ts, cfg, now=now)
        self.assertRegex(rendered, r"^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}$")

    def test_inline_format_custom_template_and_broken_template(self):
        now = 1700000000 + 3600
        cfg = PluginConfig(
            time_format="relative",
            inline_format="{short_hash} - {author} ({time}) - {summary} {unknown}",
            max_summary_length=20,
            phantom_style=PhantomStyle(prefix="> "),
        )
        text = format_inline_text(_sample_blame(), cfg, now=now)
        self.assertEqual(text, "> a1b2c3d4 - Jane Doe (1h ago) - feat: add inline... {unknown}")

        broken_cfg = PluginConfig(time_format="relative", inline_format="{author, {unclosed")
        self.assertEqual(format_inline_text(_sample_blame(), broken_cfg, now=now), "Jane Doe, 1h ago (a1b2c3d4)")

    def test_uncommitted_format(self):
        cfg = PluginConfig(uncommitted_text="You, Uncommitted", phantom_style=PhantomStyle(prefix="> "))
        blame = _sample_blame(commit_hash=UNCOMMITTED_HASH)
        self.assertEqual(format_inline_text(blame, cfg), "> You, Uncommitted")
        self.assertEqual(format_status_bar_text(blame, cfg), "Git Blame: You, Uncommitted")

    def test_status_bar_format_default_and_custom(self):
        now = 1700000000 + 3600
        blame = _sample_blame()

        # Default status bar format prefixes "Git Blame: " and omits phantom prefix
        default_cfg = PluginConfig(
            time_format="relative",
            phantom_style=PhantomStyle(prefix="> "),
        )
        self.assertEqual(
            format_status_bar_text(blame, default_cfg, now=now),
            "Git Blame: Jane Doe, 1h ago (a1b2c3d4)",
        )

        # Custom status bar template
        custom_cfg = PluginConfig(
            time_format="relative",
            status_bar_format="Blame: {author} [{short_hash}] {time}",
        )
        self.assertEqual(
            format_status_bar_text(blame, custom_cfg, now=now),
            "Blame: Jane Doe [a1b2c3d4] 1h ago",
        )

    def test_truncate_text_and_timestamp(self):
        self.assertEqual(truncate_text("hello", 10), "hello")
        self.assertEqual(truncate_text("hello world", 8), "hello...")
        self.assertEqual(truncate_text("abcdef", 3), "abc")
        self.assertRegex(format_timestamp(1700000000, "%Y-%m-%d %H:%M:%S"), r"^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}$")

    def test_fit_inline_text_to_width_prevents_wrap(self):
        full = "janedoe, 2026-12-15 20:30:35 (070d5968)"
        em = 8.0

        # Plenty of room -> full text with normal padding
        text, pad = fit_inline_text_to_width(
            full, avail_px=500.0, em_width=em, padding_left=24, fallback_short_hash="070d5968"
        )
        self.assertEqual(text, full)
        self.assertEqual(pad, 24)

        # Tight room -> clean truncation, no dangling '('
        text, pad = fit_inline_text_to_width(
            full, avail_px=300.0, em_width=em, padding_left=24, fallback_short_hash="070d5968"
        )
        self.assertEqual(text, "janedoe, 2026-12-15 20:30:35...")
        self.assertEqual(pad, 10)
        self.assertLessEqual(pad + estimate_display_columns(text) * em * 1.06, 300.0)

        # Very narrow room -> compact short hash
        text, pad = fit_inline_text_to_width(
            full, avail_px=90.0, em_width=em, padding_left=24, fallback_short_hash="070d5968"
        )
        self.assertEqual(text, "070d5968")
        self.assertEqual(pad, 10)

        # Tiny room -> ellipsis marker
        text, pad = fit_inline_text_to_width(
            full, avail_px=40.0, em_width=em, padding_left=24, fallback_short_hash="070d5968"
        )
        self.assertEqual(text, "...")

        # Zero room -> None (status bar fallback)
        text, _ = fit_inline_text_to_width(
            full, avail_px=10.0, em_width=em, padding_left=24, fallback_short_hash="070d5968"
        )
        self.assertIsNone(text)

    def test_truncate_commit_body_and_path(self):
        long_body = "\n".join("Line {}: {}".format(i, "x" * 40) for i in range(20))
        preview, was_trunc = truncate_commit_body(long_body, max_visual_lines=4, line_width_cols=68)
        self.assertTrue(was_trunc)
        self.assertLessEqual(len(preview.splitlines()), 4)
        self.assertTrue(preview.endswith("..."))

        # Single very long line wraps visually -> capped to max_visual_lines
        single_long = "word " * 100
        preview2, was_trunc2 = truncate_commit_body(single_long, max_visual_lines=3, line_width_cols=50)
        self.assertTrue(was_trunc2)
        self.assertLessEqual(estimate_display_columns(preview2), 150)

        # Short body is untouched
        short_preview, short_trunc = truncate_commit_body("Short note.", max_visual_lines=5)
        self.assertFalse(short_trunc)
        self.assertEqual(short_preview, "Short note.")

        # Path truncation keeps basename readable
        long_path = "src/app/service/lifecycle/very_long_directory_name/cleanup_rule.go"
        short_path = truncate_path(long_path, max_cols=48)
        self.assertTrue(short_path.startswith(".../"))
        self.assertTrue(short_path.endswith("cleanup_rule.go"))
        self.assertLessEqual(estimate_display_columns(short_path), 48)

    def test_sublime_metadata_json_files_valid_and_english_only(self):
        pkg_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        for name in (
            "Default.sublime-commands",
            "Default.sublime-keymap",
            "Main.sublime-menu",
        ):
            path = os.path.join(pkg_root, name)
            with open(path, "r", encoding="utf-8") as fh:
                parsed = json.load(fh)
            self.assertIsInstance(parsed, list, name)

        settings_path = os.path.join(pkg_root, "InlineGitBlame.sublime-settings")
        with open(settings_path, "r", encoding="utf-8") as fh:
            raw_lines = fh.readlines()
        cleaned = "\n".join(
            line for line in raw_lines if not re.match(r"^\s*//", line)
        )
        settings_data = json.loads(cleaned)
        self.assertEqual(settings_data["inline_format"], "{author}, {time} ({short_hash})")
        self.assertEqual(settings_data["time_format"], "absolute")
        self.assertEqual(settings_data["date_format"], "%Y-%m-%d %H:%M:%S")
        self.assertEqual(settings_data["display_mode"], "inline")
        self.assertEqual(settings_data["status_bar_format"], "")
        cfg = PluginConfig.from_dict(settings_data)
        self.assertTrue(cfg.enabled)
        self.assertEqual(cfg.display_mode, "inline")
        self.assertTrue(cfg.show_inline)
        self.assertFalse(cfg.show_in_status_bar)

        # Verify no CJK characters exist in any plugin source, settings, menu, or README
        cjk_re = re.compile(r"[\u4e00-\u9fff]")
        for dirpath, dirnames, filenames in os.walk(pkg_root):
            dirnames[:] = [d for d in dirnames if d not in ("tests", "__pycache__")]
            for fname in filenames:
                if fname.endswith((
                    ".py",
                    ".sublime-settings",
                    ".sublime-commands",
                    ".sublime-keymap",
                    ".sublime-menu",
                    ".md",
                )):
                    full = os.path.join(dirpath, fname)
                    with open(full, "r", encoding="utf-8") as fh:
                        content = fh.read()
                    self.assertIsNone(
                        cjk_re.search(content),
                        "Found unexpected CJK text in {}".format(full),
                    )


if __name__ == "__main__":
    unittest.main()
