from __future__ import annotations

import importlib.util
import os
from pathlib import Path

import pytest


ROOT = Path(__file__).parents[2]
SPEC = importlib.util.spec_from_file_location(
    "alice_lab_media_access_test",
    ROOT / "src" / "media_access.py",
)
assert SPEC and SPEC.loader
media_access = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(media_access)


EXTENSIONS = {".wav", ".mp4"}


def test_external_path_is_disabled_without_explicit_roots(tmp_path, monkeypatch) -> None:
    source = tmp_path / "source.wav"
    source.write_bytes(b"wave")
    monkeypatch.delenv(media_access.ALLOWED_MEDIA_ROOTS_ENV, raising=False)

    with pytest.raises(ValueError, match="disabled"):
        media_access.resolve_allowed_media_path(str(source), EXTENSIONS)


def test_external_path_accepts_only_files_inside_allowed_root(tmp_path) -> None:
    allowed = tmp_path / "allowed"
    allowed.mkdir()
    source = allowed / "source.wav"
    source.write_bytes(b"wave")
    outside = tmp_path / "outside.wav"
    outside.write_bytes(b"secret")

    assert media_access.resolve_allowed_media_path(
        str(source), EXTENSIONS, roots=[allowed]
    ) == source.resolve()
    with pytest.raises(ValueError, match="outside"):
        media_access.resolve_allowed_media_path(
            str(outside), EXTENSIONS, roots=[allowed]
        )


def test_external_path_uses_the_server_root_setting(tmp_path, monkeypatch) -> None:
    allowed = tmp_path / "allowed"
    allowed.mkdir()
    source = allowed / "source.wav"
    source.write_bytes(b"wave")
    monkeypatch.setenv(media_access.ALLOWED_MEDIA_ROOTS_ENV, str(allowed))

    assert media_access.resolve_allowed_media_path(str(source), EXTENSIONS) == source.resolve()


def test_parent_traversal_is_rejected_even_if_it_lands_inside_root(tmp_path) -> None:
    allowed = tmp_path / "allowed"
    allowed.mkdir()
    source = allowed / "source.wav"
    source.write_bytes(b"wave")
    traversing = allowed / "unused" / ".." / source.name

    with pytest.raises(ValueError, match="traversal"):
        media_access.resolve_allowed_media_path(
            str(traversing), EXTENSIONS, roots=[allowed]
        )


def test_symlink_cannot_escape_allowed_root(tmp_path) -> None:
    allowed = tmp_path / "allowed"
    outside = tmp_path / "outside"
    allowed.mkdir()
    outside.mkdir()
    secret = outside / "secret.wav"
    secret.write_bytes(b"secret")
    link = allowed / "linked"
    try:
        link.symlink_to(outside, target_is_directory=True)
    except OSError as error:
        pytest.skip(f"symlinks are unavailable: {error}")

    with pytest.raises(ValueError, match="symlink"):
        media_access.resolve_allowed_media_path(
            str(link / secret.name), EXTENSIONS, roots=[allowed]
        )


def test_input_path_rejects_absolute_traversal_and_symlink_escape(tmp_path) -> None:
    input_root = tmp_path / "input"
    outside = tmp_path / "outside"
    input_root.mkdir()
    outside.mkdir()
    normal = input_root / "normal.mp4"
    normal.write_bytes(b"video")
    secret = outside / "secret.mp4"
    secret.write_bytes(b"secret")

    assert media_access.resolve_input_media_path(
        normal.name, input_root, EXTENSIONS
    ) == normal.resolve()
    with pytest.raises(ValueError, match="inside"):
        media_access.resolve_input_media_path(str(secret), input_root, EXTENSIONS)
    with pytest.raises(ValueError, match="inside"):
        media_access.resolve_input_media_path("../outside/secret.mp4", input_root, EXTENSIONS)

    link = input_root / "linked.mp4"
    try:
        link.symlink_to(secret)
    except OSError as error:
        pytest.skip(f"symlinks are unavailable: {error}")
    with pytest.raises(ValueError, match="symlink"):
        media_access.resolve_input_media_path(link.name, input_root, EXTENSIONS)


def test_configured_roots_use_the_host_path_separator(tmp_path) -> None:
    first = tmp_path / "first"
    second = tmp_path / "second"
    first.mkdir()
    second.mkdir()

    roots = media_access.configured_media_roots(
        os.pathsep.join((str(first), str(second)))
    )

    assert [resolved for _, resolved in roots] == [first.resolve(), second.resolve()]


def test_foreign_or_relative_path_syntax_cannot_become_a_local_path(tmp_path) -> None:
    allowed = tmp_path / "allowed"
    allowed.mkdir()
    foreign_path = "/etc/secret.wav" if os.name == "nt" else r"C:\\Windows\\secret.wav"
    for value in ("relative.wav", foreign_path):
        with pytest.raises(ValueError, match="absolute"):
            media_access.resolve_allowed_media_path(
                value, EXTENSIONS, roots=[allowed]
            )


def test_raw_path_query_and_ambiguous_selectors_are_rejected() -> None:
    with pytest.raises(ValueError, match="Filesystem paths"):
        media_access.request_media_selector({"path": "/etc/passwd"})
    with pytest.raises(ValueError, match="Exactly one"):
        media_access.request_media_selector({"filename": "a.wav", "id": "token"})
    assert media_access.request_media_selector({"filename": "safe.wav"}) == (
        "filename",
        "safe.wav",
    )


def test_opaque_id_resolves_only_the_registered_file(tmp_path) -> None:
    source = tmp_path / "source.wav"
    other = tmp_path / "other.wav"
    source.write_bytes(b"wave")
    other.write_bytes(b"other")
    registry = media_access.OpaqueMediaSourceRegistry(max_entries=2)

    token = registry.register(source)

    assert str(source) not in token
    assert registry.register(source) == token
    assert registry.resolve(token) == source.resolve()
    with pytest.raises(ValueError, match="Unknown"):
        registry.resolve(token[:-1] + ("A" if token[-1] != "A" else "B"))
    with pytest.raises(ValueError, match="Invalid"):
        registry.resolve("../source.wav")
    with pytest.raises(ValueError, match="Unknown"):
        registry.resolve(media_access.OpaqueMediaSourceRegistry().register(other))
