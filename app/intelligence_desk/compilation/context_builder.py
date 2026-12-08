"""Load one combined agent run and attach source references for compilation."""

import re
from typing import Any

from sqlalchemy.orm import Session

from app.events.models import Event
from app.intelligence_desk.models import IntelligenceRun
from app.targets.models import Target
from app.weekly.models import DetectedSignal, SignalDetectionRun, WeeklyLead


_URL_PATTERN = re.compile(r"https?://[^\s<>\"'\]]+", re.IGNORECASE)
_SIGNAL_OK = {"succeeded", "no_signals"}


class CompilationInputError(ValueError):
    """Raised when selected runs cannot be used for the requested compilation."""


def validate_compilation_run_ids(
    db: Session,
    target_id: int,
    intelligence_run_id: int,
    signal_run_id: int | None,
) -> tuple[IntelligenceRun, SignalDetectionRun | None]:
    """Load the combined run and verify that the optional signal run matches it."""
    intelligence_run = db.query(IntelligenceRun).filter_by(
        id=intelligence_run_id, target_id=target_id
    ).first()
    if intelligence_run is None:
        raise CompilationInputError("Intelligence run was not found for this target.")
    if intelligence_run.status in {"queued", "running"}:
        raise CompilationInputError(f"Intelligence run {intelligence_run_id} has not finished.")
    if intelligence_run.status not in {"succeeded", "partial", "failed"}:
        raise CompilationInputError(
            f"Intelligence run has unsupported status {intelligence_run.status!r}."
        )

    desk = intelligence_run.result.get("intelligence_desk", {}) if isinstance(intelligence_run.result, dict) else {}
    agent_results = desk.get("result") if isinstance(desk, dict) else None
    if not isinstance(agent_results, dict):
        raise CompilationInputError("Run does not contain combined Company Scout and Ecosystem results.")

    signal_run = None
    if signal_run_id is not None:
        signal_run = db.query(SignalDetectionRun).filter_by(
            id=signal_run_id, target_id=target_id
        ).first()
        if signal_run is None:
            raise CompilationInputError("Signal Detector run was not found for this target.")
        if signal_run.week_start_date != intelligence_run.week_start_date:
            raise CompilationInputError("Signal Detector run must match the intelligence run week.")
        if signal_run.status in {"queued", "running"}:
            raise CompilationInputError(f"Signal Detector run {signal_run_id} has not finished.")
        if signal_run.status not in (_SIGNAL_OK | {"failed"}):
            raise CompilationInputError(f"Signal Detector run has unsupported status {signal_run.status!r}.")

    return intelligence_run, signal_run


def _agent_input(run: IntelligenceRun, source: str) -> dict[str, Any]:
    desk = run.result.get("intelligence_desk", {}) if isinstance(run.result, dict) else {}
    results = desk.get("result", {}) if isinstance(desk, dict) else {}
    payload = results.get(source, {}) if isinstance(results, dict) else {}
    payload = payload if isinstance(payload, dict) else {}
    output = payload.get("result")
    status = payload.get("status", "unavailable")
    usable = status in {"succeeded", "partial"} and isinstance(output, dict)
    return {
        "status": "available" if usable else status,
        "run_id": run.id,
        "output": output if usable else None,
        "error": payload.get("error"),
    }


def _add_evidence(evidence: list[dict], source: str, kind: str, **details) -> None:
    evidence.append({"id": f"E{len(evidence) + 1}", "origin": source, "source_kind": kind, **details})


def _add_agent_evidence(
    output: dict[str, Any] | None,
    source: str,
    evidence: list[dict],
    seen_urls: set[str],
) -> None:
    if not isinstance(output, dict):
        return

    def add_url(url: str, kind: str, **details) -> None:
        url = url.rstrip(".,;:!?)")
        if not url.startswith(("http://", "https://")) or url in seen_urls:
            return
        seen_urls.add(url)
        _add_evidence(evidence, source, kind, url=url, **details)

    for item in output.get("trace", []):
        if not isinstance(item, dict) or item.get("type") != "tool_result":
            continue
        if item.get("status") not in {"checked", "partial"}:
            continue
        kind = item.get("name") or "research_source"
        if item.get("url"):
            add_url(item["url"], kind, title=item.get("title"), published_at=item.get("published_at"), checked_by_tool=True)
        for result in item.get("items") or []:
            if isinstance(result, dict) and result.get("url"):
                add_url(
                    result["url"], kind,
                    title=result.get("title"),
                    published_at=result.get("published_at"),
                    checked_by_tool=True,
                )

    final_output = output.get("final_output")
    if isinstance(final_output, str):
        for url in _URL_PATTERN.findall(final_output):
            add_url(url, "agent_output_reference", checked_by_tool=False)


def build_compilation_context(
    db: Session,
    target_id: int,
    intelligence_run_id: int,
    signal_run_id: int | None,
) -> dict[str, Any]:
    """Build model context from the combined run and optional signal run."""
    run, signal_run = validate_compilation_run_ids(
        db, target_id, intelligence_run_id, signal_run_id
    )
    target = db.query(Target).filter_by(id=target_id).first()
    if target is None:
        raise CompilationInputError("Target not found.")

    scout = _agent_input(run, "company_scout")
    ecosystem = _agent_input(run, "ecosystem_researcher")
    evidence: list[dict] = []
    _add_agent_evidence(scout["output"], "company_scout", evidence, set())
    _add_agent_evidence(ecosystem["output"], "ecosystem_researcher", evidence, set())

    signal_status = "not_provided"
    signal_output = None
    no_matches_reason = None
    if signal_run is not None:
        signal_status = "available" if signal_run.status in _SIGNAL_OK else signal_run.status
        if signal_status == "available":
            signal_output = signal_run.output_json
            no_matches_reason = (signal_output or {}).get("no_matches_reason")
            signals = db.query(DetectedSignal).filter_by(run_id=signal_run.id).order_by(
                DetectedSignal.signal_index.asc()
            ).all()
            lead_ids = {
                lead_id for signal in signals
                for lead_id in (signal.current_lead_ids or []) + (signal.historical_lead_ids or [])
            }
            leads = db.query(WeeklyLead).filter(
                WeeklyLead.target_id == target_id,
                WeeklyLead.id.in_(lead_ids) if lead_ids else False,
            ).order_by(WeeklyLead.week_start_date.asc(), WeeklyLead.lead_index.asc()).all()
            event_ids = {
                event_id for lead in leads for event_id in (lead.source_event_ids or [])
            }
            events = db.query(Event).filter(
                Event.target_id == target_id,
                Event.id.in_(event_ids) if event_ids else False,
            ).order_by(Event.id.asc()).all()

            for signal in signals:
                _add_evidence(
                    evidence, "signal_detector", "detected_signal",
                    signal_id=signal.id,
                    title=signal.title,
                    summary=signal.description,
                    related_lead_ids=(signal.current_lead_ids or []) + (signal.historical_lead_ids or []),
                )
            for lead in leads:
                _add_evidence(
                    evidence, "signal_detector", "weekly_lead",
                    lead_id=lead.id,
                    week_start=lead.week_start_date.isoformat(),
                    summary=lead.description,
                    source_event_ids=lead.source_event_ids or [],
                )
            for event in events:
                _add_evidence(
                    evidence, "signal_detector", "daily_event",
                    event_id=event.id,
                    source_type=event.source_type,
                    title=event.title,
                    url=event.url,
                    event_date=event.event_date.isoformat() if event.event_date else None,
                    collection_date=event.collection_date.isoformat(),
                    date_basis=event.date_basis,
                    summary=event.one_liner,
                )

    coverage = {
        "company_scout": scout["status"],
        "ecosystem_researcher": ecosystem["status"],
        "signal_detector": signal_status,
    }
    if "available" not in coverage.values():
        raise CompilationInputError("No successful source output is available to compile.")

    return {
        "target": {"id": target.id, "name": target.name},
        "reporting_period": {
            "week_start": run.week_start_date.isoformat(),
            "week_end": run.week_end_date.isoformat(),
        },
        "input_run_ids": {
            "intelligence": run.id,
            "signal_detector": signal_run.id if signal_run else None,
        },
        "source_coverage": coverage,
        "company_scout": scout,
        "ecosystem_researcher": ecosystem,
        "signal_detector": {
            "status": signal_status,
            "run_id": signal_run.id if signal_run else None,
            "output": signal_output,
            "no_matches_reason": no_matches_reason,
        },
        "evidence_index": evidence,
    }
