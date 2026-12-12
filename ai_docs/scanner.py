from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Dict, List, Optional, Set, Tuple

import pathspec

from .config import load_extension_config
from .domain import (
    classify_type,
    detect_domains,
    is_infra,
)
from .domain_rules import (
    CODE_EXTENSION_DESCRIPTIONS,
    CONFIG_EXTENSION_DESCRIPTIONS,
    DOC_EXTENSION_DESCRIPTIONS,
    DEFAULT_EXCLUDE_PATTERNS,
    FIXED_INCLUDE_PATTERNS,
    PRUNABLE_DIR_NAMES,
    PRUNABLE_DIR_PATHS,
)
from .utils import is_url, sha256_bytes, to_posix


PARALLEL_LOAD_THRESHOLD = 32


class ScanResult:
    def __init__(self, root: Path, files: List[Dict], source: str, repo_name: str):
        self.root = root
        self.files = files
        self.source = source
        self.repo_name = repo_name


class ScanScope:
    def __init__(
        self,
        include_spec: Optional[pathspec.PathSpec],
        exclude_spec: Optional[pathspec.PathSpec],
        ignore_specs: IgnoreSpecs,
    ):
        self.include_spec = include_spec
        self.exclude_spec = exclude_spec
        self.ignore_specs = ignore_specs

    def includes(self, rel_path: str) -> bool:
        return _should_include(rel_path, self.include_spec, self.exclude_spec, self.ignore_specs)


def _load_extension_config(root: Path) -> Dict[str, object]:
    defaults = {
        "code_extensions": CODE_EXTENSION_DESCRIPTIONS,
        "doc_extensions": DOC_EXTENSION_DESCRIPTIONS,
        "config_extensions": CONFIG_EXTENSION_DESCRIPTIONS,
    }
    return load_extension_config(root, defaults)


def _build_default_include_patterns(extension_config: Dict[str, object]) -> Set[str]:
    extensions: Set[str] = set()
    for key in ("code_extensions", "doc_extensions", "config_extensions"):
        extensions.update(extension_config.get(key, {}).keys())
    return {f"*{ext}" for ext in extensions} | FIXED_INCLUDE_PATTERNS


def _build_effective_exclude_patterns(
    exclude: Optional[Set[str]],
    extension_config: Dict[str, object],
) -> Set[str]:
    effective_exclude = set(DEFAULT_EXCLUDE_PATTERNS)
    if exclude:
        effective_exclude |= set(exclude)
    effective_exclude |= set(extension_config.get("exclude", set()))
    return effective_exclude


def _compile_pathspec(patterns: Optional[Set[str]]) -> Optional[pathspec.PathSpec]:
    if not patterns:
        return None
    return pathspec.PathSpec.from_lines("gitignore", sorted(patterns))


class IgnoreSpecs:
    def __init__(self, root: Path):
        self.root = root
        self.cache = {}

    def for_path(self, rel_path: str):
        parent = Path(rel_path).parent
        directories = [Path(".")]
        if str(parent) != ".":
            directories.extend(Path(*parent.parts[:i]) for i in range(1, len(parent.parts) + 1))
        for directory in directories:
            if directory not in self.cache:
                self.cache[directory] = []
                names = (".gitignore", ".build_ignore") if directory == Path(".") else (".gitignore",)
                for name in names:
                    file = self.root / directory / name
                    if file.exists():
                        patterns = file.read_text(encoding="utf-8", errors="ignore").splitlines()
                        self.cache[directory].append((name, pathspec.PathSpec.from_lines("gitignore", patterns)))
            for name, spec in self.cache[directory]:
                yield directory, name, spec


def _load_ignore_specs(root: Path) -> IgnoreSpecs:
    return IgnoreSpecs(root)


def _ignored(rel_path: str, specs: IgnoreSpecs) -> bool:
    parts = Path(rel_path).parts
    for length in range(1, len(parts) + 1):
        is_directory = length < len(parts) or rel_path.endswith("/")
        current = Path(*parts[:length]).as_posix() + ("/" if is_directory else "")
        ignored = False
        build_ignored = False
        for directory, name, spec in specs.for_path(current.rstrip("/")):
            local = Path(current.rstrip("/")).relative_to(directory).as_posix()
            if is_directory:
                local += "/"
            for pattern in spec.patterns:
                # A trailing /** matches the directory's contents, not the directory itself.
                match_path = local.rstrip("/") if is_directory and pattern.pattern.rstrip().endswith("/**") else local
                if pattern.include is not None and pattern.match_file(match_path):
                    if name == ".build_ignore":
                        build_ignored = pattern.include
                    else:
                        ignored = pattern.include
        if ignored or build_ignored:
            return True
    return False


def _matches_any_spec(rel_path: str, specs: Optional[pathspec.PathSpec]) -> bool:
    return bool(specs and specs.match_file(rel_path))


def _should_include(
    rel_path: str,
    include_spec: Optional[pathspec.PathSpec],
    exclude_spec: Optional[pathspec.PathSpec],
    ignore_specs: IgnoreSpecs,
) -> bool:
    if _ignored(rel_path, ignore_specs):
        return False
    name = Path(rel_path).name.lower()
    if (name == ".env" or name.endswith(".env") or name.startswith(".env.")) and not name.endswith((".example", ".sample", ".template")):
        return False
    if _matches_any_spec(rel_path, exclude_spec):
        return False
    if not include_spec:
        return True
    return _matches_any_spec(rel_path, include_spec)


def _has_negation_patterns(spec: Optional[pathspec.PathSpec]) -> bool:
    return bool(spec and any(getattr(p, "include", None) is False for p in spec.patterns))


def _should_prune_dir(
    rel_dir: str,
    exclude_spec: Optional[pathspec.PathSpec],
    ignore_specs: IgnoreSpecs,
) -> bool:
    dir_name = rel_dir.rsplit("/", 1)[-1]
    if dir_name in PRUNABLE_DIR_NAMES:
        return True
    if any(rel_dir == path or rel_dir.endswith(f"/{path}") for path in PRUNABLE_DIR_PATHS):
        return True
    rel_dir_slash = rel_dir if rel_dir.endswith("/") else f"{rel_dir}/"
    if exclude_spec and not _has_negation_patterns(exclude_spec) and exclude_spec.match_file(rel_dir_slash):
        return True
    if _ignored(rel_dir_slash, ignore_specs):
        return True
    return False


def _load_file_record(task: Tuple[str, str, int, Dict[str, object]]) -> Optional[Dict]:
    abs_path_str, rel_path_str, max_size, extension_config = task
    abs_path = Path(abs_path_str)

    try:
        if abs_path.is_symlink():
            return None
        size = abs_path.stat().st_size
        if max_size and size > max_size:
            return None
        raw = abs_path.read_bytes()
        if b"\x00" in raw[:2048]:
            return None
        decode_error = None
        try:
            content = raw.decode("utf-8")
        except UnicodeDecodeError as exc:
            decode_error = f"utf-8 decode error at byte {exc.start}: {exc.reason}; invalid bytes ignored"
            content = raw.decode("utf-8", errors="ignore")
    except OSError:
        return None

    content_snippet = content[:4000]
    rel_path = Path(rel_path_str)
    file_type = classify_type(rel_path, extension_config)
    domains = detect_domains(rel_path, content_snippet)
    suffix = rel_path.suffix.lower()
    custom_type = (
        (file_type == "docs" and suffix not in DOC_EXTENSION_DESCRIPTIONS)
        or (file_type == "config" and suffix not in CONFIG_EXTENSION_DESCRIPTIONS)
    )
    if not custom_type and file_type not in {"ci", "code"} and is_infra(domains):
        file_type = "infra"

    record = {
        "path": rel_path_str,
        "abs_path": abs_path,
        "size": size,
        "hash": sha256_bytes(raw),
        "content": content,
        "type": file_type,
        "domains": sorted(domains),
    }
    if decode_error:
        record["decode_error"] = decode_error
    return record


def _scan_directory(
    root: Path,
    include_spec: Optional[pathspec.PathSpec],
    exclude_spec: Optional[pathspec.PathSpec],
    max_size: int,
    workers: int,
    ignore_specs: Optional[IgnoreSpecs] = None,
) -> List[Dict]:
    files: List[Dict] = []
    effective_ignore_specs = _load_ignore_specs(root) if ignore_specs is None else ignore_specs
    tasks = []
    extension_config = _load_extension_config(root)

    for dirpath, dirnames, filenames in os.walk(root):
        current_dir = Path(dirpath)
        dirnames[:] = [
            dirname
            for dirname in dirnames
            if not _should_prune_dir(
                to_posix((current_dir / dirname).relative_to(root)),
                exclude_spec,
                effective_ignore_specs,
            )
        ]
        for filename in filenames:
            abs_path = current_dir / filename
            rel_path_str = to_posix(abs_path.relative_to(root))
            if not _should_include(rel_path_str, include_spec, exclude_spec, effective_ignore_specs):
                continue
            tasks.append((str(abs_path), rel_path_str, max_size, extension_config))

    if workers > 1 and len(tasks) >= PARALLEL_LOAD_THRESHOLD:
        with ThreadPoolExecutor(max_workers=workers) as executor:
            for record in executor.map(_load_file_record, tasks):
                if record is not None:
                    files.append(record)
        return files

    for task in tasks:
        record = _load_file_record(task)
        if record is not None:
            files.append(record)
    return files


def build_scan_scope(
    root: Path,
    include: Optional[Set[str]] = None,
    exclude: Optional[Set[str]] = None,
) -> ScanScope:
    extension_config = _load_extension_config(root)
    effective_include = include or _build_default_include_patterns(extension_config)
    effective_exclude = _build_effective_exclude_patterns(exclude, extension_config)
    include_spec = _compile_pathspec(effective_include)
    exclude_spec = _compile_pathspec(effective_exclude)
    ignore_specs = _load_ignore_specs(root)
    return ScanScope(include_spec, exclude_spec, ignore_specs)


def path_in_scan_scope(
    root: Path,
    rel_path: str,
    include: Optional[Set[str]] = None,
    exclude: Optional[Set[str]] = None,
) -> bool:
    return build_scan_scope(root, include=include, exclude=exclude).includes(rel_path)


def _clone_repo(repo_url: str) -> Tuple[Path, str]:
    tmpdir = Path(tempfile.mkdtemp(prefix="ai_docs_"))
    try:
        subprocess.check_call(["git", "clone", "--depth", "1", repo_url, str(tmpdir)])
    except Exception as exc:
        shutil.rmtree(tmpdir, ignore_errors=True)
        raise RuntimeError(f"Failed to clone repo: {exc}")
    repo_name = repo_url.rstrip("/").split("/")[-1].removesuffix(".git")
    return tmpdir, repo_name


def scan_source(
    source: str,
    include: Optional[Set[str]] = None,
    exclude: Optional[Set[str]] = None,
    max_size: int = 200_000,
    workers: int = 5,
) -> ScanResult:
    if is_url(source):
        root, repo_name = _clone_repo(source)
        try:
            scope = build_scan_scope(root, include=include, exclude=exclude)
            files = _scan_directory(
                root,
                scope.include_spec,
                scope.exclude_spec,
                max_size,
                workers,
                ignore_specs=scope.ignore_specs,
            )
        except Exception:
            shutil.rmtree(root, ignore_errors=True)
            raise
        return ScanResult(root=root, files=files, source=source, repo_name=repo_name)

    root = Path(source).expanduser().resolve()
    if not root.exists():
        raise FileNotFoundError(f"Source path not found: {root}")
    scope = build_scan_scope(root, include=include, exclude=exclude)
    files = _scan_directory(
        root,
        scope.include_spec,
        scope.exclude_spec,
        max_size,
        workers,
        ignore_specs=scope.ignore_specs,
    )
    return ScanResult(root=root, files=files, source=str(root), repo_name=root.name)
