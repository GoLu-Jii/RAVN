"""Recover and validate the Compilation Engine response without losing raw output."""

from typing import Any

from pydantic import ValidationError

from app.intelligence_desk.compilation.schemas import CompilationOutput


class CompilationResponseError(ValueError):
    """Raised only when the structured response cannot be recovered and validated."""


def parse_compilation_response(
    raw_output: str,
    evidence_ids: set[str],
) -> tuple[dict[str, Any], list[dict[str, Any]], bool]:
    """Validate schema, repair malformed JSON if needed, and warn on unknown refs.

    Unknown evidence IDs are reported as warnings. The story and its original refs are
    retained so a single bad reference does not discard the rest of the compilation.
    """
    repaired = False
    try:
        output = CompilationOutput.model_validate_json(raw_output)
    except (ValidationError, ValueError, TypeError):
        try:
            from json_repair import repair_json

            repaired_data = repair_json(
                raw_output,
                return_objects=True,
                schema=CompilationOutput,
            )
            output = CompilationOutput.model_validate(repaired_data)
            repaired = True
        except Exception as exc:
            raise CompilationResponseError(
                f"Gemini output could not be recovered into the compilation schema: {exc}"
            ) from exc

    warnings: list[dict[str, Any]] = []
    for story_index, story in enumerate(output.stories):
        unknown_refs = sorted(set(story.evidence_refs) - evidence_ids)
        if unknown_refs:
            warnings.append({
                "type": "unknown_evidence_refs",
                "story_index": story_index,
                "evidence_refs": unknown_refs,
            })

    return output.model_dump(mode="json"), warnings, repaired
