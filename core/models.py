"""Immutable data models for InlineGitBlame."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional, Tuple

UNCOMMITTED_HASH = "0" * 40


@dataclass(frozen=True)
class BlameInfo:
    commit_hash: str
    author: str
    author_mail: str
    author_time: int
    author_tz: str
    committer: str
    committer_time: int
    summary: str
    filename: str
    line_no: int
    orig_line_no: int

    @property
    def is_uncommitted(self) -> bool:
        return self.commit_hash == UNCOMMITTED_HASH

    @property
    def short_hash(self) -> str:
        return self.commit_hash[:8]


@dataclass(frozen=True)
class FileChange:
    status: str
    path: str
    old_path: Optional[str] = None
    insertions: Optional[int] = None
    deletions: Optional[int] = None
    is_binary: bool = False


@dataclass(frozen=True)
class CommitDetail:
    commit_hash: str
    author: str
    author_mail: str
    author_time: int
    author_tz: str
    committer: str
    committer_mail: str
    committer_time: int
    subject: str
    body: str
    parents: Tuple[str, ...]
    files: Tuple[FileChange, ...]
    total_files: int
    total_insertions: int
    total_deletions: int

    @property
    def short_hash(self) -> str:
        return self.commit_hash[:8]


@dataclass(frozen=True)
class DiffResult:
    title: str
    content: str
    truncated: bool
    commit_hash: str
    file_path: Optional[str] = None
