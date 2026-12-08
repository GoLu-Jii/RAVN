"""Background execution and draft persistence for the Compilation Engine."""

from datetime import date, datetime, timezone
from typing import Any

from app.db.database import SessionLocal
from app.intelligence_desk.compilation.context_builder import build_compilation_context
from app.intelligence_desk.compilation.llm import generate_compilation
from app.intelligence_desk.compilation.prompt import build_compilation_prompt
from app.intelligence_desk.compilation.validation import parse_compilation_response
from app.intelligence_desk.models import IntelligenceBriefing, IntelligenceRun


def _input_run_ids(
    intelligence_run_id: int,
    signal_run_id: int | None,
) -> dict[str, int | None]:
    return {
        "intelligence": intelligence_run_id,
        "signal_detector": signal_run_id,
    }


def _coverage_gaps(coverage: dict[str, str]) -> list[str]:
    labels = {
        "company_scout": "Company Scout",
        "ecosystem_researcher": "Ecosystem Researcher",
        "signal_detector": "Signal Detector",
    }
    return [
        f"{labels[source]} input is {source_status.replace('_', ' ')}."
        for source, source_status in coverage.items()
        if source_status not in {"available"}
    ]


def _save_briefing_draft(
    db,
    target_id: int,
    week_start: date,
    week_end: date,
    content: dict[str, Any],
) -> bool:
    briefing = db.query(IntelligenceBriefing).filter_by(
        target_id=target_id,
        week_start_date=week_start,
    ).first()
    if briefing is not None and briefing.status == "published":
        return False
    if briefing is None:
        briefing = IntelligenceBriefing(
            target_id=target_id,
            week_start_date=week_start,
            week_end_date=week_end,
            status="draft",
            content=content,
        )
        db.add(briefing)
    else:
        briefing.week_end_date = week_end
        briefing.status = "draft"
        briefing.content = content
        briefing.published_at = None
    return True


def run_compilation_background(
    run_id: int,
    target_id: int,
    week_start: date,
    week_end: date,
    intelligence_run_id: int,
    signal_run_id: int | None,
) -> None:
    """Build context, compile once, recover/validate, and save the draft and run."""
    run_ids = _input_run_ids(intelligence_run_id, signal_run_id)
    db = SessionLocal()
    raw_response: str | None = None
    try:
        run = db.query(IntelligenceRun).filter_by(id=run_id, target_id=target_id).first()
        if run is None:
            return
        run.status = "running"
        run.started_at = datetime.now(timezone.utc)
        run.result = {
            "compilation_engine": {
                "status": "running",
                "input_run_ids": run_ids,
                "result": None,
                "error": None,
            }
        }
        db.commit()

        context = build_compilation_context(
            db,
            target_id,
            intelligence_run_id,
            signal_run_id,
        )
        raw_response, model_name = generate_compilation(build_compilation_prompt(context))
        output, warnings, repaired = parse_compilation_response(
            raw_response,
            {item["id"] for item in context["evidence_index"]},
        )

        coverage = context["source_coverage"]
        for gap in _coverage_gaps(coverage):
            if gap not in output["coverage_gaps"]:
                output["coverage_gaps"].append(gap)

        draft_content = {
            **output,
            "input_run_ids": run_ids,
            "source_coverage": coverage,
            "evidence_index": context["evidence_index"],
        }
        briefing_saved = _save_briefing_draft(
            db, target_id, week_start, week_end, draft_content
        )
        if not briefing_saved:
            warnings.append({
                "type": "published_briefing_preserved",
                "message": "An existing published briefing was left unchanged; this draft is available in the run result.",
            })

        run = db.query(IntelligenceRun).filter_by(id=run_id, target_id=target_id).first()
        if run is not None:
            run.status = "succeeded"
            run.error = None
            run.finished_at = datetime.now(timezone.utc)
            run.result = {
                "compilation_engine": {
                    "status": "succeeded",
                    "input_run_ids": run_ids,
                    "result": {
                        "draft": output,
                        "source_coverage": coverage,
                        "evidence_index": context["evidence_index"],
                        "raw_response": raw_response,
                        "model": model_name,
                        "repair_applied": repaired,
                        "validation_warnings": warnings,
                        "briefing_saved": briefing_saved,
                    },
                    "error": None,
                }
            }
            db.commit()
    except Exception as exc:
        db.rollback()
        run = db.query(IntelligenceRun).filter_by(id=run_id, target_id=target_id).first()
        if run is not None:
            error = f"{type(exc).__name__}: {exc}"[:4000]
            run.status = "failed"
            run.error = error
            run.finished_at = datetime.now(timezone.utc)
            run.result = {
                "compilation_engine": {
                    "status": "failed",
                    "input_run_ids": run_ids,
                    "result": {
                        "raw_response": raw_response,
                    },
                    "error": error,
                }
            }
            db.commit()
    finally:
        db.close()
