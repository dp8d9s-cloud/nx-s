from __future__ import annotations

from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path

from chax_pl_hir_invoke import (
    ParameterizedProgramHIR,
    compile_parameterized_program_hir,
    invocation_schema_for,
)
from chax_pl_invocation import (
    InvocationSchema,
    canonical_invocation_schema_bytes,
)
from chax_pl_plan_cache import (
    PlanCompatibility,
    build_plan_compatibility,
    canonical_hir_bytes,
    compatibility_bytes,
)


INVOCATION_PLAN_SCHEMA_VERSION = "chax.pl.plan.v0.8"
INVOCATION_HIR_SCHEMA_VERSION = "chax.pl.hir.v0.8"
INVOCATION_COMPILER_SCHEMA_VERSION = "chax.pl.compiler.invoke.v0.8"
INVOCATION_OPTIMIZER_SCHEMA_VERSION = "chax.pl.optimizer.v0.8.param-pass-through"

SOURCE_KEY_DOMAIN = b"CHAX-INVOKE-SOURCE-v0.8\x00"
PLAN_ID_DOMAIN = b"CHAX-INVOKE-PLAN-v0.8\x00"


@dataclass(frozen=True)
class InvocationPlan:
    plan_id: str
    source_key: str
    package: bytes
    schema: InvocationSchema
    compatibility: PlanCompatibility
    package_sha256: str

    @property
    def package_bytes(self) -> int:
        return len(self.package)


@dataclass(frozen=True)
class InvocationPlanLookup:
    plan: InvocationPlan
    cache_hit: bool


def build_invocation_compatibility(
    registry_path: str | Path,
) -> PlanCompatibility:
    return build_plan_compatibility(
        registry_path,
        plan_schema_version=INVOCATION_PLAN_SCHEMA_VERSION,
        hir_schema_version=INVOCATION_HIR_SCHEMA_VERSION,
        optimizer_schema_version=INVOCATION_OPTIMIZER_SCHEMA_VERSION,
        compiler_schema_version=INVOCATION_COMPILER_SCHEMA_VERSION,
    )


def invocation_source_key_for(
    node: ParameterizedProgramHIR,
    schema: InvocationSchema,
    compatibility: PlanCompatibility,
) -> str:
    digest = sha256()
    digest.update(SOURCE_KEY_DOMAIN)
    digest.update(compatibility_bytes(compatibility))
    digest.update(b"\x00")
    digest.update(canonical_invocation_schema_bytes(schema))
    digest.update(b"\x00")
    digest.update(canonical_hir_bytes(node))
    return digest.hexdigest()


def invocation_plan_id_for(
    package: bytes,
    schema: InvocationSchema,
    compatibility: PlanCompatibility,
) -> str:
    digest = sha256()
    digest.update(PLAN_ID_DOMAIN)
    digest.update(compatibility_bytes(compatibility))
    digest.update(b"\x00")
    digest.update(canonical_invocation_schema_bytes(schema))
    digest.update(b"\x00")
    digest.update(package)
    return digest.hexdigest()


def compile_invocation_plan(
    node: ParameterizedProgramHIR,
    *,
    registry_path: str | Path,
) -> InvocationPlan:
    schema = invocation_schema_for(node)
    compatibility = build_invocation_compatibility(registry_path)
    package = compile_parameterized_program_hir(
        node,
        registry_path=registry_path,
    )
    plan_id = invocation_plan_id_for(
        package,
        schema,
        compatibility,
    )
    source_key = invocation_source_key_for(
        node,
        schema,
        compatibility,
    )
    return InvocationPlan(
        plan_id=plan_id,
        source_key=source_key,
        package=package,
        schema=schema,
        compatibility=compatibility,
        package_sha256=sha256(package).hexdigest(),
    )


class InvocationPlanCache:
    def __init__(self) -> None:
        self._source_to_plan: dict[str, str] = {}
        self._plans: dict[str, InvocationPlan] = {}
        self.hits = 0
        self.misses = 0
        self.compiles = 0

    def get_or_compile(
        self,
        node: ParameterizedProgramHIR,
        *,
        registry_path: str | Path,
    ) -> InvocationPlanLookup:
        schema = invocation_schema_for(node)
        compatibility = build_invocation_compatibility(registry_path)
        source_key = invocation_source_key_for(
            node,
            schema,
            compatibility,
        )

        plan_id = self._source_to_plan.get(source_key)
        if plan_id is not None:
            plan = self._plans.get(plan_id)
            if plan is not None:
                self.hits += 1
                return InvocationPlanLookup(plan, True)

        self.misses += 1
        self.compiles += 1
        plan = compile_invocation_plan(
            node,
            registry_path=registry_path,
        )
        self._source_to_plan[plan.source_key] = plan.plan_id
        self._plans[plan.plan_id] = plan
        return InvocationPlanLookup(plan, False)

    def get_by_plan_id(self, plan_id: str) -> InvocationPlan | None:
        return self._plans.get(plan_id)
