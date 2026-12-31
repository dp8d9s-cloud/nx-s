from __future__ import annotations

from dataclasses import dataclass
from threading import Event, Lock
from typing import Callable

from chax_pl_capabilities import SAFE_TOKEN
from chax_pl_dag import (
    CorrelatingCapabilityAdapter,
    DagExecutionError,
    DagNodeResult,
)
from chax_pl_dataflow import (
    DataflowEnvelope,
    ResultArg,
    TypedPlanResolver,
    _literal_value,
    _validate_runtime_result,
    dataflow_envelope_id,
    preflight_dataflow,
)
from chax_pl_invocation import normalize_invocation_args
from chax_pl_vm import CapabilityAdapter, ChaXReferenceVm


class CancellationValidationError(ValueError):
    pass


class _CheckpointCancellation(RuntimeError):
    def __init__(self, checkpoint_id: int) -> None:
        super().__init__(f"cancelled at checkpoint {checkpoint_id}")
        self.checkpoint_id = checkpoint_id


@dataclass(frozen=True)
class CancellationStatus:
    cancellation_id: str
    request_id: str
    node_id: str | None
    checkpoint_id: int | None
    stage: str
    reason: str
    completed_nodes: tuple[str, ...]


@dataclass(frozen=True)
class CooperativeExecutionResult:
    envelope_id: str
    request_id: str
    planned_order: tuple[str, ...]
    completed_order: tuple[str, ...]
    node_results: tuple[DagNodeResult, ...]
    capability_trace: tuple[object, ...]
    cancellation: CancellationStatus | None

    @property
    def cancelled(self) -> bool:
        return self.cancellation is not None


class CancellationControl:
    def __init__(self, cancellation_id: str) -> None:
        if (
            not isinstance(cancellation_id, str)
            or SAFE_TOKEN.fullmatch(cancellation_id) is None
        ):
            raise CancellationValidationError(
                "cancellation_id must be SAFE_TOKEN"
            )
        self.cancellation_id = cancellation_id
        self._event = Event()
        self._lock = Lock()
        self._reason = "REQUESTED"

    def cancel(self, reason: str = "REQUESTED") -> None:
        if (
            not isinstance(reason, str)
            or SAFE_TOKEN.fullmatch(reason) is None
        ):
            raise CancellationValidationError(
                "cancellation reason must be SAFE_TOKEN"
            )
        with self._lock:
            if not self._event.is_set():
                self._reason = reason
                self._event.set()

    @property
    def cancelled(self) -> bool:
        return self._event.is_set()

    @property
    def reason(self) -> str:
        with self._lock:
            return self._reason


class CooperativeDataflowExecutor:
    def __init__(
        self,
        *,
        vm: ChaXReferenceVm,
        plan_resolver: TypedPlanResolver,
        capability_adapter: CapabilityAdapter | None = None,
    ) -> None:
        self.vm = vm
        self.plan_resolver = plan_resolver
        inner = (
            capability_adapter
            if capability_adapter is not None
            else vm.capability_adapter
        )
        self.correlator = CorrelatingCapabilityAdapter(inner)

    def _status(
        self,
        *,
        control: CancellationControl,
        envelope: DataflowEnvelope,
        node_id: str | None,
        checkpoint_id: int | None,
        stage: str,
        results: list[DagNodeResult],
    ) -> CancellationStatus:
        return CancellationStatus(
            cancellation_id=control.cancellation_id,
            request_id=envelope.request_id,
            node_id=node_id,
            checkpoint_id=checkpoint_id,
            stage=stage,
            reason=control.reason,
            completed_nodes=tuple(
                result.node_id for result in results
            ),
        )

    def _result(
        self,
        *,
        envelope: DataflowEnvelope,
        order: tuple[str, ...],
        results: list[DagNodeResult],
        trace_start: int,
        cancellation: CancellationStatus | None,
    ) -> CooperativeExecutionResult:
        return CooperativeExecutionResult(
            envelope_id=dataflow_envelope_id(envelope),
            request_id=envelope.request_id,
            planned_order=order,
            completed_order=tuple(
                result.node_id for result in results
            ),
            node_results=tuple(results),
            capability_trace=self.correlator.traces[trace_start:],
            cancellation=cancellation,
        )

    def execute(
        self,
        envelope: DataflowEnvelope,
        *,
        cancellation: CancellationControl,
    ) -> CooperativeExecutionResult:
        order, plans = preflight_dataflow(
            envelope,
            plan_resolver=self.plan_resolver,
        )
        node_map = {
            node.node_id: node
            for node in envelope.nodes
        }
        previous_adapter = self.vm.capability_adapter
        previous_checkpoint_sink = self.vm.checkpoint_sink
        self.vm.capability_adapter = self.correlator
        trace_start = len(self.correlator.traces)
        results: list[DagNodeResult] = []
        result_by_node: dict[str, DagNodeResult] = {}
        current_node_id: str | None = None

        def checkpoint_sink(checkpoint_id: int) -> None:
            if cancellation.cancelled:
                raise _CheckpointCancellation(checkpoint_id)
            if previous_checkpoint_sink is not None:
                previous_checkpoint_sink(checkpoint_id)
            if cancellation.cancelled:
                raise _CheckpointCancellation(checkpoint_id)

        self.vm.checkpoint_sink = checkpoint_sink

        try:
            for execution_index, node_id in enumerate(order):
                if cancellation.cancelled:
                    status = self._status(
                        control=cancellation,
                        envelope=envelope,
                        node_id=node_id,
                        checkpoint_id=None,
                        stage="before_node",
                        results=results,
                    )
                    return self._result(
                        envelope=envelope,
                        order=order,
                        results=results,
                        trace_start=trace_start,
                        cancellation=status,
                    )

                node = node_map[node_id]
                plan = plans[node_id]
                materialized: list[object] = []
                for source in node.args:
                    if isinstance(source, ResultArg):
                        dependency = result_by_node.get(
                            source.node_id
                        )
                        if dependency is None:
                            raise DagExecutionError(
                                "dependency result unavailable: "
                                f"{source.node_id}"
                            )
                        materialized.append(
                            dependency.return_value
                        )
                    else:
                        materialized.append(
                            _literal_value(source)
                        )

                try:
                    normalized = normalize_invocation_args(
                        plan.schema,
                        tuple(materialized),
                    )
                except ValueError as error:
                    raise DagExecutionError(
                        f"node {node_id} materialized args invalid: "
                        f"{error}"
                    ) from error

                current_node_id = node_id
                self.correlator.begin_node(
                    envelope.request_id,
                    node_id,
                )
                try:
                    vm_result = self.vm.invoke_package_bytes(
                        plan.package,
                        schema=plan.schema,
                        args=normalized,
                    )
                    return_value = _validate_runtime_result(
                        plan.result_kind,
                        vm_result.return_value,
                    )
                except _CheckpointCancellation as error:
                    self.correlator.end_node()
                    status = self._status(
                        control=cancellation,
                        envelope=envelope,
                        node_id=node_id,
                        checkpoint_id=error.checkpoint_id,
                        stage="checkpoint",
                        results=results,
                    )
                    return self._result(
                        envelope=envelope,
                        order=order,
                        results=results,
                        trace_start=trace_start,
                        cancellation=status,
                    )
                except Exception as error:
                    try:
                        self.correlator.end_node()
                    except RuntimeError:
                        pass
                    if isinstance(error, DagExecutionError):
                        raise
                    raise DagExecutionError(
                        f"request {envelope.request_id} "
                        f"node {node_id} failed: {error}"
                    ) from error

                node_trace = self.correlator.end_node()
                node_result = DagNodeResult(
                    request_id=envelope.request_id,
                    node_id=node_id,
                    plan_id=node.plan_id,
                    execution_index=execution_index,
                    return_value=return_value,
                    steps=vm_result.steps,
                    halted_pc=vm_result.halted_pc,
                    capability_trace=node_trace,
                )
                results.append(node_result)
                result_by_node[node_id] = node_result
                current_node_id = None
        finally:
            self.vm.capability_adapter = previous_adapter
            self.vm.checkpoint_sink = previous_checkpoint_sink

        return self._result(
            envelope=envelope,
            order=order,
            results=results,
            trace_start=trace_start,
            cancellation=None,
        )
