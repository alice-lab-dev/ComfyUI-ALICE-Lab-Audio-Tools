from __future__ import annotations

import os
import re
import secrets
from collections.abc import Iterable, Mapping
from pathlib import Path


ALLOWED_MEDIA_ROOTS_ENV = "ALICE_LAB_MEDIA_ROOTS"
_OPAQUE_TOKEN_PATTERN = re.compile(r"[A-Za-z0-9_-]{43}")


def _normalise_extensions(extensions: Iterable[str]) -> frozenset[str]:
    return frozenset(
        extension.lower() if extension.startswith(".") else f".{extension.lower()}"
        for extension in extensions
    )


def _normalise_root(root: str | Path) -> tuple[Path, Path]:
    configured = Path(root).expanduser()
    if not configured.is_absolute():
        raise ValueError(f"{ALLOWED_MEDIA_ROOTS_ENV} entries must be absolute paths")
    configured = configured.absolute()
    try:
        resolved = configured.resolve(strict=True)
    except OSError as error:
        raise ValueError(f"Configured media root is unavailable: {configured}") from error
    if not resolved.is_dir():
        raise ValueError(f"Configured media root is not a directory: {configured}")
    return configured, resolved


def configured_media_roots(value: str | None = None) -> tuple[tuple[Path, Path], ...]:
    """Return configured and canonical forms of explicitly allowed media roots."""
    raw = os.environ.get(ALLOWED_MEDIA_ROOTS_ENV, "") if value is None else value
    if not raw.strip():
        return ()
    roots: list[tuple[Path, Path]] = []
    seen: set[tuple[Path, Path]] = set()
    for entry in raw.split(os.pathsep):
        if not entry.strip():
            continue
        root = _normalise_root(entry.strip())
        if root not in seen:
            roots.append(root)
            seen.add(root)
    return tuple(roots)


def _coerce_roots(
    roots: Iterable[str | Path | tuple[Path, Path]] | None,
) -> tuple[tuple[Path, Path], ...]:
    if roots is None:
        return configured_media_roots()
    normalised: list[tuple[Path, Path]] = []
    for root in roots:
        if (
            isinstance(root, tuple)
            and len(root) == 2
            and all(isinstance(path, Path) for path in root)
        ):
            normalised.append(root)
        else:
            normalised.append(_normalise_root(root))
    return tuple(normalised)


def _is_relative_to(path: Path, root: Path) -> bool:
    try:
        path.relative_to(root)
    except ValueError:
        return False
    return True


def resolve_allowed_media_path(
    filename: str,
    extensions: Iterable[str],
    *,
    roots: Iterable[str | Path | tuple[Path, Path]] | None = None,
) -> Path:
    """Resolve one absolute media path without permitting access outside allowed roots."""
    if not isinstance(filename, str) or not filename or "\x00" in filename:
        raise ValueError("Load Media Range (Path) requires an absolute path")
    candidate = Path(filename)
    if not candidate.is_absolute():
        raise ValueError("Load Media Range (Path) requires an absolute path")
    if ".." in candidate.parts:
        raise ValueError("Parent traversal is not allowed in media paths")

    allowed_roots = _coerce_roots(roots)
    if not allowed_roots:
        raise ValueError(
            "Load Media Range (Path) is disabled until "
            f"{ALLOWED_MEDIA_ROOTS_ENV} is set before ComfyUI starts"
        )

    lexical_match: tuple[Path, Path] | None = None
    for configured_root, resolved_root in allowed_roots:
        if _is_relative_to(candidate, configured_root) or _is_relative_to(
            candidate, resolved_root
        ):
            lexical_match = (configured_root, resolved_root)
            break
    if lexical_match is None:
        raise ValueError("Media path is outside the configured ALICE Lab media roots")

    try:
        resolved = candidate.resolve(strict=True)
    except OSError as error:
        raise ValueError("Media path does not identify an available file") from error
    if not _is_relative_to(resolved, lexical_match[1]):
        raise ValueError("Media path escapes its configured root through a symlink")
    if not resolved.is_file() or resolved.suffix.lower() not in _normalise_extensions(
        extensions
    ):
        raise ValueError(f"Unsupported media file: {filename}")
    return resolved


def resolve_input_media_path(
    filename: str,
    input_root: str | Path,
    extensions: Iterable[str],
) -> Path:
    """Resolve a relative ComfyUI/input filename and reject traversal or symlink escape."""
    if not isinstance(filename, str) or not filename or "\x00" in filename:
        raise ValueError(f"Invalid ComfyUI input file: {filename}")
    relative = Path(filename)
    if relative.is_absolute() or ".." in relative.parts:
        raise ValueError("Load Media Range (Upload) only accepts files inside ComfyUI/input")
    _, resolved_root = _normalise_root(input_root)
    candidate = resolved_root / relative
    try:
        resolved = candidate.resolve(strict=True)
    except OSError as error:
        raise ValueError(f"Unsupported media file: {filename}") from error
    if not _is_relative_to(resolved, resolved_root):
        raise ValueError("ComfyUI/input media cannot escape through a symlink")
    if not resolved.is_file() or resolved.suffix.lower() not in _normalise_extensions(
        extensions
    ):
        raise ValueError(f"Unsupported media file: {filename}")
    return resolved


def request_media_selector(query: Mapping[str, str]) -> tuple[str, str]:
    """Select exactly one safe route input; raw filesystem paths are never accepted."""
    if "path" in query:
        raise ValueError("Filesystem paths are not accepted by ALICE Lab media routes")
    selectors = [name for name in ("id", "preview", "filename") if name in query]
    if len(selectors) != 1:
        raise ValueError("Exactly one media source identifier is required")
    selector = selectors[0]
    value = query.get(selector, "")
    if not value:
        raise ValueError("Media source identifier is empty")
    return selector, value


def prompt_input_is_linked(prompt, unique_id, input_name: str) -> bool:
    """Return whether one input of this node is supplied by an upstream link."""
    if not isinstance(prompt, dict) or unique_id is None:
        return False
    node = prompt.get(str(unique_id), prompt.get(unique_id))
    if not isinstance(node, dict):
        return False
    inputs = node.get("inputs")
    if not isinstance(inputs, dict):
        return False
    value = inputs.get(input_name)
    return isinstance(value, (list, tuple)) and len(value) == 2


class OpaqueMediaSourceRegistry:
    """Keep validated server paths behind bounded, unguessable capability IDs."""

    def __init__(self, max_entries: int = 128):
        if max_entries < 1:
            raise ValueError("Opaque media registry must retain at least one entry")
        self._max_entries = max_entries
        self._sources: dict[str, Path] = {}
        self._tokens_by_path: dict[Path, str] = {}

    def register(self, path: str | Path) -> str:
        try:
            resolved = Path(path).resolve(strict=True)
        except OSError as error:
            raise ValueError("Cannot register an unavailable media source") from error
        if not resolved.is_file():
            raise ValueError("Only files can be registered as media sources")
        existing = self._tokens_by_path.get(resolved)
        if existing is not None and existing in self._sources:
            return existing
        while True:
            token = secrets.token_urlsafe(32)
            if token not in self._sources:
                break
        if len(self._sources) >= self._max_entries:
            oldest_token = next(iter(self._sources))
            oldest_path = self._sources.pop(oldest_token)
            self._tokens_by_path.pop(oldest_path, None)
        self._sources[token] = resolved
        self._tokens_by_path[resolved] = token
        return token

    def resolve(self, token: str) -> Path:
        if not isinstance(token, str) or _OPAQUE_TOKEN_PATTERN.fullmatch(token) is None:
            raise ValueError("Invalid media source ID")
        path = self._sources.get(token)
        if path is None:
            raise ValueError("Unknown or expired media source ID; run the node again")
        try:
            resolved = path.resolve(strict=True)
        except OSError as error:
            raise ValueError("Registered media source is no longer available") from error
        if resolved != path or not resolved.is_file():
            raise ValueError("Registered media source changed; run the node again")
        return resolved
