from __future__ import annotations

import sqlite3
from time import perf_counter
from typing import TypedDict, cast

from fastapi import UploadFile

try:
    from langgraph.graph import END, START, StateGraph
    from langgraph.checkpoint.sqlite import SqliteSaver
    from langgraph.checkpoint.postgres import PostgresSaver
    from langgraph.checkpoint.serde.jsonplus import JsonPlusSerializer
except ImportError:  # pragma: no cover - requirements install the real graph runtime
    END = START = StateGraph = None  # type: ignore[assignment]
    SqliteSaver = None  # type: ignore[assignment]
    PostgresSaver = None  # type: ignore[assignment]
    JsonPlusSerializer = None  # type: ignore[assignment]

from app.agents import (
    ExtractionAgent,
    KnowledgeAgent,
    PersistenceAgent,
    ReportWriterAgent,
    SafetyAgent,
    TrendAnalysisAgent,
)
from app.config import Settings, get_settings
from app.knowledge import MedicalKnowledgeBase
from app.models import (
    AgentTraceStep,
    AnalysisResult,
    MetricObservation,
    PatientInfo,
)
from app.parser import ReportParser
from app.repository_factory import Repository, create_report_repository
from app.tools import MedicalToolbox, ToolExecutionPolicy


class PipelineState(TypedDict, total=False):
    text: str
    filename: str
    use_history: bool
    allow_demo_history: bool
    owner_id: str
    workflow_id: str
    warnings: list[str]
    patient: PatientInfo
    metrics: list[MetricObservation]
    summary: str
    markdown: str
    safety_notes: list[str]
    agent_trace: list[AgentTraceStep]
    result: AnalysisResult
    engine: str


class HealthLensPipeline:
    def __init__(
        self,
        settings: Settings | None = None,
        repository: Repository | None = None,
    ):
        self.settings = settings or get_settings()
        self.knowledge = MedicalKnowledgeBase(
            self.settings.data_dir / "medical_knowledge.json"
        )
        self.repository = repository or create_report_repository(self.settings)
        self._checkpoint_connection: sqlite3.Connection | None = None
        self._postgres_checkpoint_context = None
        self.checkpointer = self._build_checkpointer()
        self.toolbox = MedicalToolbox(
            knowledge=self.knowledge,
            repository=self.repository,
            history_file=self.settings.data_dir / "sample_history.json",
        )
        self.parser = ReportParser(self.settings, self.knowledge)
        self.extraction_agent = ExtractionAgent(self.knowledge)
        self.knowledge_agent = KnowledgeAgent(self.toolbox)
        self.trend_agent = TrendAnalysisAgent()
        self.safety_agent = SafetyAgent()
        self.writer_agent = ReportWriterAgent()
        self.persistence_agent = PersistenceAgent(self.repository)
        self.graph = self._build_graph()

    @property
    def graph_enabled(self) -> bool:
        return self.graph is not None

    async def analyze_upload(
        self,
        upload: UploadFile,
        owner_id: str = "local-user",
        allow_demo_history: bool = False,
    ) -> AnalysisResult:
        text, warnings = await self.parser.parse_upload(upload)
        return self.analyze_text(
            text=text,
            filename=upload.filename or "upload",
            use_history=True,
            allow_demo_history=allow_demo_history,
            owner_id=owner_id,
            warnings=warnings,
        )

    def analyze_text(
        self,
        text: str,
        filename: str = "manual-report.txt",
        use_history: bool = True,
        allow_demo_history: bool = False,
        owner_id: str = "local-user",
        workflow_id: str | None = None,
        warnings: list[str] | None = None,
    ) -> AnalysisResult:
        workflow_id = workflow_id or self.repository.create_workflow_id()
        self.repository.create_workflow(workflow_id, owner_id)
        initial_state: PipelineState = {
            "text": text,
            "filename": filename,
            "use_history": use_history,
            "allow_demo_history": allow_demo_history,
            "owner_id": owner_id,
            "workflow_id": workflow_id,
            "warnings": list(warnings or []),
            "agent_trace": [],
            "engine": "langgraph" if self.graph_enabled else "fallback",
        }
        try:
            if self.graph is not None:
                final_state = cast(
                    PipelineState,
                    self.graph.invoke(
                        initial_state,
                        config={"configurable": {"thread_id": workflow_id}},
                    ),
                )
            else:
                final_state = self._run_fallback(initial_state)
            result = cast(AnalysisResult, final_state["result"])
            self.repository.complete_workflow(workflow_id, result.report_id)
            return result
        except Exception as exc:
            self.repository.fail_workflow(workflow_id, str(exc))
            raise

    def _build_checkpointer(self):
        if self.settings.postgres_enabled:
            if PostgresSaver is None or not self.settings.database_url:
                return None
            try:
                context = PostgresSaver.from_conn_string(self.settings.database_url)
                saver = context.__enter__()
                saver.serde = self._checkpoint_serializer()
                saver.setup()
                self._postgres_checkpoint_context = context
                return saver
            except Exception:
                self._postgres_checkpoint_context = None
                return None
        if SqliteSaver is None:
            return None
        try:
            self.settings.checkpoint_path.parent.mkdir(parents=True, exist_ok=True)
            self._checkpoint_connection = sqlite3.connect(
                self.settings.checkpoint_path,
                check_same_thread=False,
                timeout=10,
            )
            self._checkpoint_connection.execute("PRAGMA journal_mode=WAL")
            saver = SqliteSaver(
                self._checkpoint_connection,
                serde=self._checkpoint_serializer(),
            )
            saver.setup()
            return saver
        except Exception:
            if self._checkpoint_connection is not None:
                self._checkpoint_connection.close()
                self._checkpoint_connection = None
            return None

    @staticmethod
    def _checkpoint_serializer():
        return JsonPlusSerializer(
            allowed_msgpack_modules=[
                ("app.models", "PatientInfo"),
                ("app.models", "MetricObservation"),
                ("app.models", "ToolCallRecord"),
                ("app.models", "AgentTraceStep"),
                ("app.models", "AnalysisResult"),
            ]
        )

    def _build_graph(self):
        if StateGraph is None:
            return None
        builder = StateGraph(PipelineState)
        builder.add_node("extract", self._extract_node)
        builder.add_node("knowledge", self._knowledge_node)
        builder.add_node("trend", self._trend_node)
        builder.add_node("writer", self._writer_node)
        builder.add_node("safety", self._safety_node)
        builder.add_node("persist", self._persist_node)
        builder.add_edge(START, "extract")
        builder.add_conditional_edges(
            "extract",
            self._route_after_extract,
            {"knowledge": "knowledge", "writer": "writer"},
        )
        builder.add_edge("knowledge", "trend")
        builder.add_edge("trend", "writer")
        builder.add_edge("writer", "safety")
        builder.add_edge("safety", "persist")
        builder.add_edge("persist", END)
        if self.checkpointer is not None:
            return builder.compile(checkpointer=self.checkpointer)
        return builder.compile()

    def _run_fallback(self, state: PipelineState) -> PipelineState:
        current = dict(state)
        current.update(self._extract_node(cast(PipelineState, current)))
        route = self._route_after_extract(cast(PipelineState, current))
        if route == "knowledge":
            current.update(self._knowledge_node(cast(PipelineState, current)))
            current.update(self._trend_node(cast(PipelineState, current)))
        current.update(self._writer_node(cast(PipelineState, current)))
        current.update(self._safety_node(cast(PipelineState, current)))
        current.update(self._persist_node(cast(PipelineState, current)))
        return cast(PipelineState, current)

    def _extract_node(self, state: PipelineState) -> PipelineState:
        warnings = list(state.get("warnings", []))
        patient, metrics, trace = self.extraction_agent.run(
            state.get("text", ""),
            warnings,
        )
        return {
            "warnings": warnings,
            "patient": patient,
            "metrics": metrics,
            "agent_trace": self._append_trace(state, trace),
        }

    def _knowledge_node(self, state: PipelineState) -> PipelineState:
        metrics, trace = self.knowledge_agent.run(state.get("metrics", []))
        return {
            "metrics": metrics,
            "agent_trace": self._append_trace(state, trace),
        }

    def _trend_node(self, state: PipelineState) -> PipelineState:
        started = perf_counter()
        previous_metrics: dict[str, MetricObservation] = {}
        history_tool_calls = []
        if state.get("use_history", True):
            response = self.toolbox.call(
                "get_previous_metrics",
                policy=ToolExecutionPolicy(
                    actor_id=state.get("owner_id", "local-user"),
                    allowed_tools=frozenset({"get_previous_metrics"}),
                    timeout_seconds=self.settings.tool_timeout_seconds,
                ),
                include_demo_history=state.get("allow_demo_history", False),
            )
            history_tool_calls.append(response.record)
            previous_metrics = response.data or {}

        metrics, trace = self.trend_agent.run(
            state.get("metrics", []),
            previous_metrics,
        )
        trace.duration_ms = max(trace.duration_ms, round((perf_counter() - started) * 1000))
        trace.tool_calls = history_tool_calls or trace.tool_calls
        return {
            "metrics": metrics,
            "agent_trace": self._append_trace(state, trace),
        }

    def _writer_node(self, state: PipelineState) -> PipelineState:
        started = perf_counter()
        summary, markdown, safety_notes = self.writer_agent.run(
            patient=state.get("patient", PatientInfo()),
            metrics=state.get("metrics", []),
            warnings=state.get("warnings", []),
        )
        trace = AgentTraceStep(
            agent="ReportWriterAgent",
            action="生成结构化健康解读",
            status="completed",
            detail=f"生成概览与 {len(state.get('metrics', []))} 项指标明细",
            duration_ms=round((perf_counter() - started) * 1000),
        )
        return {
            "summary": summary,
            "markdown": markdown,
            "safety_notes": safety_notes,
            "agent_trace": self._append_trace(state, trace),
        }

    def _safety_node(self, state: PipelineState) -> PipelineState:
        started = perf_counter()
        safe_markdown, extra_notes = self.safety_agent.sanitize(state.get("markdown", ""))
        safety_notes = list(state.get("safety_notes", []))
        safety_notes.extend(extra_notes)
        trace = AgentTraceStep(
            agent="SafetyAgent",
            action="审核诊断性与处方性措辞",
            status="warning" if extra_notes else "completed",
            detail=(
                f"拦截并改写 {len(extra_notes)} 处高风险表述"
                if extra_notes
                else "未发现需要拦截的诊断性或处方性表述"
            ),
            duration_ms=round((perf_counter() - started) * 1000),
        )
        return {
            "markdown": safe_markdown,
            "safety_notes": safety_notes,
            "agent_trace": self._append_trace(state, trace),
        }

    def _persist_node(self, state: PipelineState) -> PipelineState:
        result, trace = self.persistence_agent.run(
            patient=state.get("patient", PatientInfo()),
            metrics=state.get("metrics", []),
            summary=state.get("summary", ""),
            markdown=state.get("markdown", ""),
            safety_notes=state.get("safety_notes", []),
            warnings=state.get("warnings", []),
            filename=state.get("filename", "manual-report.txt"),
            engine=state.get("engine", "langgraph"),
            owner_id=state.get("owner_id", "local-user"),
            workflow_id=state.get("workflow_id", ""),
            prior_trace=state.get("agent_trace", []),
        )
        return {"result": result, "agent_trace": result.agent_trace}

    def get_workflow_snapshot(
        self,
        workflow_id: str,
        owner_id: str,
    ) -> dict | None:
        run = self.repository.get_workflow(workflow_id, owner_id)
        if run is None:
            return None
        payload = {
            "run": run.model_dump(mode="json"),
            "checkpoint_available": False,
            "next_nodes": [],
        }
        if self.graph is None or self.checkpointer is None:
            return payload
        snapshot = self.graph.get_state(
            config={"configurable": {"thread_id": workflow_id}}
        )
        payload["checkpoint_available"] = bool(snapshot)
        payload["next_nodes"] = list(snapshot.next)
        return payload

    def close(self) -> None:
        if self._postgres_checkpoint_context is not None:
            self._postgres_checkpoint_context.__exit__(None, None, None)
            self._postgres_checkpoint_context = None
        if self._checkpoint_connection is not None:
            self._checkpoint_connection.close()
            self._checkpoint_connection = None

    @staticmethod
    def _route_after_extract(state: PipelineState) -> str:
        return "knowledge" if state.get("metrics") else "writer"

    @staticmethod
    def _append_trace(
        state: PipelineState,
        trace: AgentTraceStep,
    ) -> list[AgentTraceStep]:
        return [*state.get("agent_trace", []), trace]


pipeline = HealthLensPipeline()
