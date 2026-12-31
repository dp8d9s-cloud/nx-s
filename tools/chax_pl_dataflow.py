from __future__ import annotations

from dataclasses import dataclass
from hashlib import sha256
import json
from pathlib import Path
from typing import Callable, Sequence

from chax_pl_capabilities import SAFE_TOKEN
from chax_pl_dag import (
    CorrelatingCapabilityAdapter,
    DagExecutionError,
    DagExecutionResult,
    DagNodeResult,
    InvocationEnvelope,
    InvocationNode,
    deterministic_topological_order,
)
from chax_pl_hir_invoke import (
    ParameterizedProgramHIR,
    result_kind_for_parameterized_program,
)
from chax_pl_invocation import (
    InvocationArgSpec,
    InvocationSchema,
    U64_MAX,
    normalize_invocation_args,
)
from chax_pl_invocation_plan import (
    InvocationPlan,
    InvocationPlanCache,
)
from chax_pl_vm import (
    CapabilityAdapter,
    ChaXReferenceVm,
)


DATAFLOW_SCHEMA_VERSION = "chax.pl.dataflow.v1.0"
DATAFLOW_ID_DOMAIN = b"CHAX-DATAFLOW-v1.0\x00"
SUPPORTED_RESULT_KINDS = frozenset({"u64", "token", "bool"})


class DataflowValidationError(ValueError):
    pass


@dataclass(frozen=True)
class LiteralArg:
    value: object


@dataclass(frozen=True)
class ResultArg:
    node_id: str


@dataclass(frozen=True)
class DataflowNode:
    node_id: str
    plan_id: str
    args: tuple[object, ...]
    dependencies: tuple[str, ...] = ()


@dataclass(frozen=True)
class DataflowEnvelope:
    request_id: str
    nodes: tuple[DataflowNode, ...]
    parent_request_id: str | None = None


@dataclass(frozen=True)
class TypedInvocationPlan:
    plan: InvocationPlan
    result_kind: str

    @property
    def plan_id(self) -> str:
        return self.plan.plan_id

    @property
    def source_key(self) -> str:
        return self.plan.source_key

    @property
    def package(self) -> bytes:
        return self.plan.package

    @property
    def schema(self) -> InvocationSchema:
        return self.plan.schema


@dataclass(frozen=True)
class TypedInvocationPlanLookup:
    plan: TypedInvocationPlan
    cache_hit: bool


def compile_typed_invocation_plan(
    node: ParameterizedProgramHIR,
    *,
    registry_path: str | Path,
) -> TypedInvocationPlan:
    cache = InvocationPlanCache()
    base = cache.get_or_compile(
        node,
        registry_path=registry_path,
    ).plan
    result_kind = result_kind_for_parameterized_program(
        node,
        registry_path=registry_path,
    )
    if result_kind not in SUPPORTED_RESULT_KINDS:
        raise ValueError("unsupported typed plan result kind")
    return TypedInvocationPlan(base, result_kind)


class TypedInvocationPlanCache:
    def __init__(self) -> None:
        self._base = InvocationPlanCache()
        self._typed_by_plan_id: dict[str, TypedInvocationPlan] = {}
        self._typed_by_source_key: dict[str, str] = {}

    @property
    def hits(self) -> int:
        return self._base.hits

    @property
    def misses(self) -> int:
        return self._base.misses

    @property
    def compiles(self) -> int:
        return self._base.compiles

    def get_or_compile(
        self,
        node: ParameterizedProgramHIR,
        *,
        registry_path: str | Path,
    ) -> TypedInvocationPlanLookup:
        base_lookup = self._base.get_or_compile(
            node,
            registry_path=registry_path,
        )
        source_key = base_lookup.plan.source_key
        existing_id = self._typed_by_source_key.get(source_key)
        if existing_id is not None:
            existing = self._typed_by_plan_id[existing_id]
            return TypedInvocationPlanLookup(
                existing,
                base_lookup.cache_hit,
            )

        result_kind = result_kind_for_parameterized_program(
            node,
            registry_path=registry_path,
        )
        if result_kind not in SUPPORTED_RESULT_KINDS:
            raise ValueError("unsupported typed plan result kind")

        existing_plan = self._typed_by_plan_id.get(
            base_lookup.plan.plan_id
        )
        if (
            existing_plan is not None
            and existing_plan.result_kind != result_kind
        ):
            raise ValueError("PlanID result_kind metadata mismatch")

        typed = existing_plan or TypedInvocationPlan(
            base_lookup.plan,
            result_kind,
        )
        self._typed_by_plan_id[typed.plan_id] = typed
        self._typed_by_source_key[source_key] = typed.plan_id
        return TypedInvocationPlanLookup(
            typed,
            base_lookup.cache_hit,
        )

    def get_by_plan_id(
        self,
        plan_id: str,
    ) -> TypedInvocationPlan | None:
        return self._typed_by_plan_id.get(plan_id)


TypedPlanResolver = Callable[[str], TypedInvocationPlan | None]


def _safe_token(value: object, role: str) -> str:
    if not isinstance(value, str) or SAFE_TOKEN.fullmatch(value) is None:
        raise DataflowValidationError(
            f"{role} must be SAFE_TOKEN"
        )
    return value


def _literal_value(source: object) -> object:
    if isinstance(source, LiteralArg):
        return source.value
    if isinstance(source, ResultArg):
        raise TypeError("result reference is not a literal")
    return source


def _canonical_literal(value: object) -> dict[str, str]:
    if isinstance(value, bool):
        raise DataflowValidationError(
            "boolean literal arg is unsupported"
        )
    if isinstance(value, int):
        if not 0 <= value <= U64_MAX:
            raise DataflowValidationError(
                "literal u64 out of range"
            )
        return {"kind": "u64", "value": str(value)}
    if isinstance(value, str):
        _safe_token(value, "literal token")
        return {"kind": "token", "value": value}
    raise DataflowValidationError(
        f"unsupported literal arg type {type(value).__name__}"
    )


def _canonical_arg_source(source: object) -> dict[str, object]:
    if isinstance(source, ResultArg):
        _safe_token(source.node_id, "result reference")
        return {
            "source": "result",
            "node_id": source.node_id,
        }
    value = _literal_value(source)
    return {
        "source": "literal",
        "value": _canonical_literal(value),
    }


def _as_v09_envelope(
    envelope: DataflowEnvelope,
) -> InvocationEnvelope:
    nodes = tuple(
        InvocationNode(
            node_id=node.node_id,
            plan_id=node.plan_id,
            args=(),
            dependencies=node.dependencies,
        )
        for node in envelope.nodes
    )
    return InvocationEnvelope(
        request_id=envelope.request_id,
        parent_request_id=envelope.parent_request_id,
        nodes=nodes,
    )


def deterministic_dataflow_order(
    envelope: DataflowEnvelope,
) -> tuple[str, ...]:
    for node in envelope.nodes:
        for source in node.args:
            _canonical_arg_source(source)
    return deterministic_topological_order(
        _as_v09_envelope(envelope)
    )


def canonical_dataflow_bytes(
    envelope: DataflowEnvelope,
) -> bytes:
    deterministic_dataflow_order(envelope)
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
                    _canonical_arg_source(source)
                    for source in node.args
                ],
                "dependencies": sorted(node.dependencies),
            }
        )
    payload = {
        "version": DATAFLOW_SCHEMA_VERSION,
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


def dataflow_envelope_id(
    envelope: DataflowEnvelope,
) -> str:
    digest = sha256()
    digest.update(DATAFLOW_ID_DOMAIN)
    digest.update(canonical_dataflow_bytes(envelope))
    return digest.hexdigest()


def _validate_literal_for_spec(
    spec: InvocationArgSpec,
    value: object,
) -> object:
    schema = InvocationSchema((spec,))
    try:
        return normalize_invocation_args(
            schema,
            (value,),
        )[0]
    except ValueError as error:
        raise DataflowValidationError(
            str(error)
        ) from error


def _validate_runtime_result(
    kind: str,
    value: object,
) -> object:
    if kind == "u64":
        if (
            isinstance(value, bool)
            or not isinstance(value, int)
            or not 0 <= value <= U64_MAX
        ):
            raise DagExecutionError(
                "typed plan returned non-u64 result"
            )
        return value
    if kind == "token":
        if (
            not isinstance(value, str)
            or SAFE_TOKEN.fullmatch(value) is None
        ):
            raise DagExecutionError(
                "typed plan returned non-token result"
            )
        return value
    if kind == "bool":
        if (
            isinstance(value, bool)
            or not isinstance(value, int)
            or value not in (0, 1)
        ):
            raise DagExecutionError(
                "typed plan returned non-bool result"
            )
        return value
    raise DagExecutionError(
        f"unsupported typed plan result kind {kind}"
    )


def preflight_dataflow(
    envelope: DataflowEnvelope,
    *,
    plan_resolver: TypedPlanResolver,
) -> tuple[
    tuple[str, ...],
    dict[str, TypedInvocationPlan],
]:
    order = deterministic_dataflow_order(envelope)
    node_map = {
        node.node_id: node
        for node in envelope.nodes
    }
    plans: dict[str, TypedInvocationPlan] = {}

    for node_id in order:
        node = node_map[node_id]
        plan = plan_resolver(node.plan_id)
        if plan is None:
            raise DataflowValidationError(
                f"unknown PlanID {node.plan_id}"
            )
        if plan.plan_id != node.plan_id:
            raise DataflowValidationError(
                "PlanID resolver mismatch"
            )
        if plan.result_kind not in SUPPORTED_RESULT_KINDS:
            raise DataflowValidationError(
                "unsupported source result kind"
            )
        plans[node_id] = plan

    for node_id in order:
        node = node_map[node_id]
        plan = plans[node_id]
        if len(node.args) != len(plan.schema.args):
            raise DataflowValidationError(
                f"node {node_id}: invocation arg_count mismatch"
            )

        dependencies = set(node.dependencies)
        for index, (source, spec) in enumerate(
            zip(node.args, plan.schema.args)
        ):
            if isinstance(source, ResultArg):
                _safe_token(
                    source.node_id,
                    "result reference",
                )
                if source.node_id not in node_map:
                    raise DataflowValidationError(
                        f"node {node_id}: unknown result reference "
                        f"{source.node_id}"
                    )
                if source.node_id not in dependencies:
                    raise DataflowValidationError(
                        f"node {node_id}: result reference "
                        f"{source.node_id} is not a declared dependency"
                    )
                source_plan = plans[source.node_id]
                if source_plan.result_kind != spec.kind:
                    raise DataflowValidationError(
                        f"node {node_id} arg[{index}]: result kind "
                        f"{source_plan.result_kind} does not match "
                        f"destination kind {spec.kind}"
                    )
                continue

            value = _literal_value(source)
            try:
                _validate_literal_for_spec(
                    spec,
                    value,
                )
            except DataflowValidationError as error:
                raise DataflowValidationError(
                    f"node {node_id} arg[{index}]: {error}"
                ) from error

    return order, plans


class SequentialDataflowExecutor:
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
        self.correlator = CorrelatingCapabilityAdapter(
            inner
        )

    def execute(
        self,
        envelope: DataflowEnvelope,
    ) -> DagExecutionResult:
        order, plans = preflight_dataflow(
            envelope,
            plan_resolver=self.plan_resolver,
        )
        node_map = {
            node.node_id: node
            for node in envelope.nodes
        }
        previous_adapter = self.vm.capability_adapter
        self.vm.capability_adapter = self.correlator
        envelope_trace_start = len(
            self.correlator.traces
        )
        results: list[DagNodeResult] = []
        result_by_node: dict[str, DagNodeResult] = {}

        try:
            for execution_index, node_id in enumerate(order):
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
                                f"dependency result unavailable: "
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
        finally:
            self.vm.capability_adapter = previous_adapter

        return DagExecutionResult(
            envelope_id=dataflow_envelope_id(
                envelope
            ),
            request_id=envelope.request_id,
            execution_order=order,
            node_results=tuple(results),
            capability_trace=self.correlator.traces[
                envelope_trace_start:
            ],
        )
