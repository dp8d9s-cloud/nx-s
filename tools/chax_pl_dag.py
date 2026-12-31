from __future__ import annotations

from dataclasses import dataclass
from hashlib import sha256
import heapq
import json
import re
from typing import Callable, Sequence

from chax_pl_capabilities import SAFE_TOKEN
from chax_pl_invocation import U64_MAX, normalize_invocation_args
from chax_pl_invocation_plan import InvocationPlan
from chax_pl_vm import CapabilityAdapter, CapabilityResult, ChaXReferenceVm, ChaXVmTrap


ENVELOPE_SCHEMA_VERSION = "chax.pl.envelope.v0.9"
MAX_ENVELOPE_NODES = 128
MAX_NODE_ARGS = 32
PLAN_ID_PATTERN = re.compile(r"^[0-9a-f]{64}$")
ENVELOPE_ID_DOMAIN = b"CHAX-ENVELOPE-v0.9\x00"


class DagValidationError(ValueError):
    pass


class DagExecutionError(RuntimeError):
    pass


@dataclass(frozen=True)
class InvocationNode:
    node_id: str
    plan_id: str
    args: tuple[object, ...] = ()
    dependencies: tuple[str, ...] = ()


@dataclass(frozen=True)
class InvocationEnvelope:
    request_id: str
    nodes: tuple[InvocationNode, ...]
    parent_request_id: str | None = None


@dataclass(frozen=True)
class CapabilityTrace:
    request_id: str
    node_id: str
    call_index: int
    namespace: int
    action: int
    args: tuple[object, ...]
    result_code: int | None
    confidence: int | None
    delta: tuple[tuple[str, object], ...]
    error: str | None


@dataclass(frozen=True)
class DagNodeResult:
    request_id: str
    node_id: str
    plan_id: str
    execution_index: int
    return_value: object
    steps: int
    halted_pc: int
    capability_trace: tuple[CapabilityTrace, ...]


@dataclass(frozen=True)
class DagExecutionResult:
    envelope_id: str
    request_id: str
    execution_order: tuple[str, ...]
    node_results: tuple[DagNodeResult, ...]
    capability_trace: tuple[CapabilityTrace, ...]


def _validate_safe_token(value: object, role: str) -> str:
    if not isinstance(value, str) or SAFE_TOKEN.fullmatch(value) is None:
        raise DagValidationError(f"{role} must be SAFE_TOKEN")
    return value


def _canonical_arg(value: object) -> dict[str, str]:
    if isinstance(value, bool):
        raise DagValidationError("boolean invocation args are unsupported")
    if isinstance(value, int):
        if not 0 <= value <= U64_MAX:
            raise DagValidationError("u64 invocation arg out of range")
        return {"kind": "u64", "value": str(value)}
    if isinstance(value, str):
        _validate_safe_token(value, "token invocation arg")
        return {"kind": "token", "value": value}
    raise DagValidationError(
        f"unsupported invocation arg type {type(value).__name__}"
    )


def validate_envelope_structure(
    envelope: InvocationEnvelope,
) -> dict[str, InvocationNode]:
    _validate_safe_token(envelope.request_id, "request_id")
    if envelope.parent_request_id is not None:
        _validate_safe_token(
            envelope.parent_request_id,
            "parent_request_id",
        )
    if not 1 <= len(envelope.nodes) <= MAX_ENVELOPE_NODES:
        raise DagValidationError("envelope requires 1..128 nodes")

    node_map: dict[str, InvocationNode] = {}
    for node in envelope.nodes:
        _validate_safe_token(node.node_id, "node_id")
        if node.node_id in node_map:
            raise DagValidationError(
                f"duplicate node_id {node.node_id}"
            )
        if PLAN_ID_PATTERN.fullmatch(node.plan_id) is None:
            raise DagValidationError("plan_id must be lowercase SHA-256 hex")
        if len(node.args) > MAX_NODE_ARGS:
            raise DagValidationError("node arg count out of range")
        for value in node.args:
            _canonical_arg(value)

        seen_dependencies: set[str] = set()
        for dependency in node.dependencies:
            _validate_safe_token(dependency, "dependency")
            if dependency == node.node_id:
                raise DagValidationError("node cannot depend on itself")
            if dependency in seen_dependencies:
                raise DagValidationError(
                    f"duplicate dependency {dependency}"
                )
            seen_dependencies.add(dependency)
        node_map[node.node_id] = node

    for node in envelope.nodes:
        for dependency in node.dependencies:
            if dependency not in node_map:
                raise DagValidationError(
                    f"unknown dependency {dependency}"
                )

    return node_map


def deterministic_topological_order(
    envelope: InvocationEnvelope,
) -> tuple[str, ...]:
    node_map = validate_envelope_structure(envelope)
    indegree = {node_id: 0 for node_id in node_map}
    dependents: dict[str, list[str]] = {
        node_id: [] for node_id in node_map
    }

    for node in node_map.values():
        indegree[node.node_id] = len(node.dependencies)
        for dependency in node.dependencies:
            dependents[dependency].append(node.node_id)

    ready = [
        node_id
        for node_id, degree in indegree.items()
        if degree == 0
    ]
    heapq.heapify(ready)
    order: list[str] = []

    while ready:
        node_id = heapq.heappop(ready)
        order.append(node_id)
        for dependent in sorted(dependents[node_id]):
            indegree[dependent] -= 1
            if indegree[dependent] == 0:
                heapq.heappush(ready, dependent)

    if len(order) != len(node_map):
        raise DagValidationError("dependency cycle detected")
    return tuple(order)


def canonical_envelope_bytes(envelope: InvocationEnvelope) -> bytes:
    deterministic_topological_order(envelope)
    nodes = []
    for node in sorted(
        envelope.nodes,
        key=lambda item: item.node_id,
    ):
        nodes.append(
            {
                "node_id": node.node_id,
                "plan_id": node.plan_id,
                "args": [
                    _canonical_arg(value)
                    for value in node.args
                ],
                "dependencies": sorted(node.dependencies),
            }
        )
    payload = {
        "version": ENVELOPE_SCHEMA_VERSION,
        "request_id": envelope.request_id,
        "parent_request_id": envelope.parent_request_id,
        "nodes": nodes,
    }
    return json.dumps(
        payload,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    ).encode("utf-8")


def envelope_id_for(envelope: InvocationEnvelope) -> str:
    digest = sha256()
    digest.update(ENVELOPE_ID_DOMAIN)
    digest.update(canonical_envelope_bytes(envelope))
    return digest.hexdigest()


PlanResolver = Callable[[str], InvocationPlan | None]


def resolve_envelope_plans(
    envelope: InvocationEnvelope,
    *,
    plan_resolver: PlanResolver,
) -> tuple[
    tuple[str, ...],
    dict[str, InvocationPlan],
    dict[str, tuple[object, ...]],
]:
    order = deterministic_topological_order(envelope)
    node_map = {node.node_id: node for node in envelope.nodes}
    plans: dict[str, InvocationPlan] = {}
    normalized_args: dict[str, tuple[object, ...]] = {}

    for node_id in order:
        node = node_map[node_id]
        plan = plan_resolver(node.plan_id)
        if plan is None:
            raise DagValidationError(
                f"unknown PlanID {node.plan_id}"
            )
        if plan.plan_id != node.plan_id:
            raise DagValidationError("PlanID resolver mismatch")
        try:
            args = normalize_invocation_args(
                plan.schema,
                node.args,
            )
        except ValueError as error:
            raise DagValidationError(
                f"node {node_id}: {error}"
            ) from error
        plans[node_id] = plan
        normalized_args[node_id] = args

    return order, plans, normalized_args


class CorrelatingCapabilityAdapter:
    def __init__(
        self,
        inner: CapabilityAdapter | None,
    ) -> None:
        self.inner = inner
        self._request_id: str | None = None
        self._node_id: str | None = None
        self._node_start = 0
        self._traces: list[CapabilityTrace] = []

    def begin_node(
        self,
        request_id: str,
        node_id: str,
    ) -> None:
        if self._node_id is not None:
            raise RuntimeError("correlation node already active")
        self._request_id = request_id
        self._node_id = node_id
        self._node_start = len(self._traces)

    def end_node(self) -> tuple[CapabilityTrace, ...]:
        if self._node_id is None:
            raise RuntimeError("no active correlation node")
        traces = tuple(self._traces[self._node_start :])
        self._request_id = None
        self._node_id = None
        return traces

    @property
    def traces(self) -> tuple[CapabilityTrace, ...]:
        return tuple(self._traces)

    def call(
        self,
        namespace: int,
        action: int,
        args: Sequence[object],
    ) -> CapabilityResult:
        if self._request_id is None or self._node_id is None:
            raise ChaXVmTrap(
                "capability call missing DAG correlation context"
            )
        call_index = (
            len(self._traces) - self._node_start
        )
        if self.inner is None:
            error = "capability adapter unavailable"
            self._traces.append(
                CapabilityTrace(
                    request_id=self._request_id,
                    node_id=self._node_id,
                    call_index=call_index,
                    namespace=namespace,
                    action=action,
                    args=tuple(args),
                    result_code=None,
                    confidence=None,
                    delta=(),
                    error=error,
                )
            )
            raise ChaXVmTrap(error)

        try:
            result = self.inner.call(
                namespace,
                action,
                args,
            )
        except Exception as error:
            self._traces.append(
                CapabilityTrace(
                    request_id=self._request_id,
                    node_id=self._node_id,
                    call_index=call_index,
                    namespace=namespace,
                    action=action,
                    args=tuple(args),
                    result_code=None,
                    confidence=None,
                    delta=(),
                    error=str(error),
                )
            )
            raise

        delta = tuple(
            sorted((result.delta or {}).items())
        )
        self._traces.append(
            CapabilityTrace(
                request_id=self._request_id,
                node_id=self._node_id,
                call_index=call_index,
                namespace=namespace,
                action=action,
                args=tuple(args),
                result_code=result.result_code,
                confidence=result.confidence,
                delta=delta,
                error=result.error,
            )
        )
        return result


class SequentialDagExecutor:
    def __init__(
        self,
        *,
        vm: ChaXReferenceVm,
        plan_resolver: PlanResolver,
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

    def execute(
        self,
        envelope: InvocationEnvelope,
    ) -> DagExecutionResult:
        order, plans, normalized_args = resolve_envelope_plans(
            envelope,
            plan_resolver=self.plan_resolver,
        )
        node_map = {
            node.node_id: node
            for node in envelope.nodes
        }
        previous_adapter = self.vm.capability_adapter
        self.vm.capability_adapter = self.correlator
        results: list[DagNodeResult] = []
        envelope_trace_start = len(self.correlator.traces)

        try:
            for execution_index, node_id in enumerate(order):
                node = node_map[node_id]
                plan = plans[node_id]
                self.correlator.begin_node(
                    envelope.request_id,
                    node_id,
                )
                try:
                    vm_result = self.vm.invoke_package_bytes(
                        plan.package,
                        schema=plan.schema,
                        args=normalized_args[node_id],
                    )
                except Exception as error:
                    try:
                        self.correlator.end_node()
                    except RuntimeError:
                        pass
                    raise DagExecutionError(
                        f"request {envelope.request_id} "
                        f"node {node_id} failed: {error}"
                    ) from error

                node_trace = self.correlator.end_node()
                results.append(
                    DagNodeResult(
                        request_id=envelope.request_id,
                        node_id=node_id,
                        plan_id=node.plan_id,
                        execution_index=execution_index,
                        return_value=vm_result.return_value,
                        steps=vm_result.steps,
                        halted_pc=vm_result.halted_pc,
                        capability_trace=node_trace,
                    )
                )
        finally:
            self.vm.capability_adapter = previous_adapter

        return DagExecutionResult(
            envelope_id=envelope_id_for(envelope),
            request_id=envelope.request_id,
            execution_order=order,
            node_results=tuple(results),
            capability_trace=self.correlator.traces[envelope_trace_start:],
        )
