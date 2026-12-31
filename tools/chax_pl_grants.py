from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, Mapping, Sequence

from chax_pl_capabilities import load_capability_bindings
from chax_pl_cancellation import (
    CancellationControl,
    CancellationStatus,
    CooperativeExecutionResult,
)
from chax_pl_dag import (
    CorrelatingCapabilityAdapter,
    DagExecutionError,
    DagNodeResult,
)
from chax_pl_dataflow import (
    DataflowEnvelope,
    ResultArg,
    TypedInvocationPlan,
    TypedPlanResolver,
    _literal_value,
    _validate_runtime_result,
    dataflow_envelope_id,
    preflight_dataflow,
)
from chax_pl_invocation import normalize_invocation_args
from chax_pl_package import decode_package
from chax_pl_plan_cache import canonical_registry_fingerprint
from chax_pl_vm import (
    CapabilityAdapter,
    CapabilityResult,
    ChaXReferenceVm,
    ChaXVmTrap,
)


CapabilityPair = tuple[int, int]


class CapabilityGrantValidationError(ValueError):
    pass


class _GrantCheckpointCancellation(RuntimeError):
    def __init__(self, checkpoint_id: int) -> None:
        super().__init__(f"cancelled at checkpoint {checkpoint_id}")
        self.checkpoint_id = checkpoint_id


def _normalize_capability_pair(value: object) -> CapabilityPair:
    if (
        not isinstance(value, tuple)
        or len(value) != 2
        or isinstance(value[0], bool)
        or isinstance(value[1], bool)
        or not isinstance(value[0], int)
        or not isinstance(value[1], int)
        or not 0 <= value[0] <= 0xFF
        or not 0 <= value[1] <= 0xFF
    ):
        raise CapabilityGrantValidationError(
            "capability grant entry must be (u8 namespace, u8 action)"
        )
    return value[0], value[1]


def normalize_capability_grant(
    values: Iterable[object],
) -> frozenset[CapabilityPair]:
    normalized = {
        _normalize_capability_pair(value)
        for value in values
    }
    return frozenset(normalized)


def registry_read_capabilities(
    registry_path: str | Path,
) -> frozenset[CapabilityPair]:
    bindings = load_capability_bindings(registry_path)
    return frozenset(
        key
        for key, binding in bindings.items()
        if binding.effect == "read"
    )


class CapabilityRequirementCache:
    def __init__(self, registry_path: str | Path) -> None:
        self.registry_path = Path(registry_path)
        self.registry_fingerprint = canonical_registry_fingerprint(
            self.registry_path
        )
        self.bindings = load_capability_bindings(
            self.registry_path
        )
        self.global_reads = frozenset(
            key
            for key, binding in self.bindings.items()
            if binding.effect == "read"
        )
        self._requirements: dict[
            tuple[str, str],
            frozenset[CapabilityPair],
        ] = {}
        self.hits = 0
        self.misses = 0

    def required_for(
        self,
        plan: TypedInvocationPlan,
    ) -> frozenset[CapabilityPair]:
        key = (
            plan.plan_id,
            self.registry_fingerprint,
        )
        cached = self._requirements.get(key)
        if cached is not None:
            self.hits += 1
            return cached

        self.misses += 1
        package = decode_package(
            plan.package,
            allowed_capabilities=self.bindings.keys(),
            allow_entry_args=True,
        )
        required: set[CapabilityPair] = set()
        for function in package.module.functions:
            for instruction in function.program.instructions:
                if instruction.opcode != 0x30:
                    continue
                _, namespace, action, _, _ = instruction.operands
                pair = (namespace, action)
                binding = self.bindings.get(pair)
                if binding is None:
                    raise CapabilityGrantValidationError(
                        "plan references unknown capability "
                        f"{namespace:02X}:{action:02X}"
                    )
                if binding.effect != "read":
                    raise CapabilityGrantValidationError(
                        "plan requires non-read capability "
                        f"{namespace:02X}:{action:02X}"
                    )
                required.add(pair)

        result = frozenset(required)
        self._requirements[key] = result
        return result


def required_read_capabilities(
    plan: TypedInvocationPlan,
    *,
    registry_path: str | Path,
) -> frozenset[CapabilityPair]:
    return CapabilityRequirementCache(
        registry_path
    ).required_for(plan)


def preflight_node_grants(
    envelope: DataflowEnvelope,
    *,
    plans: Mapping[str, TypedInvocationPlan],
    node_grants: Mapping[str, Iterable[object]],
    registry_path: str | Path,
    requirement_cache: CapabilityRequirementCache | None = None,
) -> dict[str, frozenset[CapabilityPair]]:
    node_ids = {
        node.node_id
        for node in envelope.nodes
    }
    grant_ids = set(node_grants)

    unknown = sorted(grant_ids - node_ids)
    if unknown:
        raise CapabilityGrantValidationError(
            f"grant supplied for unknown node {unknown[0]}"
        )

    missing = sorted(node_ids - grant_ids)
    if missing:
        raise CapabilityGrantValidationError(
            f"missing capability grant for node {missing[0]}"
        )

    cache = requirement_cache or CapabilityRequirementCache(
        registry_path
    )
    global_reads = cache.global_reads
    required_by_plan: dict[str, frozenset[CapabilityPair]] = {}
    normalized: dict[str, frozenset[CapabilityPair]] = {}

    for node in envelope.nodes:
        grant = normalize_capability_grant(
            node_grants[node.node_id]
        )
        if not grant.issubset(global_reads):
            invalid = sorted(grant - global_reads)[0]
            raise CapabilityGrantValidationError(
                "node "
                f"{node.node_id}: grant contains non-read or unknown "
                f"capability {invalid[0]:02X}:{invalid[1]:02X}"
            )

        plan = plans[node.node_id]
        required = required_by_plan.get(plan.plan_id)
        if required is None:
            required = cache.required_for(plan)
            required_by_plan[plan.plan_id] = required

        if not required:
            if grant:
                raise CapabilityGrantValidationError(
                    f"node {node.node_id}: pure node requires empty grant"
                )
        elif not required.issubset(grant):
            missing_cap = sorted(required - grant)[0]
            raise CapabilityGrantValidationError(
                "node "
                f"{node.node_id}: grant missing required capability "
                f"{missing_cap[0]:02X}:{missing_cap[1]:02X}"
            )

        normalized[node.node_id] = grant

    return normalized


class GrantEnforcingCapabilityAdapter:
    def __init__(
        self,
        inner: CapabilityAdapter | None,
        *,
        node_grants: Mapping[str, frozenset[CapabilityPair]],
        global_read_capabilities: frozenset[CapabilityPair],
    ) -> None:
        self.inner = inner
        self.node_grants = dict(node_grants)
        self.global_read_capabilities = global_read_capabilities
        self._node_id: str | None = None

    def begin_node(self, node_id: str) -> None:
        if self._node_id is not None:
            raise RuntimeError("grant node already active")
        if node_id not in self.node_grants:
            raise ChaXVmTrap(
                f"missing runtime grant for node {node_id}"
            )
        self._node_id = node_id

    def end_node(self) -> None:
        if self._node_id is None:
            raise RuntimeError("no active grant node")
        self._node_id = None

    @property
    def active_node_id(self) -> str | None:
        return self._node_id

    def call(
        self,
        namespace: int,
        action: int,
        args: Sequence[object],
    ) -> CapabilityResult:
        node_id = self._node_id
        if node_id is None:
            raise ChaXVmTrap(
                "capability call missing grant node context"
            )

        pair = (namespace, action)
        if pair not in self.global_read_capabilities:
            raise ChaXVmTrap(
                "runtime capability grant rejected non-read or unknown "
                f"{namespace:02X}:{action:02X}"
            )
        grant = self.node_grants[node_id]
        if pair not in grant:
            raise ChaXVmTrap(
                "runtime capability grant rejected "
                f"{namespace:02X}:{action:02X} for node {node_id}"
            )
        if self.inner is None:
            raise ChaXVmTrap("capability adapter unavailable")
        return self.inner.call(
            namespace,
            action,
            args,
        )


@dataclass(frozen=True)
class GrantExecutionMetadata:
    required_by_node: tuple[
        tuple[str, tuple[CapabilityPair, ...]],
        ...
    ]
    granted_by_node: tuple[
        tuple[str, tuple[CapabilityPair, ...]],
        ...
    ]


@dataclass(frozen=True)
class GrantedCooperativeExecutionResult:
    execution: CooperativeExecutionResult
    grants: GrantExecutionMetadata

    @property
    def cancelled(self) -> bool:
        return self.execution.cancelled


class GrantedCooperativeDataflowExecutor:
    def __init__(
        self,
        *,
        vm: ChaXReferenceVm,
        plan_resolver: TypedPlanResolver,
        registry_path: str | Path,
        capability_adapter: CapabilityAdapter | None = None,
    ) -> None:
        self.vm = vm
        self.plan_resolver = plan_resolver
        self.registry_path = Path(registry_path)
        self.requirement_cache = CapabilityRequirementCache(
            self.registry_path
        )
        self.capability_adapter = (
            capability_adapter
            if capability_adapter is not None
            else vm.capability_adapter
        )

    @staticmethod
    def _cancellation_status(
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
                result.node_id
                for result in results
            ),
        )

    @staticmethod
    def _execution_result(
        *,
        envelope: DataflowEnvelope,
        order: tuple[str, ...],
        results: list[DagNodeResult],
        capability_trace: tuple[object, ...],
        cancellation: CancellationStatus | None,
    ) -> CooperativeExecutionResult:
        return CooperativeExecutionResult(
            envelope_id=dataflow_envelope_id(envelope),
            request_id=envelope.request_id,
            planned_order=order,
            completed_order=tuple(
                result.node_id
                for result in results
            ),
            node_results=tuple(results),
            capability_trace=capability_trace,
            cancellation=cancellation,
        )

    def execute(
        self,
        envelope: DataflowEnvelope,
        *,
        node_grants: Mapping[str, Iterable[object]],
        cancellation: CancellationControl,
    ) -> GrantedCooperativeExecutionResult:
        order, plans = preflight_dataflow(
            envelope,
            plan_resolver=self.plan_resolver,
        )
        normalized_grants = preflight_node_grants(
            envelope,
            plans=plans,
            node_grants=node_grants,
            registry_path=self.registry_path,
            requirement_cache=self.requirement_cache,
        )
        global_reads = self.requirement_cache.global_reads

        required_by_node = {
            node_id: self.requirement_cache.required_for(
                plans[node_id]
            )
            for node_id in order
        }
        metadata = GrantExecutionMetadata(
            required_by_node=tuple(
                (
                    node_id,
                    tuple(sorted(required_by_node[node_id])),
                )
                for node_id in order
            ),
            granted_by_node=tuple(
                (
                    node_id,
                    tuple(sorted(normalized_grants[node_id])),
                )
                for node_id in order
            ),
        )

        node_map = {
            node.node_id: node
            for node in envelope.nodes
        }
        grant_adapter = GrantEnforcingCapabilityAdapter(
            self.capability_adapter,
            node_grants=normalized_grants,
            global_read_capabilities=global_reads,
        )
        correlator = CorrelatingCapabilityAdapter(
            grant_adapter
        )

        previous_adapter = self.vm.capability_adapter
        previous_checkpoint_sink = self.vm.checkpoint_sink
        self.vm.capability_adapter = correlator
        trace_start = len(correlator.traces)
        results: list[DagNodeResult] = []
        result_by_node: dict[str, DagNodeResult] = {}

        def checkpoint_sink(checkpoint_id: int) -> None:
            if cancellation.cancelled:
                raise _GrantCheckpointCancellation(
                    checkpoint_id
                )
            if previous_checkpoint_sink is not None:
                previous_checkpoint_sink(checkpoint_id)
            if cancellation.cancelled:
                raise _GrantCheckpointCancellation(
                    checkpoint_id
                )

        self.vm.checkpoint_sink = checkpoint_sink

        def wrap(
            cancellation_status: CancellationStatus | None,
        ) -> GrantedCooperativeExecutionResult:
            execution = self._execution_result(
                envelope=envelope,
                order=order,
                results=results,
                capability_trace=correlator.traces[
                    trace_start:
                ],
                cancellation=cancellation_status,
            )
            return GrantedCooperativeExecutionResult(
                execution=execution,
                grants=metadata,
            )

        try:
            for execution_index, node_id in enumerate(order):
                if cancellation.cancelled:
                    return wrap(
                        self._cancellation_status(
                            control=cancellation,
                            envelope=envelope,
                            node_id=node_id,
                            checkpoint_id=None,
                            stage="before_node",
                            results=results,
                        )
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
                    normalized_args = normalize_invocation_args(
                        plan.schema,
                        tuple(materialized),
                    )
                except ValueError as error:
                    raise DagExecutionError(
                        f"node {node_id} materialized args invalid: "
                        f"{error}"
                    ) from error

                grant_adapter.begin_node(node_id)
                correlator.begin_node(
                    envelope.request_id,
                    node_id,
                )
                try:
                    vm_result = self.vm.invoke_package_bytes(
                        plan.package,
                        schema=plan.schema,
                        args=normalized_args,
                    )
                    return_value = _validate_runtime_result(
                        plan.result_kind,
                        vm_result.return_value,
                    )
                except _GrantCheckpointCancellation as error:
                    correlator.end_node()
                    grant_adapter.end_node()
                    return wrap(
                        self._cancellation_status(
                            control=cancellation,
                            envelope=envelope,
                            node_id=node_id,
                            checkpoint_id=error.checkpoint_id,
                            stage="checkpoint",
                            results=results,
                        )
                    )
                except Exception as error:
                    try:
                        correlator.end_node()
                    except RuntimeError:
                        pass
                    if grant_adapter.active_node_id is not None:
                        try:
                            grant_adapter.end_node()
                        except RuntimeError:
                            pass
                    if isinstance(error, DagExecutionError):
                        raise
                    raise DagExecutionError(
                        f"request {envelope.request_id} "
                        f"node {node_id} failed: {error}"
                    ) from error

                node_trace = correlator.end_node()
                grant_adapter.end_node()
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
            self.vm.checkpoint_sink = previous_checkpoint_sink

        return wrap(None)
