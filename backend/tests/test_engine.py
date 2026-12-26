"""Verification suite for da'vinci's pointer store, deterministic insights, and AG-UI SSE stream."""

from __future__ import annotations

import asyncio
import json
import tempfile
from pathlib import Path

from app.agent.orchestrator import stream_ag_ui_run
from app.agent.schemas import AgUiMessage, AgUiRunInput, ClickedFilter, SharedState, TransformationSpec
from app.engine.pointer_store import PointerStore


async def _collect_events(run_input: AgUiRunInput, store: PointerStore) -> list[dict]:
    events: list[dict] = []
    async for frame in stream_ag_ui_run(run_input, store):
        assert frame.startswith("data: ")
        payload = json.loads(frame[len("data: ") :].strip())
        events.append(payload)
    return events


async def run_all_tests() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        store = PointerStore(data_dir=Path(tmp), sample_rows=10_000)
        datasets = store.list_datasets()
        assert len(datasets) == 1
        meta = datasets[0]
        assert meta.row_count == 10_000
        assert any(a["type"] == "null_dates" for a in meta.quality_alerts), "Expected null_dates quality alert"

        # 1. Verify Human-in-the-Loop Interrupt triggers on unresolved null dates
        ev_interrupt = await _collect_events(
            AgUiRunInput(
                messages=[AgUiMessage(role="user", content="Why did Q3 revenue drop?")],
                state=SharedState(active_dataset_id=meta.dataset_id),
            ),
            store,
        )
        types = [e["type"] for e in ev_interrupt]
        assert "RUN_STARTED" in types and "STATE_SNAPSHOT" in types and "RUN_FINISHED" in types
        interrupt_events = [e for e in ev_interrupt if e["type"] == "CUSTOM" and e["name"] == "INTERRUPT"]
        assert len(interrupt_events) == 1, "Expected HITL INTERRUPT event"

        # 2. Resume from Interrupt with 'drop' strategy -> verify Chart + Factsheet + Narrative + Follow-ups
        ev_resumed = await _collect_events(
            AgUiRunInput(
                messages=[AgUiMessage(role="user", content="Why did Q3 revenue drop?")],
                state=SharedState(active_dataset_id=meta.dataset_id),
                resumeInterrupt={"optionId": "drop", "resumePrompt": "Why did Q3 revenue drop?"},
            ),
            store,
        )
        tool_results = [e for e in ev_resumed if e["type"] == "TOOL_CALL_RESULT"]
        assert len(tool_results) == 1
        chart_spec = json.loads(tool_results[0]["content"])
        assert chart_spec["factsheet"]["trend"] is not None
        assert chart_spec["factsheet"]["row_count_scanned"] < 10_000  # null dates dropped!
        followups = [e for e in ev_resumed if e["type"] == "CUSTOM" and e["name"] == "FOLLOW_UP_SUGGESTIONS"]
        assert len(followups) == 1 and len(followups[0]["value"]["items"]) >= 3

        # 3. Verify Click-to-Ask targeted slice
        ev_click = await _collect_events(
            AgUiRunInput(
                messages=[AgUiMessage(role="user", content="Explain NSW in 2026-11")],
                state=SharedState(
                    active_dataset_id=meta.dataset_id,
                    transformation_spec=TransformationSpec(null_date_strategy="drop"),
                    active_chart_id=chart_spec["chart_id"],
                    clicked_filter=ClickedFilter(
                        active_chart_id=chart_spec["chart_id"],
                        dimension="month",
                        value="2026-11",
                        action="drilldown",
                    ),
                ),
            ),
            store,
        )
        click_tools = [e for e in ev_click if e["type"] == "TOOL_CALL_RESULT"]
        assert len(click_tools) == 1
        click_chart = json.loads(click_tools[0]["content"])
        assert click_chart["x_dimension"] == "region"
        assert click_chart["factsheet"]["pareto"] is not None

        print("ALL BACKEND TESTS PASSED:", {
            "sample_rows": meta.row_count,
            "null_date_alert": meta.quality_alerts[0]["affected_rows"],
            "trend_peak": chart_spec["factsheet"]["trend"]["peak_label"],
            "trend_trough": chart_spec["factsheet"]["trend"]["trough_label"],
            "click_top_region": click_chart["factsheet"]["pareto"]["top_3"][0]["label"],
        })


if __name__ == "__main__":
    asyncio.run(run_all_tests())
