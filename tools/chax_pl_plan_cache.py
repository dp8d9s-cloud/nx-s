from __future__ import annotations

from dataclasses import dataclass, fields, is_dataclass
from hashlib import sha256
import json
from pathlib import Path
from typing import Any, Callable

from chax_pl_bytecode import MAGIC as BYTECODE_MAGIC, VERSION as BYTECODE_VERSION
from chax_pl_data import DATA_MAGIC, DATA_VERSION
from chax_pl_hir_arith import NamedArithmeticProgramHIR
from chax_pl_hir_opt import (
    OptimizationReport,
    compile_optimized_named_arithmetic_program_hir,
)
from chax_pl_module import MODULE_MAGIC, MODULE_VERSION
from chax_pl_package import PACKAGE_MAGIC, PACKAGE_VERSION


PLAN_SCHEMA_VERSION = "chax.pl.plan.v0.7"
HIR_SCHEMA_VERSION = "chax.pl.hir.v0.6"
OPTIMIZER_SCHEMA_VERSION = "chax.pl.optimizer.v0.6"
COMPILER_SCHEMA_VERSION = "chax.pl.compiler.plan.v1"

SOURCE_KEY_DOMAIN = b"CHAX-SOURCE-v0.7\x00"
PLAN_ID_DOMAIN = b"CHAX-PLAN-v0.7\x00"


@dataclass(frozen=True)
class PlanCompatibility:
    plan_schema_version: str
    hir_schema_version: str
    optimizer_schema_version: str
    compiler_schema_version: str
    package_magic: str
    package_version: int
    module_magic: str
    module_version: int
    bytecode_magic: str
    bytecode_version: int
    data_magic: str
    data_version: int
    registry_sha256: str

    def as_dict(self) -> dict[str, object]:
        return {field.name: getattr(self, field.name) for field in fields(self)}


@dataclass(frozen=True)
class CompiledPlan:
    plan_id: str
    source_key: str
    package: bytes
    package_sha256: str
    compatibility: PlanCompatibility
    optimizer_report: OptimizationReport

    @property
    def package_bytes(self) -> int:
        return len(self.package)


@dataclass(frozen=True)
class PlanLookup:
    plan: CompiledPlan
    cache_hit: bool


@dataclass(frozen=True)
class PlanCacheStats:
    hits: int
    misses: int
    compiles: int
    plans: int
    source_keys: int
    estimated_storage_bytes: int


def _canonicalize(value: Any) -> Any:
    if is_dataclass(value):
        result = {"$type": value.__class__.__name__}
        for field in fields(value):
            result[field.name] = _canonicalize(getattr(value, field.name))
        return result
    if isinstance(value, tuple):
        return [_canonicalize(item) for item in value]
    if isinstance(value, list):
        return [_canonicalize(item) for item in value]
    if isinstance(value, dict):
        return {
            str(key): _canonicalize(value[key])
            for key in sorted(value, key=lambda item: str(item))
        }
    if value is None or isinstance(value, (bool, int, str)):
        return value
    raise TypeError(f"unsupported canonical value {type(value).__name__}")


def _canonical_json_bytes(value: Any) -> bytes:
    return json.dumps(
        _canonicalize(value),
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    ).encode("utf-8")


def canonical_registry_fingerprint(registry_path: str | Path) -> str:
    parsed = json.loads(Path(registry_path).read_text(encoding="utf-8"))
    return sha256(_canonical_json_bytes(parsed)).hexdigest()


def build_plan_compatibility(
    registry_path: str | Path,
    *,
    plan_schema_version: str = PLAN_SCHEMA_VERSION,
    hir_schema_version: str = HIR_SCHEMA_VERSION,
    optimizer_schema_version: str = OPTIMIZER_SCHEMA_VERSION,
    compiler_schema_version: str = COMPILER_SCHEMA_VERSION,
) -> PlanCompatibility:
    return PlanCompatibility(
        plan_schema_version=plan_schema_version,
        hir_schema_version=hir_schema_version,
        optimizer_schema_version=optimizer_schema_version,
        compiler_schema_version=compiler_schema_version,
        package_magic=PACKAGE_MAGIC.decode("ascii"),
        package_version=PACKAGE_VERSION,
        module_magic=MODULE_MAGIC.decode("ascii"),
        module_version=MODULE_VERSION,
        bytecode_magic=BYTECODE_MAGIC.decode("ascii"),
        bytecode_version=BYTECODE_VERSION,
        data_magic=DATA_MAGIC.decode("ascii"),
        data_version=DATA_VERSION,
        registry_sha256=canonical_registry_fingerprint(registry_path),
    )


def canonical_hir_bytes(node: NamedArithmeticProgramHIR) -> bytes:
    return _canonical_json_bytes(node)


def compatibility_bytes(compatibility: PlanCompatibility) -> bytes:
    return _canonical_json_bytes(compatibility)


def source_key_for(
    node: NamedArithmeticProgramHIR,
    compatibility: PlanCompatibility,
) -> str:
    digest = sha256()
    digest.update(SOURCE_KEY_DOMAIN)
    digest.update(compatibility_bytes(compatibility))
    digest.update(b"\x00")
    digest.update(canonical_hir_bytes(node))
    return digest.hexdigest()


def plan_id_for(
    package: bytes,
    compatibility: PlanCompatibility,
) -> str:
    digest = sha256()
    digest.update(PLAN_ID_DOMAIN)
    digest.update(compatibility_bytes(compatibility))
    digest.update(b"\x00")
    digest.update(package)
    return digest.hexdigest()


def _estimated_plan_storage_bytes(plan: CompiledPlan) -> int:
    return (
        len(plan.package)
        + len(plan.plan_id.encode("ascii"))
        + len(plan.source_key.encode("ascii"))
        + len(plan.package_sha256.encode("ascii"))
        + len(compatibility_bytes(plan.compatibility))
    )


CompilerFn = Callable[..., tuple[bytes, OptimizationReport]]


class CompiledPlanCache:
    def __init__(
        self,
        *,
        compiler: CompilerFn = compile_optimized_named_arithmetic_program_hir,
    ) -> None:
        self._compiler = compiler
        self._source_to_plan: dict[str, str] = {}
        self._plans: dict[str, CompiledPlan] = {}
        self._hits = 0
        self._misses = 0
        self._compiles = 0

    def get_or_compile(
        self,
        node: NamedArithmeticProgramHIR,
        *,
        registry_path: str | Path,
        compatibility: PlanCompatibility | None = None,
    ) -> PlanLookup:
        compatibility = compatibility or build_plan_compatibility(registry_path)
        source_key = source_key_for(node, compatibility)
        mapped_plan_id = self._source_to_plan.get(source_key)
        if mapped_plan_id is not None:
            cached = self._plans.get(mapped_plan_id)
            if cached is not None and cached.compatibility == compatibility:
                self._hits += 1
                return PlanLookup(cached, True)
            self._source_to_plan.pop(source_key, None)

        self._misses += 1
        package, report = self._compiler(node, registry_path=registry_path)
        self._compiles += 1
        plan_id = plan_id_for(package, compatibility)
        plan = self._plans.get(plan_id)
        if plan is None:
            plan = CompiledPlan(
                plan_id=plan_id,
                source_key=source_key,
                package=bytes(package),
                package_sha256=sha256(package).hexdigest(),
                compatibility=compatibility,
                optimizer_report=report,
            )
            self._plans[plan_id] = plan
        self._source_to_plan[source_key] = plan_id
        return PlanLookup(plan, False)

    def get_by_plan_id(
        self,
        plan_id: str,
        *,
        compatibility: PlanCompatibility | None = None,
    ) -> CompiledPlan | None:
        plan = self._plans.get(plan_id)
        if plan is None:
            return None
        if compatibility is not None and plan.compatibility != compatibility:
            return None
        return plan

    def clear(self) -> None:
        self._source_to_plan.clear()
        self._plans.clear()
        self._hits = 0
        self._misses = 0
        self._compiles = 0

    @property
    def stats(self) -> PlanCacheStats:
        return PlanCacheStats(
            hits=self._hits,
            misses=self._misses,
            compiles=self._compiles,
            plans=len(self._plans),
            source_keys=len(self._source_to_plan),
            estimated_storage_bytes=sum(
                _estimated_plan_storage_bytes(plan) for plan in self._plans.values()
            ),
        )
