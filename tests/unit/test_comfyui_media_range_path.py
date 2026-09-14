from __future__ import annotations

import ast
import importlib.util
from pathlib import Path


ROOT = Path(__file__).parents[2]
MEDIA_ACCESS_SPEC = importlib.util.spec_from_file_location(
    "alice_lab_media_access_path_test",
    ROOT / "src" / "media_access.py",
)
assert MEDIA_ACCESS_SPEC and MEDIA_ACCESS_SPEC.loader
MEDIA_ACCESS = importlib.util.module_from_spec(MEDIA_ACCESS_SPEC)
MEDIA_ACCESS_SPEC.loader.exec_module(MEDIA_ACCESS)


def _path_class() -> ast.ClassDef:
    module = ast.parse((ROOT / "src" / "nodes.py").read_text(encoding="utf-8"))
    return next(
        statement
        for statement in module.body
        if isinstance(statement, ast.ClassDef)
        and statement.name == "AliceLabMediaRangePath"
    )


def test_prompt_link_detection_distinguishes_widgets_and_connections() -> None:
    is_linked = MEDIA_ACCESS.prompt_input_is_linked
    prompt = {
        "12": {
            "inputs": {
                "media_path": ["7", 0],
                "start_seconds": 1.25,
            }
        }
    }

    assert is_linked(prompt, "12", "media_path") is True
    assert is_linked(prompt, "12", "start_seconds") is False
    assert is_linked(prompt, "12", "end_seconds") is False
    assert is_linked({}, "12", "media_path") is False


def test_path_node_keeps_media_path_as_a_connectable_string() -> None:
    path_class = _path_class()
    input_types = next(
        statement
        for statement in path_class.body
        if isinstance(statement, (ast.FunctionDef, ast.AsyncFunctionDef))
        and statement.name == "INPUT_TYPES"
    )
    source = ast.unparse(input_types)

    assert "'media_path'" in source
    assert "'STRING'" in source
    assert "connected STRING" in source
    assert "vhs_path_extensions" in source


def test_path_node_defaults_end_to_its_float_maximum() -> None:
    path_class = _path_class()
    input_types = next(
        statement
        for statement in path_class.body
        if isinstance(statement, (ast.FunctionDef, ast.AsyncFunctionDef))
        and statement.name == "INPUT_TYPES"
    )
    source = ast.unparse(input_types)

    assert "'default': 86400.0" in source
    assert "'max': 86400.0" in source
    assert '[inputEndWidget, "end_seconds", 86400]' in (
        ROOT / "web" / "media_range.js"
    ).read_text(encoding="utf-8")


def test_linked_path_defers_file_validation_until_execution() -> None:
    path_class = _path_class()
    validate = next(
        statement
        for statement in path_class.body
        if isinstance(statement, (ast.FunctionDef, ast.AsyncFunctionDef))
        and statement.name == "VALIDATE_INPUTS"
    )
    source = ast.unparse(validate)

    assert "media_path is None" in source
    assert "validate_static_range(start_seconds, end_seconds)" in source


def test_linked_path_becomes_the_effective_browser_preview_source() -> None:
    source = (ROOT / "web" / "media_range.js").read_text(encoding="utf-8")

    assert "let executedPathSource = null" in source
    assert "const activeSource = () => isPathNode" in source
    assert "executedPathSource = executedRange.source" in source
    assert "const filename = usesGeneratedPreview" in source
    assert ": activeSource();" in source


def test_path_browser_routes_use_only_backend_issued_opaque_ids() -> None:
    browser_source = (ROOT / "web" / "media_range.js").read_text(encoding="utf-8")
    backend_source = (ROOT / "src" / "nodes.py").read_text(encoding="utf-8")

    assert "{ id: filename }" in browser_source
    assert "{ path: filename }" not in browser_source
    assert "request_media_selector(request.rel_url.query)" in backend_source
    assert "_register_external_media(path)" in backend_source
    assert '"display_source": path.name' in backend_source


def test_path_node_uses_allowlisted_resolver_for_prompt_inputs() -> None:
    source = (ROOT / "src" / "nodes.py").read_text(encoding="utf-8")

    assert "return resolve_allowed_media_path(filename, MEDIA_EXTENSIONS)" in source
    assert "path = _resolve_external(media_path)" in source


def test_browser_uses_backend_range_after_a_linked_path_change() -> None:
    source = (ROOT / "web" / "media_range.js").read_text(encoding="utf-8")

    assert "The backend already resets unlinked A/B values" in source
    assert "executedPathSource = executedRange.source" in source
    assert "matchingExecutedRange" in source


def test_workflow_restore_synchronizes_saved_path_range_before_queue() -> None:
    source = (ROOT / "web" / "media_range.js").read_text(encoding="utf-8")

    assert "synchronizeConfiguredPathRange(info)" in source
    assert 'Object.prototype.hasOwnProperty.call(namedValues, name)' in source
    assert "const valueIsMissing = restored == null" in source
    assert "backing.callback?.(backing.value)" in source
    assert 'chainCallback(node, "onConfigure", function (info)' in source


def test_audio_decode_reports_invalid_ranges_and_empty_ffmpeg_output() -> None:
    source = (ROOT / "src" / "nodes.py").read_text(encoding="utf-8")

    assert 'if not math.isfinite(start) or not math.isfinite(end)' in source
    assert 'if float(formatted_duration) <= 0' in source
    assert 'if completed.returncode != 0' in source
    assert 'if not completed.stdout' in source
    assert 'FFmpeg produced no audio for' in source


def test_changed_linked_path_resets_backend_seconds_in_the_same_run() -> None:
    path_class = _path_class()
    extract = next(
        statement
        for statement in path_class.body
        if isinstance(statement, (ast.FunctionDef, ast.AsyncFunctionDef))
        and statement.name == "extract"
    )
    source = ast.unparse(extract)

    assert "path_is_linked" in source
    assert "previous_path != path" in source
    assert "not range_is_linked" in source
    assert "reset_range=reset_range" in source


def test_reset_range_uses_complete_media_duration_for_all_outputs() -> None:
    path_class = _path_class()
    extract_path = next(
        statement
        for statement in path_class.body
        if isinstance(statement, (ast.FunctionDef, ast.AsyncFunctionDef))
        and statement.name == "_extract_path"
    )
    source = ast.unparse(extract_path)

    assert "start = 0.0 if reset_range" in source
    assert "end = total if reset_range" in source
    assert "end - start" in source
