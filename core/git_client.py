"""Production-grade Git subprocess client for blame, commit detail, and diff."""

import os
import re
import shutil
import subprocess
import sys
import threading
import time
from typing import Any, Dict, List, Optional, Sequence, Tuple

from .cache import TTLLRUCache
from .models import BlameInfo, CommitDetail, DiffResult, FileChange

_FALLBACK_GIT_PATHS_UNIX = (
    "/opt/homebrew/bin/git",
    "/usr/local/bin/git",
    "/usr/bin/git",
)

_FALLBACK_GIT_PATHS_WIN = (
    r"C:\Program Files\Git\cmd\git.exe",
    r"C:\Program Files (x86)\Git\cmd\git.exe",
)


def _to_posix_path(path: str) -> str:
    return path.replace("\\", "/")


class GitError(Exception):
    """Raised when a Git command fails unexpectedly."""


class CancelToken:
    """Thread-safe cooperative cancellation token for in-flight git commands."""

    def __init__(self) -> None:
        self._event = threading.Event()

    def cancel(self) -> None:
        self._event.set()

    @property
    def is_cancelled(self) -> bool:
        return self._event.is_set()


def resolve_git_executable(configured: str = "git") -> Optional[str]:
    if configured and os.path.isabs(configured):
        return configured if os.access(configured, os.X_OK) else None

    found = shutil.which(configured or "git")
    if found:
        return found

    if configured in ("", "git", "git.exe"):
        candidates = _FALLBACK_GIT_PATHS_WIN if sys.platform == "win32" else _FALLBACK_GIT_PATHS_UNIX
        for candidate in candidates:
            if os.path.isfile(candidate) and os.access(candidate, os.X_OK):
                return candidate
    return None


def parse_porcelain_blame(output: str, requested_line: int) -> Optional[BlameInfo]:
    """Parse `git blame -L n,n --porcelain` stdout into a BlameInfo object."""
    lines = output.splitlines()
    if not lines:
        return None

    header_parts = lines[0].split()
    if len(header_parts) < 3:
        return None

    commit_hash = header_parts[0]
    if len(commit_hash) < 40:
        return None

    try:
        orig_line_no = int(header_parts[1])
        final_line_no = int(header_parts[2])
    except ValueError:
        orig_line_no = requested_line
        final_line_no = requested_line

    fields: Dict[str, str] = {}
    for line in lines[1:]:
        if line.startswith("\t"):
            break
        if " " in line:
            key, val = line.split(" ", 1)
            fields[key] = val
        else:
            fields[line] = ""

    def _int_field(name: str, default: int = 0) -> int:
        try:
            return int(fields.get(name, default))
        except (TypeError, ValueError):
            return default

    author_mail = fields.get("author-mail", "").strip()
    if author_mail.startswith("<") and author_mail.endswith(">"):
        author_mail = author_mail[1:-1]

    return BlameInfo(
        commit_hash=commit_hash,
        author=fields.get("author", "Unknown"),
        author_mail=author_mail,
        author_time=_int_field("author-time", 0),
        author_tz=fields.get("author-tz", ""),
        committer=fields.get("committer", ""),
        committer_time=_int_field("committer-time", 0),
        summary=fields.get("summary", ""),
        filename=fields.get("filename", ""),
        line_no=final_line_no,
        orig_line_no=orig_line_no,
    )


def _parse_name_status_z(raw: bytes) -> List[Tuple[str, str, Optional[str]]]:
    """Parse NUL-delimited `git diff-tree --name-status -z` output."""
    tokens = [t.decode("utf-8", errors="replace") for t in raw.split(b"\x00") if t]
    results: List[Tuple[str, str, Optional[str]]] = []
    i = 0
    while i < len(tokens):
        status = tokens[i].lstrip("\r\n")
        i += 1
        if not status:
            continue
        code = status[0].upper()
        if code in ("R", "C"):
            if i + 1 < len(tokens):
                old_path = tokens[i]
                new_path = tokens[i + 1]
                results.append((code, new_path, old_path))
                i += 2
        else:
            if i < len(tokens):
                path = tokens[i]
                results.append((code, path, None))
                i += 1
    return results


def _parse_numstat_z(raw: bytes) -> Dict[str, Tuple[Optional[int], Optional[int], bool]]:
    """Parse NUL-delimited `git diff-tree --numstat -z` output."""
    parts = raw.split(b"\x00")
    stats: Dict[str, Tuple[Optional[int], Optional[int], bool]] = {}
    i = 0
    while i < len(parts):
        chunk = parts[i]
        i += 1
        if not chunk:
            continue
        text = chunk.decode("utf-8", errors="replace").lstrip("\r\n")
        # Normal entry: "<ins>\t<del>\t<path>"
        # Rename entry in -z mode: "<ins>\t<del>\t" followed by old_path, new_path in next two NUL tokens
        cols = text.split("\t", 2)
        if len(cols) < 3:
            continue
        ins_s, del_s, path = cols[0].strip(), cols[1].strip(), cols[2]
        if path == "":
            # Rename entry: consume old_path and new_path
            if i + 1 < len(parts):
                path = parts[i + 1].decode("utf-8", errors="replace")
                i += 2
            else:
                continue

        if ins_s == "-" or del_s == "-":
            stats[path] = (None, None, True)
        else:
            try:
                stats[path] = (int(ins_s), int(del_s), False)
            except ValueError:
                stats[path] = (None, None, False)
    return stats


def _stat_sig(path: str) -> Optional[Tuple[int, int]]:
    try:
        st = os.stat(path)
        return (st.st_mtime_ns, st.st_size)
    except OSError:
        return None


def get_repo_state_signature(git_dir: str) -> str:
    """Fast filesystem-only signature of repo HEAD + index state to auto-invalidate caches."""
    sigs: List[str] = []
    head_path = os.path.join(git_dir, "HEAD")
    head_sig = _stat_sig(head_path)
    sigs.append(str(head_sig))

    index_sig = _stat_sig(os.path.join(git_dir, "index"))
    sigs.append(str(index_sig))

    # Determine common git dir (for worktrees)
    common_dir = git_dir
    commondir_file = os.path.join(git_dir, "commondir")
    try:
        with open(commondir_file, "r", encoding="utf-8", errors="replace") as fh:
            rel_common = fh.read().strip()
            if rel_common:
                common_dir = os.path.normpath(os.path.join(git_dir, rel_common))
    except OSError:
        pass

    sigs.append(str(_stat_sig(os.path.join(common_dir, "packed-refs"))))

    try:
        with open(head_path, "r", encoding="utf-8", errors="replace") as fh:
            head_content = fh.read().strip()
        if head_content.startswith("ref:"):
            ref_name = head_content[4:].strip()
            sigs.append(ref_name)
            ref_path = os.path.join(common_dir, *ref_name.split("/"))
            sigs.append(str(_stat_sig(ref_path)))
            try:
                with open(ref_path, "r", encoding="utf-8", errors="replace") as ref_fh:
                    sigs.append(ref_fh.read(64).strip())
            except OSError:
                pass
        else:
            sigs.append(head_content[:40])
    except OSError:
        pass

    return "|".join(sigs)


_DIFF_GIT_RE = re.compile(r"^diff --git ", re.MULTILINE)


def _extract_patch_paths(block: str) -> Tuple[Optional[str], Optional[str]]:
    """Extract (old_path, new_path) from a single `diff --git` block."""
    lines = block.splitlines()
    if not lines:
        return None, None

    header = lines[0]
    old_path: Optional[str] = None
    new_path: Optional[str] = None

    # Inspect metadata lines right below `diff --git` (most reliable for paths with spaces/renames)
    for line in lines[1:12]:
        if line.startswith("@@ "):
            break
        if line.startswith("rename from "):
            old_path = line[len("rename from "):].strip().strip('"')
        elif line.startswith("rename to "):
            new_path = line[len("rename to "):].strip().strip('"')
        elif line.startswith("--- a/"):
            old_path = line[len("--- a/"):].strip().strip('"')
        elif line.startswith("+++ b/"):
            new_path = line[len("+++ b/"):].strip().strip('"')
        elif line.startswith("Binary files "):
            # e.g. Binary files a/foo.bin and b/foo.bin differ
            m_bin = re.match(r"^Binary files (?:a/(.+)|/dev/null) and (?:b/(.+)|/dev/null) differ$", line)
            if m_bin:
                if m_bin.group(1) and not old_path:
                    old_path = m_bin.group(1)
                if m_bin.group(2) and not new_path:
                    new_path = m_bin.group(2)

    if new_path or old_path:
        return old_path, new_path or old_path

    # Fallback: parse `diff --git a/<path> b/<path>`
    rest = header[len("diff --git "):]
    if rest.startswith("a/"):
        rest_no_a = rest[2:]
        idx = rest_no_a.rfind(" b/")
        if idx != -1:
            p_old = rest_no_a[:idx].strip('"')
            p_new = rest_no_a[idx + 3:].strip('"')
            return p_old, p_new
    return None, None


def split_commit_patch_by_file(raw_patch: str) -> Dict[str, str]:
    """Split a multi-file `git show --patch` output into `{path: file_patch}`."""
    matches = list(_DIFF_GIT_RE.finditer(raw_patch))
    if not matches:
        return {}

    patches: Dict[str, str] = {}
    for idx, match in enumerate(matches):
        start = match.start()
        end = matches[idx + 1].start() if idx + 1 < len(matches) else len(raw_patch)
        block = raw_patch[start:end]
        old_p, new_p = _extract_patch_paths(block)
        if new_p:
            patches[new_p] = block
        if old_p and old_p not in patches:
            patches[old_p] = block
    return patches


class GitClient:
    """Thread-safe Git client with repo caching, cancellation, and size bounds."""

    def __init__(self, git_executable: str = "git") -> None:
        self._configured_git = git_executable
        self._resolved_git: Optional[str] = resolve_git_executable(git_executable)
        self._repo_cache: TTLLRUCache[str, Optional[Tuple[str, str]]] = TTLLRUCache(
            max_size=256,
            default_ttl=60.0,
        )
        self._detail_cache: TTLLRUCache[Tuple[str, str], CommitDetail] = TTLLRUCache(
            max_size=256,
            default_ttl=600.0,
        )
        self._blame_cache: TTLLRUCache[Tuple[Any, ...], Optional[BlameInfo]] = TTLLRUCache(
            max_size=1024,
            default_ttl=60.0,
        )
        self._patch_cache: TTLLRUCache[Tuple[str, str, str], str] = TTLLRUCache(
            max_size=512,
            default_ttl=600.0,
        )

    def update_executable(self, git_executable: str) -> None:
        if git_executable != self._configured_git:
            self._configured_git = git_executable
            self._resolved_git = resolve_git_executable(git_executable)

    @property
    def git_path(self) -> Optional[str]:
        if self._resolved_git is None:
            self._resolved_git = resolve_git_executable(self._configured_git)
        return self._resolved_git

    def clear_caches(self) -> None:
        self._repo_cache.clear()
        self._blame_cache.clear()
        self._detail_cache.clear()
        self._patch_cache.clear()

    def invalidate_file(self, file_path: str) -> None:
        norm = os.path.realpath(file_path)
        self._blame_cache.delete_where(lambda key: len(key) > 0 and key[0] == norm)

    def _build_env(self) -> Dict[str, str]:
        env = os.environ.copy()
        env["GIT_OPTIONAL_LOCKS"] = "0"
        env["GIT_TERMINAL_PROMPT"] = "0"
        env["LC_MESSAGES"] = "C"
        return env

    def _run_git(
        self,
        args: Sequence[str],
        cwd: str,
        *,
        timeout: float = 3.0,
        stdin_bytes: Optional[bytes] = None,
        max_stdout_bytes: Optional[int] = None,
        cancel_token: Optional[CancelToken] = None,
    ) -> Tuple[int, bytes, bytes, bool]:
        git_bin = self.git_path
        if not git_bin:
            raise GitError("Git executable not found: {}".format(self._configured_git))

        cmd = [
            git_bin,
            "--no-pager",
            "-c",
            "core.quotepath=false",
            "-c",
            "color.ui=false",
            "-c",
            "log.showSignature=false",
        ] + list(args)
        kwargs: Dict[str, object] = {
            "cwd": cwd,
            "env": self._build_env(),
            "stdin": subprocess.PIPE if stdin_bytes is not None else subprocess.DEVNULL,
            "stdout": subprocess.PIPE,
            "stderr": subprocess.PIPE,
        }
        if sys.platform == "win32":
            kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)

        try:
            proc = subprocess.Popen(cmd, **kwargs)  # type: ignore[arg-type]
        except OSError as exc:
            raise GitError("Failed to start git process: {}".format(exc))
        truncated = False

        if max_stdout_bytes is None:
            return self._communicate_with_cancel(proc, stdin_bytes, timeout, cancel_token)

        # Streaming read with byte cap (used for large diffs)
        assert proc.stdout is not None
        assert proc.stderr is not None
        stdout_chunks: List[bytes] = []
        stderr_chunks: List[bytes] = []
        total_read = 0
        deadline = time.monotonic() + timeout

        def _drain_stderr() -> None:
            try:
                while True:
                    chunk = proc.stderr.read(4096)  # type: ignore[union-attr]
                    if not chunk:
                        break
                    if sum(len(c) for c in stderr_chunks) < 65536:
                        stderr_chunks.append(chunk)
            except Exception:
                pass

        stderr_thread = threading.Thread(target=_drain_stderr, daemon=True)
        stderr_thread.start()

        try:
            if stdin_bytes is not None and proc.stdin is not None:
                try:
                    proc.stdin.write(stdin_bytes)
                except BrokenPipeError:
                    pass
                finally:
                    proc.stdin.close()

            while True:
                if cancel_token and cancel_token.is_cancelled:
                    proc.kill()
                    proc.wait()
                    return -1, b"", b"cancelled", False
                if time.monotonic() > deadline:
                    proc.kill()
                    proc.wait()
                    raise GitError("Git command timed out after {:.1f}s".format(timeout))

                remaining = (max_stdout_bytes + 1) - total_read
                chunk = proc.stdout.read(min(16384, max(1, remaining)))
                if not chunk:
                    break
                stdout_chunks.append(chunk)
                total_read += len(chunk)
                if total_read > max_stdout_bytes:
                    truncated = True
                    proc.kill()
                    break

            wait_left = max(0.1, deadline - time.monotonic())
            try:
                proc.wait(timeout=wait_left)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()
                raise GitError("Git command timed out after {:.1f}s".format(timeout))
        finally:
            if proc.poll() is None:
                try:
                    proc.kill()
                    proc.wait(timeout=0.5)
                except Exception:
                    pass
            try:
                proc.stdout.close()
            except Exception:
                pass
            stderr_thread.join(timeout=0.5)
            try:
                proc.stderr.close()
            except Exception:
                pass

        raw_out = b"".join(stdout_chunks)
        if truncated:
            raw_out = raw_out[:max_stdout_bytes]
        returncode = 0 if truncated else (proc.returncode if proc.returncode is not None else -1)
        return returncode, raw_out, b"".join(stderr_chunks), truncated

    def _communicate_with_cancel(
        self,
        proc: subprocess.Popen,
        stdin_bytes: Optional[bytes],
        timeout: float,
        cancel_token: Optional[CancelToken],
    ) -> Tuple[int, bytes, bytes, bool]:
        if cancel_token is None:
            try:
                out, err = proc.communicate(input=stdin_bytes, timeout=timeout)
                return proc.returncode, out, err, False
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.communicate()
                raise GitError("Git command timed out after {:.1f}s".format(timeout))

        # Cooperative cancellation watcher
        result_box: Dict[str, object] = {}

        def _worker() -> None:
            try:
                out, err = proc.communicate(input=stdin_bytes)
                result_box["rc"] = proc.returncode
                result_box["out"] = out
                result_box["err"] = err
            except Exception as exc:
                result_box["exc"] = exc

        worker = threading.Thread(target=_worker, daemon=True)
        worker.start()

        deadline = time.monotonic() + timeout
        while worker.is_alive():
            if cancel_token.is_cancelled:
                try:
                    proc.kill()
                except OSError:
                    pass
                worker.join(timeout=0.5)
                return -1, b"", b"cancelled", False
            if time.monotonic() > deadline:
                try:
                    proc.kill()
                except OSError:
                    pass
                worker.join(timeout=0.5)
                raise GitError("Git command timed out after {:.1f}s".format(timeout))
            worker.join(timeout=0.05)

        if "exc" in result_box:
            raise GitError(str(result_box["exc"]))
        return (
            int(result_box.get("rc", -1)),  # type: ignore[arg-type]
            bytes(result_box.get("out", b"")),  # type: ignore[arg-type]
            bytes(result_box.get("err", b"")),  # type: ignore[arg-type]
            False,
        )

    def find_repo(self, path: str, timeout: float = 2.0) -> Optional[Tuple[str, str]]:
        """Return (repo_root, git_dir) for a file or directory path, or None if not in Git."""
        dir_path = path if os.path.isdir(path) else os.path.dirname(path)
        if not dir_path or not os.path.isdir(dir_path):
            return None

        real_dir = os.path.realpath(dir_path)
        found, cached = self._repo_cache.lookup(real_dir)
        if found:
            return cached

        try:
            rc, out, _, _ = self._run_git(
                ["rev-parse", "--show-toplevel", "--git-dir"],
                cwd=real_dir,
                timeout=timeout,
            )
        except (GitError, OSError):
            return None

        if rc != 0:
            self._repo_cache.set(real_dir, None, ttl=30.0)
            return None

        lines = out.decode("utf-8", errors="replace").splitlines()
        if len(lines) < 2:
            self._repo_cache.set(real_dir, None, ttl=30.0)
            return None

        repo_root = os.path.realpath(lines[0].strip())
        raw_git_dir = lines[1].strip()
        if not os.path.isabs(raw_git_dir):
            raw_git_dir = os.path.join(real_dir, raw_git_dir)
        git_dir = os.path.realpath(raw_git_dir)

        result = (repo_root, git_dir)
        self._repo_cache.set(real_dir, result, ttl=120.0)
        return result

    def blame_line(
        self,
        file_path: str,
        line_no: int,
        *,
        change_count: int = 0,
        dirty_content: Optional[bytes] = None,
        blame_args: Sequence[str] = (),
        timeout: float = 3.0,
        cancel_token: Optional[CancelToken] = None,
    ) -> Optional[BlameInfo]:
        if line_no < 1 or not file_path or not os.path.isfile(file_path):
            return None

        repo = self.find_repo(file_path, timeout=min(timeout, 2.0))
        if not repo:
            return None
        repo_root, git_dir = repo

        real_file = os.path.realpath(file_path)
        try:
            rel_path = _to_posix_path(os.path.relpath(real_file, repo_root))
        except ValueError:
            return None
        if rel_path.startswith(".."):
            return None

        repo_sig = get_repo_state_signature(git_dir)
        cache_key = (
            real_file,
            repo_sig,
            change_count,
            line_no,
            tuple(blame_args),
            dirty_content is not None,
        )
        found, cached = self._blame_cache.lookup(cache_key)
        if found:
            return cached

        args = [
            "blame",
            "-L",
            "{},{}".format(line_no, line_no),
            "--porcelain",
        ]
        args.extend(blame_args)
        if dirty_content is not None:
            args.extend(["--contents", "-"])
        args.extend(["--", rel_path])

        rc, out, _, _ = self._run_git(
            args,
            cwd=repo_root,
            timeout=timeout,
            stdin_bytes=dirty_content,
            cancel_token=cancel_token,
        )
        if cancel_token and cancel_token.is_cancelled:
            return None
        if rc != 0:
            # Untracked file or line past EOF: cache negative result briefly
            self._blame_cache.set(cache_key, None, ttl=10.0)
            return None

        info = parse_porcelain_blame(out.decode("utf-8", errors="replace"), line_no)
        self._blame_cache.set(cache_key, info, ttl=60.0)
        return info

    def get_commit_detail(
        self,
        repo_root: str,
        commit_hash: str,
        *,
        timeout: float = 5.0,
    ) -> CommitDetail:
        cache_key = (os.path.realpath(repo_root), commit_hash)
        found, cached = self._detail_cache.lookup(cache_key)
        if found and cached is not None:
            return cached

        fmt = "%H%x1f%an%x1f%ae%x1f%at%x1f%ad%x1f%cn%x1f%ce%x1f%ct%x1f%P%x1f%s%x1f%b"
        rc, meta_out, meta_err, _ = self._run_git(
            ["show", "--no-patch", "--date=format:%z", "--format=" + fmt, commit_hash],
            cwd=repo_root,
            timeout=timeout,
        )
        if rc != 0:
            raise GitError(
                meta_err.decode("utf-8", errors="replace").strip()
                or "Failed to inspect commit {}".format(commit_hash[:8])
            )

        meta_text = meta_out.decode("utf-8", errors="replace")
        fields = meta_text.split("\x1f", 10)
        if len(fields) < 11:
            raise GitError("Unexpected git show metadata output")

        (
            full_hash,
            author,
            author_mail,
            author_time_s,
            author_tz,
            committer,
            committer_mail,
            committer_time_s,
            parents_s,
            subject,
            body,
        ) = fields

        def _to_int(val: str) -> int:
            try:
                return int(val.strip())
            except ValueError:
                return 0

        # Fetch changed files (works for normal, root, renamed, and merge commits)
        rc_ns, ns_out, _, _ = self._run_git(
            [
                "diff-tree",
                "--no-commit-id",
                "--root",
                "-r",
                "-M",
                "-m",
                "--first-parent",
                "-z",
                "--name-status",
                commit_hash,
            ],
            cwd=repo_root,
            timeout=timeout,
        )
        rc_st, st_out, _, _ = self._run_git(
            [
                "diff-tree",
                "--no-commit-id",
                "--root",
                "-r",
                "-M",
                "-m",
                "--first-parent",
                "-z",
                "--numstat",
                commit_hash,
            ],
            cwd=repo_root,
            timeout=timeout,
        )

        name_status_entries = _parse_name_status_z(ns_out) if rc_ns == 0 else []
        numstat_map = _parse_numstat_z(st_out) if rc_st == 0 else {}

        file_changes: List[FileChange] = []
        total_ins = 0
        total_del = 0
        for status_code, path, old_path in name_status_entries:
            ins, dels, is_bin = numstat_map.get(path, (None, None, False))
            if ins is not None:
                total_ins += ins
            if dels is not None:
                total_del += dels
            file_changes.append(
                FileChange(
                    status=status_code,
                    path=path,
                    old_path=old_path,
                    insertions=ins,
                    deletions=dels,
                    is_binary=is_bin,
                )
            )

        detail = CommitDetail(
            commit_hash=full_hash.strip(),
            author=author.strip(),
            author_mail=author_mail.strip(),
            author_time=_to_int(author_time_s),
            author_tz=author_tz.strip(),
            committer=committer.strip(),
            committer_mail=committer_mail.strip(),
            committer_time=_to_int(committer_time_s),
            subject=subject.strip(),
            body=body.rstrip("\r\n"),
            parents=tuple(p for p in parents_s.strip().split() if p),
            files=tuple(file_changes),
            total_files=len(file_changes),
            total_insertions=total_ins,
            total_deletions=total_del,
        )
        self._detail_cache.set(cache_key, detail, ttl=600.0)
        return detail

    def get_commit_diff(
        self,
        repo_root: str,
        commit_hash: str,
        *,
        rel_path: Optional[str] = None,
        old_path: Optional[str] = None,
        max_bytes: int = 2 * 1024 * 1024,
        timeout: float = 5.0,
    ) -> DiffResult:
        args = ["show", "-m", "--first-parent", "--no-ext-diff", "--no-color", "-M", "--patch"]
        if rel_path is None:
            args.append("--stat")
        args.append(commit_hash)
        if rel_path is not None:
            rel_path = _to_posix_path(rel_path)
            args.append("--")
            if old_path and _to_posix_path(old_path) != rel_path:
                args.append(_to_posix_path(old_path))
            args.append(rel_path)

        rc, out, err, truncated = self._run_git(
            args,
            cwd=repo_root,
            timeout=timeout,
            max_stdout_bytes=max_bytes,
        )
        if rc != 0 and not truncated:
            raise GitError(
                err.decode("utf-8", errors="replace").strip()
                or "Failed to fetch diff for {}".format(commit_hash[:8])
            )

        content = out.decode("utf-8", errors="replace")
        if truncated:
            content += (
                "\n\n"
                "# ============================================================\n"
                "# [InlineGitBlame] Diff truncated at {} bytes.\n"
                "# Increase `max_diff_bytes` in InlineGitBlame.sublime-settings\n"
                "# if you need to view larger diffs.\n"
                "# ============================================================\n"
            ).format(max_bytes)

        short = commit_hash[:8]
        if rel_path:
            title = "Diff: {} ({})".format(short, os.path.basename(rel_path))
        else:
            title = "Diff: {}".format(short)

        return DiffResult(
            title=title,
            content=content or "(Empty diff)\n",
            truncated=truncated,
            commit_hash=commit_hash,
            file_path=rel_path,
        )

    def get_file_patch(
        self,
        repo_root: str,
        commit_hash: str,
        rel_path: str,
        *,
        old_path: Optional[str] = None,
        max_bytes: int = 2 * 1024 * 1024,
        timeout: float = 5.0,
    ) -> str:
        """Fetch raw unified patch for a single file within a commit (no commit header)."""
        norm_root = os.path.realpath(repo_root)
        rel_path = _to_posix_path(rel_path)
        cache_key = (norm_root, commit_hash, rel_path)
        found, cached = self._patch_cache.lookup(cache_key)
        if found and isinstance(cached, str):
            return cached

        args = [
            "show",
            "-m",
            "--first-parent",
            "--no-ext-diff",
            "--no-color",
            "-M",
            "--format=",
            "--patch",
            commit_hash,
            "--",
        ]
        if old_path and _to_posix_path(old_path) != rel_path:
            args.append(_to_posix_path(old_path))
        args.append(rel_path)

        rc, out, err, truncated = self._run_git(
            args,
            cwd=norm_root,
            timeout=timeout,
            max_stdout_bytes=max_bytes,
        )
        if rc != 0 and not truncated:
            raise GitError(
                err.decode("utf-8", errors="replace").strip()
                or "Failed to fetch patch for {}".format(rel_path)
            )

        patch = out.decode("utf-8", errors="replace").lstrip("\r\n")
        if truncated:
            patch += (
                "\n# [InlineGitBlame] File diff truncated at {} bytes.\n"
            ).format(max_bytes)
        if not patch.strip():
            patch = "(No textual diff for this file)\n"
        elif not patch.endswith("\n"):
            patch += "\n"

        self._patch_cache.set(cache_key, patch, ttl=600.0)
        return patch

    def get_commit_patches_bulk(
        self,
        repo_root: str,
        commit_hash: str,
        files: Sequence[FileChange],
        *,
        max_bytes: int = 2 * 1024 * 1024,
        timeout: float = 8.0,
    ) -> Dict[str, str]:
        """Fetch patches for multiple files in one git invocation and split per file path."""
        norm_root = os.path.realpath(repo_root)
        result: Dict[str, str] = {}
        missing: List[FileChange] = []

        for ch in files:
            norm_path = _to_posix_path(ch.path)
            found, cached = self._patch_cache.lookup((norm_root, commit_hash, norm_path))
            if found and isinstance(cached, str):
                result[ch.path] = cached
            else:
                missing.append(ch)

        if not missing:
            return result

        path_args: List[str] = []
        seen_paths = set()
        for ch in missing:
            norm_old = _to_posix_path(ch.old_path) if ch.old_path else None
            norm_path = _to_posix_path(ch.path)
            if norm_old and norm_old not in seen_paths:
                seen_paths.add(norm_old)
                path_args.append(norm_old)
            if norm_path not in seen_paths:
                seen_paths.add(norm_path)
                path_args.append(norm_path)

        args = [
            "show",
            "-m",
            "--first-parent",
            "--no-ext-diff",
            "--no-color",
            "-M",
            "--format=",
            "--patch",
            commit_hash,
            "--",
        ] + path_args

        rc, out, err, truncated = self._run_git(
            args,
            cwd=norm_root,
            timeout=timeout,
            max_stdout_bytes=max_bytes,
        )
        if rc != 0 and not truncated:
            raise GitError(
                err.decode("utf-8", errors="replace").strip()
                or "Failed to fetch commit patches"
            )

        raw = out.decode("utf-8", errors="replace")
        split_map = split_commit_patch_by_file(raw)

        for ch in missing:
            norm_path = _to_posix_path(ch.path)
            norm_old = _to_posix_path(ch.old_path) if ch.old_path else None
            patch = split_map.get(norm_path) or (split_map.get(norm_old) if norm_old else None)
            if patch:
                if not patch.endswith("\n"):
                    patch += "\n"
                self._patch_cache.set((norm_root, commit_hash, norm_path), patch, ttl=600.0)
                result[ch.path] = patch
            elif not truncated:
                empty_msg = "(No textual diff for this file)\n"
                self._patch_cache.set((norm_root, commit_hash, norm_path), empty_msg, ttl=600.0)
                result[ch.path] = empty_msg

        return result

    def get_working_diff(
        self,
        repo_root: str,
        rel_path: str,
        *,
        max_bytes: int = 2 * 1024 * 1024,
        timeout: float = 5.0,
    ) -> DiffResult:
        rel_path = _to_posix_path(rel_path)
        rc, out, _, truncated = self._run_git(
            ["diff", "--no-ext-diff", "--no-color", "HEAD", "--", rel_path],
            cwd=repo_root,
            timeout=timeout,
            max_stdout_bytes=max_bytes,
        )
        if rc != 0 and not truncated:
            # Fallback for unborn HEAD
            rc, out, err, truncated = self._run_git(
                ["diff", "--no-ext-diff", "--no-color", "--", rel_path],
                cwd=repo_root,
                timeout=timeout,
                max_stdout_bytes=max_bytes,
            )
            if rc != 0 and not truncated:
                raise GitError(
                    err.decode("utf-8", errors="replace").strip()
                    or "Failed to fetch working diff"
                )

        content = out.decode("utf-8", errors="replace")
        if truncated:
            content += "\n\n# [InlineGitBlame] Working diff truncated at {} bytes.\n".format(
                max_bytes
            )
        if not content.strip():
            content = "# No saved git diff for {} (changes may exist only in unsaved buffer).\n".format(
                rel_path
            )

        return DiffResult(
            title="Working Diff: {}".format(os.path.basename(rel_path)),
            content=content,
            truncated=truncated,
            commit_hash="WORKTREE",
            file_path=rel_path,
        )
