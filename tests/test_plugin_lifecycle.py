import importlib
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import threading
import time
import types
import unittest


def _remove_tree(path):
    def _on_error(func, fpath, _exc):
        try:
            os.chmod(fpath, stat.S_IWRITE | stat.S_IREAD)
            func(fpath)
        except OSError:
            pass

    for _ in range(5):
        if not os.path.exists(path):
            return
        try:
            if sys.version_info >= (3, 12):
                shutil.rmtree(path, onexc=_on_error)
            else:
                shutil.rmtree(path, onerror=_on_error)
            return
        except OSError:
            time.sleep(0.05)
    shutil.rmtree(path, ignore_errors=True)


def _install_fake_sublime():
    """Install a faithful in-memory mock of sublime & sublime_plugin for lifecycle tests."""
    sublime_mod = types.ModuleType("sublime")
    plugin_mod = types.ModuleType("sublime_plugin")

    sublime_mod.LAYOUT_INLINE = 0
    sublime_mod.COOPERATE_WITH_AUTO_COMPLETE = 1
    sublime_mod.HIDE_ON_MOUSE_MOVE_AWAY = 2
    sublime_mod.HOVER_TEXT = 1
    sublime_mod.HOVER_GUTTER = 2
    sublime_mod.HOVER_MARGIN = 3

    class Region:
        def __init__(self, a, b=None):
            self.a = a
            self.b = a if b is None else b

        def empty(self):
            return self.a == self.b

        def size(self):
            return abs(self.b - self.a)

        def end(self):
            return max(self.a, self.b)

        def begin(self):
            return min(self.a, self.b)

    class Selection(list):
        def clear(self):
            super().clear()

        def add(self, region):
            self.append(region)

    class Settings:
        def __init__(self, initial=None):
            self._data = dict(initial or {})
            self._callbacks = {}

        def get(self, key, default=None):
            return self._data.get(key, default)

        def set(self, key, value):
            self._data[key] = value
            for cb in list(self._callbacks.values()):
                cb()

        def add_on_change(self, key, cb):
            self._callbacks[key] = cb

        def clear_on_change(self, key):
            self._callbacks.pop(key, None)

    class Phantom:
        def __init__(self, region, content, layout, on_navigate=None):
            self.region = region
            self.content = content
            self.layout = layout
            self.on_navigate = on_navigate

    class PhantomSet:
        def __init__(self, view, key):
            self.view = view
            self.key = key
            self.phantoms = []
            view._phantom_sets[key] = self

        def update(self, phantoms):
            self.phantoms = list(phantoms)

    class FakeView:
        _next_id = 1

        def __init__(self, window, file_path=None, content="", scratch=False):
            self._id = FakeView._next_id
            FakeView._next_id += 1
            self._window = window
            self._file_path = file_path
            self._content = content
            self._scratch = scratch
            self._read_only = False
            self._dirty = False
            self._valid = True
            self._name = ""
            self._change_count = 1
            self._settings = Settings({
                "syntax": "Packages/Python/Python.sublime-syntax",
                "font_face": "JetBrains Mono",
                "font_size": 14,
            })
            self._sel = Selection([Region(0, 0)])
            self._phantom_sets = {}
            self._popup_visible = False
            self._popup_html = ""
            self._popup_flags = 0
            self._popup_on_navigate = None
            self._popup_on_hide = None
            self._statuses = {}
            self._viewport_extent = (1242.0, 1030.0)
            self._em_width = 8.0

        def id(self):
            return self._id

        def window(self):
            return self._window

        def is_valid(self):
            return self._valid

        def is_scratch(self):
            return self._scratch

        def set_scratch(self, val):
            self._scratch = val

        def set_read_only(self, val):
            self._read_only = val

        def is_read_only(self):
            return self._read_only

        def is_dirty(self):
            return self._dirty

        def file_name(self):
            return self._file_path

        def set_name(self, name):
            self._name = name

        def name(self):
            return self._name

        def element(self):
            return None

        def settings(self):
            return self._settings

        def sel(self):
            return self._sel

        def size(self):
            return len(self._content)

        def change_count(self):
            return self._change_count

        def substr(self, region):
            return self._content[region.begin():region.end()]

        def replace(self, _edit, region, text):
            self._content = self._content[:region.begin()] + text + self._content[region.end():]
            self._change_count += 1

        def rowcol(self, pt):
            prefix = self._content[:pt]
            row = prefix.count("\n")
            last_nl = prefix.rfind("\n")
            col = pt if last_nl == -1 else pt - last_nl - 1
            return (row, col)

        def text_point(self, row, col):
            lines = self._content.splitlines(keepends=True)
            offset = sum(len(line) for line in lines[:row])
            return min(len(self._content), offset + col)

        def line(self, pt):
            start = self._content.rfind("\n", 0, pt)
            start = 0 if start == -1 else start + 1
            end = self._content.find("\n", pt)
            end = len(self._content) if end == -1 else end
            return Region(start, end)

        def show_popup(
            self,
            content,
            flags=0,
            location=-1,
            max_width=320,
            max_height=240,
            on_navigate=None,
            on_hide=None,
        ):
            self._popup_visible = True
            self._popup_html = content
            self._popup_flags = flags
            self._popup_on_navigate = on_navigate
            self._popup_on_hide = on_hide

        def update_popup(self, content):
            if self._popup_visible:
                self._popup_html = content

        def hide_popup(self):
            was_visible = self._popup_visible
            self._popup_visible = False
            if was_visible and self._popup_on_hide:
                self._popup_on_hide()

        def is_popup_visible(self):
            return self._popup_visible

        def assign_syntax(self, syn_path):
            self._settings._data["syntax"] = syn_path

        def show(self, _pt):
            pass

        def viewport_position(self):
            return (0.0, 0.0)

        def set_viewport_position(self, _xy, _animate=True):
            pass

        def set_status(self, key, value):
            self._statuses[key] = value

        def erase_status(self, key):
            self._statuses.pop(key, None)

        def viewport_extent(self):
            return self._viewport_extent

        def em_width(self):
            return self._em_width

        def text_to_layout(self, pt):
            row, col = self.rowcol(pt)
            return (col * self._em_width, row * 18.0)

        def run_command(self, cmd, args=None):
            if cmd == "inline_git_blame_set_view_content":
                self.replace(None, Region(0, self.size()), (args or {}).get("content", ""))

    class FakeWindow:
        def __init__(self):
            self._views = []
            self._active = None

        def views(self):
            return list(self._views)

        def active_view(self):
            return self._active

        def new_file(self):
            v = FakeView(self, scratch=False)
            self._views.append(v)
            self._active = v
            return v

        def focus_view(self, view):
            self._active = view

        def add_view(self, view):
            self._views.append(view)
            self._active = view

    state = {
        "settings": Settings({
            "debounce_ms": 0,
            "enabled": True,
        }),
        "prefs": Settings({
            "font_face": "JetBrains Mono",
            "font_size": 14,
        }),
        "windows": [],
        "clipboard": "",
        "status": [],
        "timers": [],
    }

    def load_settings(name):
        if name == "Preferences.sublime-settings":
            return state["prefs"]
        return state["settings"]

    def windows():
        return list(state["windows"])

    def active_window():
        return state["windows"][0] if state["windows"] else None

    def set_clipboard(text):
        state["clipboard"] = text

    def status_message(msg):
        state["status"].append(msg)

    def set_timeout(cb, delay_ms=0):
        if delay_ms <= 0:
            cb()
        else:
            t = threading.Timer(delay_ms / 1000.0, cb)
            t.daemon = True
            state["timers"].append(t)
            t.start()

    def set_timeout_async(cb, delay_ms=0):
        t = threading.Timer(max(0.0, delay_ms / 1000.0), cb)
        t.daemon = True
        state["timers"].append(t)
        t.start()

    sublime_mod.Region = Region
    sublime_mod.Phantom = Phantom
    sublime_mod.PhantomSet = PhantomSet
    sublime_mod.Settings = Settings
    sublime_mod.View = FakeView
    sublime_mod.Window = FakeWindow
    sublime_mod.Edit = object
    sublime_mod.load_settings = load_settings
    sublime_mod.windows = windows
    sublime_mod.active_window = active_window
    sublime_mod.set_clipboard = set_clipboard
    sublime_mod.status_message = status_message
    sublime_mod.set_timeout = set_timeout
    sublime_mod.set_timeout_async = set_timeout_async

    class EventListener:
        pass

    class ApplicationCommand:
        pass

    class TextCommand:
        def __init__(self, view=None):
            self.view = view

    plugin_mod.EventListener = EventListener
    plugin_mod.ApplicationCommand = ApplicationCommand
    plugin_mod.TextCommand = TextCommand

    sys.modules["sublime"] = sublime_mod
    sys.modules["sublime_plugin"] = plugin_mod
    return sublime_mod, FakeView, FakeWindow, state


def _wait_until(predicate, timeout=3.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.02)
    return False


class TestPluginLifecycle(unittest.TestCase):
    def setUp(self):
        self.sublime_mod, self.FakeView, self.FakeWindow, self.state = _install_fake_sublime()

        pkg_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        parent_dir = os.path.dirname(pkg_root)
        if parent_dir not in sys.path:
            sys.path.insert(0, parent_dir)

        pkg_name = os.path.basename(pkg_root)
        for mod_name in list(sys.modules.keys()):
            if mod_name == pkg_name or mod_name.startswith(pkg_name + "."):
                del sys.modules[mod_name]

        self.plugin = importlib.import_module(pkg_name + ".plugin")

        self.tmpdir_path = tempfile.mkdtemp(prefix="igb_life_test_")
        self.repo = os.path.realpath(self.tmpdir_path)
        env = os.environ.copy()
        env.update({
            "GIT_AUTHOR_NAME": "Jane Doe",
            "GIT_AUTHOR_EMAIL": "jane@example.com",
            "GIT_COMMITTER_NAME": "Jane Doe",
            "GIT_COMMITTER_EMAIL": "jane@example.com",
            "GIT_AUTHOR_DATE": "1700000000 +0800",
            "GIT_COMMITTER_DATE": "1700000000 +0800",
        })
        subprocess.run(["git", "init", "-b", "main"], cwd=self.repo, env=env, check=True, stdout=subprocess.DEVNULL)
        self.file_path = os.path.join(self.repo, "demo.py")
        self.content = "def greet():\n    return 'hi'\n"
        with open(self.file_path, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(self.content)
        subprocess.run(["git", "add", "demo.py"], cwd=self.repo, env=env, check=True)
        subprocess.run(
            ["git", "commit", "-m", "feat: add greet\n\nBody details here."],
            cwd=self.repo,
            env=env,
            check=True,
            stdout=subprocess.DEVNULL,
        )
        self.commit_hash = subprocess.check_output(
            ["git", "rev-parse", "HEAD"], cwd=self.repo
        ).decode().strip()

        self.win = self.FakeWindow()
        self.view = self.FakeView(self.win, file_path=self.file_path, content=self.content)
        self.win.add_view(self.view)
        self.state["windows"].append(self.win)

    def tearDown(self):
        for t in self.state.get("timers", []):
            t.cancel()
        ctrl = getattr(self.plugin, "_controller", None)
        if ctrl is not None:
            ctrl.shutdown(wait=True)
            self.plugin._controller = None
        else:
            self.plugin.plugin_unloaded()
        _remove_tree(self.tmpdir_path)

    def test_end_to_end_phantom_font_popup_copy_and_diff(self):
        self.plugin.plugin_loaded()

        ps_key = self.plugin.PHANTOM_KEY
        ok = _wait_until(
            lambda: ps_key in self.view._phantom_sets
            and len(self.view._phantom_sets[ps_key].phantoms) == 1
        )
        self.assertTrue(ok, "Expected inline blame phantom to render")

        phantom = self.view._phantom_sets[ps_key].phantoms[0]
        expected_ts = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(1700000000))
        self.assertIn("Jane Doe, {} ({})".format(expected_ts, self.commit_hash[:8]), phantom.content)
        self.assertIn('font-family: "JetBrains Mono", monospace;', phantom.content)
        self.assertIn("font-size: 1rem;", phantom.content)
        self.assertIn('href="action:show_detail"', phantom.content)
        self.assertEqual(phantom.region.begin(), len("def greet():"))

        # Clicking phantom opens commit detail popup and loads full detail
        phantom.on_navigate("action:show_detail")
        self.assertTrue(self.view.is_popup_visible())
        self.assertIn(self.commit_hash[:8], self.view._popup_html)

        loaded = _wait_until(lambda: "Body details here." in self.view._popup_html)
        self.assertTrue(loaded)
        self.assertIn("demo.py", self.view._popup_html)

        # Copy full & short hash
        self.view._popup_on_navigate("action:copy_hash")
        self.assertEqual(self.state["clipboard"], self.commit_hash)
        self.assertIn("Copied full hash", self.view._popup_html)

        self.view._popup_on_navigate("action:copy_short_hash")
        self.assertEqual(self.state["clipboard"], self.commit_hash[:8])

        # Open commit diff -> opens collapsible Commit Detail view (collapsed by default!)
        self.view._popup_on_navigate("action:commit_diff")
        self.assertFalse(self.view.is_popup_visible())

        self.assertTrue(_wait_until(lambda: len(self.win.views()) == 2))
        commit_view = self.win.views()[1]
        self.assertTrue(commit_view.is_scratch())
        self.assertTrue(commit_view.is_read_only())
        self.assertTrue(commit_view.settings().get(self.plugin.COMMIT_VIEW_SETTING_KEY))
        self.assertEqual(commit_view.settings().get("syntax"), self.plugin.DIFF_SYNTAX)
        self.assertIn("Changed Files (1)", commit_view._content)
        self.assertIn("[>] A  demo.py", commit_view._content)
        # Collapsed by default: diff hunks are NOT shown yet
        self.assertNotIn("+def greet():", commit_view._content)

        # Clicking [Expand] phantom loads & expands demo.py's diff inline
        commit_ps = commit_view._phantom_sets[self.plugin.COMMIT_PHANTOM_KEY]
        self.assertEqual(len(commit_ps.phantoms), 2)  # toolbar + 1 file row
        file_phantom = commit_ps.phantoms[1]
        self.assertIn('href="action:toggle:0">Expand</a>', file_phantom.content)
        file_phantom.on_navigate("action:toggle:0")
        self.assertTrue(_wait_until(lambda: "+def greet():" in commit_view._content))
        self.assertIn("[v] A  demo.py", commit_view._content)

        # Pressing Enter inside expanded file diff collapses it back
        session = self.plugin.get_controller()._get_commit_session(commit_view)
        end_row = session.file_line_ranges[0][1]
        end_pt = commit_view.text_point(end_row, 0)
        commit_view._sel.clear()
        commit_view._sel.add(self.sublime_mod.Region(end_pt, end_pt))
        self.plugin.get_controller().toggle_commit_file_at_cursor(commit_view)
        self.assertIn("[>] A  demo.py", commit_view._content)
        self.assertNotIn("+def greet():", commit_view._content)

        # Expand All & Collapse All toolbar actions
        commit_ps.phantoms[0].on_navigate("action:expand_all")
        self.assertTrue(_wait_until(lambda: "+def greet():" in commit_view._content))
        commit_ps.phantoms[0].on_navigate("action:collapse_all")
        self.assertNotIn("+def greet():", commit_view._content)

        # Re-opening same Commit Diff reuses existing tab
        self.plugin.get_controller().open_commit_diff(self.view, self.repo, self.commit_hash)
        time.sleep(0.08)
        self.assertEqual(len(self.win.views()), 2)

        # Open Tab action on file opens dedicated single-file diff tab
        commit_ps.phantoms[1].on_navigate("action:open_tab:0")
        self.assertTrue(_wait_until(lambda: len(self.win.views()) == 3))
        file_diff_view = self.win.views()[2]
        self.assertIn("demo.py", file_diff_view.name())
        self.assertIn("+def greet():", file_diff_view._content)

        # Diagnostics
        diag = self.plugin.get_controller().collect_diagnostics(self.view)
        self.assertTrue(diag["enabled"])
        self.assertEqual(diag["active_view"]["font_face"], "JetBrains Mono")
        self.assertEqual(diag["active_view"]["current_blame_author"], "Jane Doe")
        self.assertIn(expected_ts, diag["active_view"]["live_blame_preview"])

    def test_hover_on_phantom_opens_popup_without_hijacking_code_hover(self):
        self.plugin.plugin_loaded()
        ps_key = self.plugin.PHANTOM_KEY
        self.assertTrue(_wait_until(
            lambda: ps_key in self.view._phantom_sets and len(self.view._phantom_sets[ps_key].phantoms) == 1
        ))

        ctrl = self.plugin.get_controller()
        line_end = len("def greet():")

        # Hovering over code symbol (col 4) must NOT open blame popup (preserve LSP hover)
        ctrl.on_hover(self.view, 4, self.sublime_mod.HOVER_TEXT)
        self.assertFalse(self.view.is_popup_visible())

        # Hovering over another line's EOL must NOT open popup
        line2_end = len("def greet():\n    return 'hi'")
        ctrl.on_hover(self.view, line2_end, self.sublime_mod.HOVER_TEXT)
        self.assertFalse(self.view.is_popup_visible())

        # Hovering over gutter must NOT open popup
        ctrl.on_hover(self.view, line_end, self.sublime_mod.HOVER_GUTTER)
        self.assertFalse(self.view.is_popup_visible())

        # Hovering over active line's right margin / inline phantom (HOVER_MARGIN) MUST open popup
        ctrl.on_hover(self.view, line_end, self.sublime_mod.HOVER_MARGIN)
        self.assertTrue(self.view.is_popup_visible())
        self.assertTrue(bool(self.view._popup_flags & self.sublime_mod.HIDE_ON_MOUSE_MOVE_AWAY))
        self.assertIn(self.commit_hash[:8], self.view._popup_html)

        # Hovering at line_end with HOVER_TEXT also works
        self.view.hide_popup()
        ctrl.on_hover(self.view, line_end, self.sublime_mod.HOVER_TEXT)
        self.assertTrue(self.view.is_popup_visible())

    def test_vim_normal_mode_eol_does_not_auto_open_popup(self):
        self.plugin.plugin_loaded()
        ps_key = self.plugin.PHANTOM_KEY
        self.assertTrue(_wait_until(
            lambda: ps_key in self.view._phantom_sets and len(self.view._phantom_sets[ps_key].phantoms) == 1
        ))

        ctrl = self.plugin.get_controller()
        line_end = len("def greet():")

        # Vim Normal mode cursor at EOL must NOT auto-open popup
        self.view.settings().set("command_mode", True)
        self.view._sel.clear()
        self.view._sel.add(self.sublime_mod.Region(line_end - 1, line_end))
        ctrl.on_selection_modified(self.view)
        time.sleep(0.06)
        self.assertFalse(self.view.is_popup_visible())

        # Mouse hover over the inline phantom still opens popup in Vim mode
        ctrl.on_hover(self.view, line_end, self.sublime_mod.HOVER_TEXT)
        self.assertTrue(self.view.is_popup_visible())
        self.assertTrue(bool(self.view._popup_flags & self.sublime_mod.HIDE_ON_MOUSE_MOVE_AWAY))

    def test_word_wrap_long_line_truncates_or_uses_status_bar_instead_of_wrapping(self):
        self.view._settings._data["word_wrap"] = "true"
        self.view._settings._data["wrap_width"] = 120
        # Make viewport narrow enough so line 1 (12 cols = 96px) + full text exceeds wrap_limit (360px)
        self.view._viewport_extent = (360.0, 600.0)

        self.plugin.plugin_loaded()
        ps_key = self.plugin.PHANTOM_KEY
        self.assertTrue(_wait_until(
            lambda: ps_key in self.view._phantom_sets and len(self.view._phantom_sets[ps_key].phantoms) == 1
        ))
        phantom = self.view._phantom_sets[ps_key].phantoms[0]
        self.assertIn("...", phantom.content)
        self.assertNotIn(self.plugin.STATUS_KEY, self.view._statuses)

        # Ultra-narrow viewport -> omits phantom and falls back to status bar
        self.view._viewport_extent = (110.0, 600.0)
        self.plugin.get_controller().schedule_blame(self.view, force=True)
        self.assertTrue(_wait_until(lambda: self.plugin.STATUS_KEY in self.view._statuses))
        self.assertEqual(len(self.view._phantom_sets[ps_key].phantoms), 0)
        self.assertIn("Git Blame: Jane Doe,", self.view._statuses[self.plugin.STATUS_KEY])

    def test_toggle_multi_cursor_and_unload_cleanup(self):
        self.plugin.plugin_loaded()
        ps_key = self.plugin.PHANTOM_KEY
        self.assertTrue(_wait_until(
            lambda: ps_key in self.view._phantom_sets and len(self.view._phantom_sets[ps_key].phantoms) == 1
        ))

        self.plugin.get_controller().toggle_global()
        self.assertEqual(len(self.view._phantom_sets[ps_key].phantoms), 0)

        self.plugin.get_controller().toggle_global()
        self.assertTrue(_wait_until(lambda: len(self.view._phantom_sets[ps_key].phantoms) == 1))

        self.view._sel.add(self.sublime_mod.Region(5, 5))
        self.plugin.get_controller().schedule_blame(self.view)
        self.assertEqual(len(self.view._phantom_sets[ps_key].phantoms), 0)

        self.view._sel.clear()
        self.view._sel.add(self.sublime_mod.Region(14, 14))
        self.plugin.get_controller().schedule_blame(self.view)
        self.assertTrue(_wait_until(lambda: len(self.view._phantom_sets[ps_key].phantoms) == 1))

        self.plugin.plugin_unloaded()
        self.assertEqual(len(self.view._phantom_sets[ps_key].phantoms), 0)


if __name__ == "__main__":
    unittest.main()
