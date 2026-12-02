"""Registry for managing L5X project files with discovery and caching."""

from __future__ import annotations

import logging
import threading
import warnings
from collections.abc import Mapping
from pathlib import Path
from typing import Any
from urllib.parse import urlparse
from urllib.request import url2pathname

from py_l5x import load
from py_l5x.parsers.project import Project

logger = logging.getLogger(__name__)

#: Folder (relative to the root) where write tools put bare output file names.
DEFAULT_OUTPUT_DIR = "l5x-mcp-output"


class L5XError(ValueError):
    """Base exception for all user-facing L5X errors."""

    pass


class ProjectNotFoundError(L5XError):
    """Raised when a project file cannot be found."""

    pass


class AmbiguousProjectError(L5XError):
    """Raised when multiple project files match the query."""

    pass


class ItemNotFoundError(L5XError):
    """Raised when an item is not found in a collection."""

    pass


def lookup[T](collection: Mapping[str, T], name: str, kind: str) -> T:
    """Look up an item in a collection with exact or case-insensitive matching.

    Args:
        collection: Mapping of names to items.
        name: Item name to look up.
        kind: Description of item type (e.g. "Program", "Tag").

    Returns:
        The matched item.

    Raises:
        ItemNotFoundError: If no exact or unique case-insensitive match found.
    """
    # Try exact match first
    if name in collection:
        return collection[name]

    # Try case-insensitive match
    lower_name = name.lower()
    matches = [key for key in collection if key.lower() == lower_name]

    if len(matches) == 1:
        return collection[matches[0]]

    # No match or ambiguous
    if not collection:
        raise ItemNotFoundError(
            f"{kind} '{name}' not found. This project has no {kind.lower()}s."
        )

    # Build available names list
    available = sorted(collection.keys())
    if len(available) <= 50:
        available_str = ", ".join(available)
    else:
        more = len(available) - 50
        available_str = ", ".join(available[:50]) + f", ... ({more} more)"

    raise ItemNotFoundError(f"{kind} '{name}' not found. Available: {available_str}")


def protected_aoi_name(project: Any, name: str) -> str | None:
    """Return the canonical name of the source-protected AOI *name*, if any.

    Args:
        project: The py_l5x project.
        name: AOI name (case-insensitive).

    Returns:
        The canonical name, or None when no protected AOI matches.
    """
    lowered = name.lower()
    for key in project.protected_aois:
        if key.lower() == lowered:
            return key
    return None


def lookup_aoi(project: Any, name: str, action: str = "used") -> Any:
    """Look up an AOI definition; refuse source-protected AOIs clearly.

    Args:
        project: The py_l5x project.
        name: AOI name (case-insensitive).
        action: Past participle of what was attempted ("exported").

    Returns:
        The AOI definition.

    Raises:
        L5XError: If *name* is a source-protected AOI (it has no definition).
        ItemNotFoundError: If there is no such AOI.
    """
    if name not in project.aois:
        protected = protected_aoi_name(project, name)
        if protected is not None and not any(
            k.lower() == name.lower() for k in project.aois
        ):
            raise L5XError(
                f"AOI '{protected}' is source-protected (its definition and "
                f"logic are not in the file); it cannot be {action}."
            )
    return lookup(project.aois, name, "AOI")


def lookup_routine(program: Any, name: str, action: str = "used") -> Any:
    """Look up a readable routine of a program; refuse source-protected ones.

    Args:
        program: The py_l5x program.
        name: Routine name (case-insensitive).
        action: Past participle of what was attempted ("exported").

    Returns:
        The routine.

    Raises:
        L5XError: If *name* is a source-protected routine (logic is encoded).
        ItemNotFoundError: If there is no such routine.
    """
    lowered = name.lower()
    if not any(k.lower() == lowered for k in program.routines):
        for key in program.protected_routines:
            if key.lower() == lowered:
                raise L5XError(
                    f"routine '{key}' is source-protected; its logic is encoded "
                    f"and cannot be {action}."
                )
    return lookup(program.routines, name, "Routine")


class ProjectRegistry:
    """Registry for discovering and caching L5X project files."""

    def __init__(
        self, root: str | Path | None = None, output_dir: str | Path | None = None
    ) -> None:
        """Initialize the registry with a root directory.

        Args:
            root: Root directory for searching. Defaults to current working directory.
            output_dir: Folder for bare output file names (see
                ``editing.resolve_output``); relative to the root, or absolute
                inside it. Defaults to :data:`DEFAULT_OUTPUT_DIR`. Not created
                until a file is written.

        Raises:
            L5XError: If output_dir is outside an existing root or is the root
                itself. A root that does not exist is not an error here; it is
                resolved lazily (see :meth:`ensure_root`).
        """
        if root is None:
            self.configured_root = Path.cwd().resolve()
        else:
            self.configured_root = Path(root).resolve()
        self._output_dir_setting = output_dir or DEFAULT_OUTPUT_DIR
        self._root: Path | None = None
        self._output_dir: Path | None = None

        if self.configured_root.is_dir():
            self._set_root(self.configured_root)
        else:
            logger.warning(
                "Configured root directory does not exist: %s. It will be resolved "
                "from the client's roots or the working directory on the first "
                "tool call.",
                self.configured_root,
            )

        self._cache: dict[Path, tuple[int, int, Project]] = {}
        self._lock = threading.Lock()
        self._outputs: dict[Path, tuple[int, int]] = {}

    def _set_root(self, root: Path) -> None:
        """Validate the output folder against ``root`` and adopt both.

        Args:
            root: An existing, resolved directory.

        Raises:
            L5XError: If the output folder is outside ``root`` or is ``root``.
        """
        out = Path(self._output_dir_setting).expanduser()
        if not out.is_absolute():
            out = root / out
        out = out.resolve()
        if out == root or not out.is_relative_to(root):
            raise L5XError(
                f"Output directory must be a folder inside the server root "
                f"{root}: {self._output_dir_setting}"
            )
        self._output_dir = out
        self._root = root

    @property
    def root(self) -> Path:
        """The resolved root directory.

        Raises:
            L5XError: If the configured root is missing and not yet resolved.
        """
        if self._root is None:
            raise L5XError(
                f"Root directory does not exist: {self.configured_root}. It has "
                "not been resolved from the client's roots or the working "
                "directory yet."
            )
        return self._root

    @property
    def output_dir(self) -> Path:
        """The resolved output folder (inside the root).

        Raises:
            L5XError: If the root is not resolved yet.
        """
        self.root  # noqa: B018 - raises while unresolved
        assert self._output_dir is not None
        return self._output_dir

    @property
    def output_dir_hint(self) -> str:
        """Output folder as shown in instructions; works before resolution."""
        if self._root is not None:
            return self.relpath(self.output_dir)
        return str(self._output_dir_setting)

    async def ensure_root(self, ctx: Any = None) -> Path:
        """Resolve the root if it is not resolved yet; cache it on success.

        Tries the configured root, then the first existing ``file://`` directory
        from the client's ``roots/list``, then the current working directory.
        Failures are not cached, so the next call retries.

        Args:
            ctx: The tool's MCP ``Context`` (anything with ``session.list_roots``);
                ``None`` skips the client roots.

        Returns:
            The resolved root.

        Raises:
            L5XError: If no usable directory is found, or the output folder is
                not inside the chosen root.
        """
        if self._root is not None:
            return self._root
        if self.configured_root.is_dir():
            self._set_root(self.configured_root)
            return self.root

        tried: list[str] = []
        candidate: Path | None = None
        try:
            if ctx is None:
                raise RuntimeError("no request context")
            with warnings.catch_warnings():  # roots are deprecated in newer SDKs
                warnings.simplefilter("ignore")
                result = await ctx.session.list_roots()
        except Exception as exc:
            tried.append(f"client roots unavailable ({type(exc).__name__}: {exc})")
        else:
            if not result.roots:
                tried.append("client returned no roots")
            for item in result.roots:
                uri = urlparse(str(item.uri))
                if uri.scheme != "file" or uri.netloc not in ("", "localhost"):
                    tried.append(f"client root {item.uri} (not a local file:// URI)")
                    continue
                path = Path(url2pathname(uri.path))
                if path.is_dir():
                    candidate = path.resolve()
                    break
                tried.append(f"client root {path} (not a directory)")
        if candidate is None:
            try:
                candidate = Path.cwd().resolve()
            except OSError as exc:
                tried.append(f"current directory unavailable ({exc})")
        if candidate is None:
            raise L5XError(
                f"Root directory does not exist: {self.configured_root} "
                f"(set via --root or L5X_MCP_ROOT). Tried: {'; '.join(tried)}."
            )
        self._set_root(candidate)
        logger.warning(
            "Configured root %s is missing; using %s", self.configured_root, candidate
        )
        return candidate

    def record_output(self, path: Path) -> None:
        """Remember a file this server just wrote (see :meth:`is_own_output`).

        Args:
            path: The written file.
        """
        path = Path(path).resolve()
        stat = path.stat()
        with self._lock:
            self._outputs[path] = (stat.st_mtime_ns, stat.st_size)

    def is_own_output(self, path: Path) -> bool:
        """Return whether ``path`` was written by this server and is unchanged.

        Args:
            path: The file to check.

        Returns:
            ``True`` only if the file was recorded by :meth:`record_output` and
            its mtime and size still match; ``False`` for a missing file.
        """
        path = Path(path).resolve()
        with self._lock:
            recorded = self._outputs.get(path)
        try:
            stat = path.stat()
        except OSError:
            return False
        return recorded == (stat.st_mtime_ns, stat.st_size)

    def is_output(self, path: Path) -> bool:
        """Return whether ``path`` is inside the output folder.

        Args:
            path: A file path.

        Returns:
            ``True`` if the path is under ``output_dir``.
        """
        return Path(path).resolve().is_relative_to(self.output_dir)

    def discover(self, subdir: str | None = None) -> list[Path]:
        """Recursively discover .L5X files under root directory.

        Args:
            subdir: Optional subdirectory to search within root.

        Returns:
            Sorted list of absolute resolved paths to .L5X files.

        Raises:
            L5XError: If subdir escapes root or other path issues.
        """
        if subdir:
            search_root = (self.root / subdir).resolve()
            # Verify subdir is within root
            try:
                search_root.relative_to(self.root)
            except ValueError:
                raise L5XError(f"Subdirectory escapes root: {subdir}") from None
        else:
            search_root = self.root

        l5x_files = []

        def _walk(current_dir: Path) -> None:
            """Recursively walk directory, skipping hidden and cache dirs."""
            try:
                for entry in current_dir.iterdir():
                    # Skip hidden directories
                    if entry.name.startswith("."):
                        continue
                    # Skip cache/venv directories
                    if entry.name in ("node_modules", "__pycache__", "venv"):
                        continue

                    if entry.is_dir():
                        _walk(entry)
                    elif entry.is_file() and entry.suffix.lower() == ".l5x":
                        l5x_files.append(entry.resolve())
            except (OSError, PermissionError):
                # Skip directories we can't read
                pass

        _walk(search_root)
        return sorted(l5x_files)

    def resolve(self, path: str | None = None) -> Path:
        """Resolve a project file path.

        Args:
            path: File path (absolute, relative to root, or None for
                auto-discovery, which ignores files in the output folder).

        Returns:
            Resolved absolute path to the project file.

        Raises:
            ProjectNotFoundError: If file not found or auto-discovery fails.
            AmbiguousProjectError: If multiple files discovered and no path given.
        """
        if path is None or path == "":
            # Auto-discovery mode
            everything = self.discover()
            discovered = [p for p in everything if not self.is_output(p)]
            if len(discovered) == 0 and everything:
                raise ProjectNotFoundError(
                    f"No source .L5X files found under {self.root}. The outputs in "
                    f"{self.relpath(self.output_dir)}/ are skipped by "
                    "auto-discovery; pass `path` to the file you want."
                )
            if len(discovered) == 0:
                raise ProjectNotFoundError(
                    f"No .L5X files found under {self.root}. "
                    "Pass an explicit `path` to an .L5X file."
                )
            if len(discovered) > 1:
                rel_paths = [self.relpath(p) for p in discovered]
                raise AmbiguousProjectError(
                    f"Multiple .L5X files found under {self.root}. "
                    "Pass the `path` argument with one of:\n" + "\n".join(rel_paths)
                )
            return discovered[0]

        # Resolve given path
        resolved = Path(path).expanduser()

        # If relative, make it relative to root
        if not resolved.is_absolute():
            resolved = self.root / resolved

        resolved = resolved.resolve()

        # Check if file exists
        if not resolved.is_file():
            discovered = self.discover()
            if discovered:
                rel_paths = [self.relpath(p) for p in discovered]
                raise ProjectNotFoundError(
                    f"File not found: {path}\n"
                    f"Available .L5X files:\n" + "\n".join(rel_paths)
                )
            else:
                raise ProjectNotFoundError(f"File not found: {path}")

        return resolved

    def get(self, path: str | None = None) -> Project:
        """Get a project with optional caching.

        Args:
            path: File path (None for auto-discovery).

        Returns:
            The loaded Project object.

        Raises:
            ProjectNotFoundError: If file not found.
            AmbiguousProjectError: If multiple files found.
            L5XError: If XML parsing fails.
        """
        return self.get_with_path(path)[1]

    def get_with_path(self, path: str | None = None) -> tuple[Path, Project]:
        """Get a project with its resolved path.

        Args:
            path: File path (None for auto-discovery).

        Returns:
            Tuple of (resolved path, Project object).

        Raises:
            ProjectNotFoundError: If file not found.
            AmbiguousProjectError: If multiple files found.
            L5XError: If XML parsing fails.
        """
        resolved_path = self.resolve(path)

        with self._lock:
            # Check cache
            try:
                stat = resolved_path.stat()
                mtime_ns = stat.st_mtime_ns
                size = stat.st_size

                if resolved_path in self._cache:
                    cached_mtime, cached_size, cached_project = self._cache[
                        resolved_path
                    ]
                    if cached_mtime == mtime_ns and cached_size == size:
                        return resolved_path, cached_project

            except OSError as e:
                raise ProjectNotFoundError(f"Cannot stat file: {resolved_path}") from e

            # Load or reload
            try:
                project = load(str(resolved_path))
            except FileNotFoundError as e:
                raise ProjectNotFoundError(str(e)) from e
            except ValueError as e:
                raise L5XError(f"Failed to parse L5X file {resolved_path}: {e}") from e

            # Update cache
            self._cache[resolved_path] = (mtime_ns, size, project)
            return resolved_path, project

    def relpath(self, path: Path) -> str:
        """Get relative path to file if inside root, else absolute.

        Args:
            path: The path to convert.

        Returns:
            Relative path string (posix-style) or absolute string.
        """
        path = path.resolve()
        try:
            rel = path.relative_to(self.root)
            return rel.as_posix()
        except ValueError:
            # Path is outside root
            return str(path)
