import unittest
from dataclasses import replace
from pathlib import Path

from chax_pl_hir import NamedReadHIR, VerifiedReadHIR
from chax_pl_hir_arith import ArithHIR
from chax_pl_hir_expr import CompareHIR
from chax_pl_hir_invoke import (
    NamedParameterHIR,
    ParameterizedProgramHIR,
    compile_parameterized_program_hir,
    invocation_schema_for,
)
from chax_pl_invocation import (
    InvocationArgSpec,
    InvocationSchema,
    invocation_schema_sha256,
)
from chax_pl_invocation_plan import (
    InvocationPlanCache,
    build_invocation_compatibility,
    compile_invocation_plan,
    invocation_plan_id_for,
)
from chax_pl_package import decode_package
from chax_pl_vm import CapabilityResult, ChaXReferenceVm, ChaXVmTrap


FOLD_LOCALAI_DIR = Path(__file__).resolve().parents[1]
REGISTRY = FOLD_LOCALAI_DIR / "spec" / "chax_v3_registry.json"


def battery_read():
    return NamedReadHIR(
        "battery",
        VerifiedReadHIR(
            namespace=0x01,
            action=0x16,
            delta_key="bat",
            value_kind="u64",
            predicate="none",
            failure_trap_code=0xB101,
        ),
    )


def parameterized_battery_program():
    return ParameterizedProgramHIR(
        parameters=(
            NamedParameterHIR("limit", "u64"),
            NamedParameterHIR("bias", "u64"),
        ),
        reads=(battery_read(),),
        literals=(),
        expressions=(
            ArithHIR("adjusted", "add", "battery", right_name="bias"),
            CompareHIR("under", "adjusted", "lt", right_name="limit"),
        ),
        condition_name="under",
        then_name="adjusted",
        else_name="battery",
    )


class BatteryAdapter:
    def __init__(self, level="73"):
        self.level = level
        self.calls = []

    def call(self, namespace, action, args):
        self.calls.append((namespace, action, tuple(args)))
        return CapabilityResult(
            result_code=0,
            confidence=255,
            delta={"bat": self.level},
            namespace=namespace,
            action=action,
        )


class ChaXPlInvocationTests(unittest.TestCase):
    def test_parameterized_package_has_entry_arg_count(self):
        node = parameterized_battery_program()
        payload = compile_parameterized_program_hir(
            node,
            registry_path=REGISTRY,
        )
        package = decode_package(
            payload,
            allowed_capabilities={(0x01, 0x16)},
            allow_entry_args=True,
        )
        entry = next(
            function
            for function in package.module.functions
            if function.function_id == package.module.entry_function_id
        )
        self.assertEqual(2, entry.arg_count)

    def test_legacy_decode_rejects_parameterized_entry(self):
        payload = compile_parameterized_program_hir(
            parameterized_battery_program(),
            registry_path=REGISTRY,
        )
        with self.assertRaisesRegex(
            ValueError,
            "bootstrap entry function must take zero arguments",
        ):
            decode_package(
                payload,
                allowed_capabilities={(0x01, 0x16)},
            )

    def test_same_plan_runs_different_arg_sets_without_recompile(self):
        node = parameterized_battery_program()
        cache = InvocationPlanCache()
        cold = cache.get_or_compile(node, registry_path=REGISTRY)
        warm = cache.get_or_compile(node, registry_path=REGISTRY)

        self.assertFalse(cold.cache_hit)
        self.assertTrue(warm.cache_hit)
        self.assertEqual(1, cache.compiles)
        self.assertEqual(cold.plan.plan_id, warm.plan.plan_id)

        adapter = BatteryAdapter("73")
        vm = ChaXReferenceVm.from_registry(
            REGISTRY,
            capability_adapter=adapter,
        )
        first = vm.invoke_package_bytes(
            cold.plan.package,
            schema=cold.plan.schema,
            args=(100, 1),
        )
        second = vm.invoke_package_bytes(
            warm.plan.package,
            schema=warm.plan.schema,
            args=(50, 1),
        )

        self.assertEqual(74, first.return_value)
        self.assertEqual(73, second.return_value)
        self.assertEqual(
            [(0x01, 0x16, ()), (0x01, 0x16, ())],
            adapter.calls,
        )

    def test_invocation_reuses_verified_package_cache(self):
        plan = compile_invocation_plan(
            parameterized_battery_program(),
            registry_path=REGISTRY,
        )
        adapter = BatteryAdapter("73")
        vm = ChaXReferenceVm.from_registry(
            REGISTRY,
            capability_adapter=adapter,
        )

        vm.invoke_package_bytes(
            plan.package,
            schema=plan.schema,
            args=(100, 1),
        )
        first_stats = vm.cache_stats()
        vm.invoke_package_bytes(
            plan.package,
            schema=plan.schema,
            args=(50, 1),
        )
        second_stats = vm.cache_stats()

        self.assertEqual(1, first_stats["package_misses"])
        self.assertEqual(0, first_stats["package_hits"])
        self.assertEqual(1, second_stats["package_misses"])
        self.assertEqual(1, second_stats["package_hits"])

    def test_invalid_arg_count_fails_before_instruction_execution(self):
        plan = compile_invocation_plan(
            parameterized_battery_program(),
            registry_path=REGISTRY,
        )
        adapter = BatteryAdapter()
        vm = ChaXReferenceVm.from_registry(
            REGISTRY,
            capability_adapter=adapter,
        )
        with self.assertRaisesRegex(ChaXVmTrap, "invocation arg_count mismatch"):
            vm.invoke_package_bytes(
                plan.package,
                schema=plan.schema,
                args=(100,),
            )
        self.assertEqual([], adapter.calls)

    def test_invalid_u64_type_fails_before_instruction_execution(self):
        plan = compile_invocation_plan(
            parameterized_battery_program(),
            registry_path=REGISTRY,
        )
        adapter = BatteryAdapter()
        vm = ChaXReferenceVm.from_registry(
            REGISTRY,
            capability_adapter=adapter,
        )
        with self.assertRaisesRegex(ChaXVmTrap, "must be u64"):
            vm.invoke_package_bytes(
                plan.package,
                schema=plan.schema,
                args=("100", 1),
            )
        self.assertEqual([], adapter.calls)

    def test_invalid_u64_range_fails_before_instruction_execution(self):
        plan = compile_invocation_plan(
            parameterized_battery_program(),
            registry_path=REGISTRY,
        )
        adapter = BatteryAdapter()
        vm = ChaXReferenceVm.from_registry(
            REGISTRY,
            capability_adapter=adapter,
        )
        with self.assertRaisesRegex(ChaXVmTrap, "u64 out of range"):
            vm.invoke_package_bytes(
                plan.package,
                schema=plan.schema,
                args=(1 << 64, 1),
            )
        self.assertEqual([], adapter.calls)

    def test_schema_is_deterministic(self):
        node = parameterized_battery_program()
        a = invocation_schema_for(node)
        b = invocation_schema_for(parameterized_battery_program())
        self.assertEqual(a, b)
        self.assertEqual(invocation_schema_sha256(a), invocation_schema_sha256(b))

    def test_arg_values_do_not_change_plan_id(self):
        plan = compile_invocation_plan(
            parameterized_battery_program(),
            registry_path=REGISTRY,
        )
        self.assertTrue(plan.plan_id)
        self.assertEqual(
            plan.plan_id,
            compile_invocation_plan(
                parameterized_battery_program(),
                registry_path=REGISTRY,
            ).plan_id,
        )

    def test_schema_change_rekeys_plan_id(self):
        plan = compile_invocation_plan(
            parameterized_battery_program(),
            registry_path=REGISTRY,
        )
        changed_schema = InvocationSchema(
            (
                InvocationArgSpec("limit", "token"),
                InvocationArgSpec("bias", "u64"),
            )
        )
        compatibility = build_invocation_compatibility(REGISTRY)
        changed = invocation_plan_id_for(
            plan.package,
            changed_schema,
            compatibility,
        )
        self.assertNotEqual(plan.plan_id, changed)

    def test_schema_version_change_rekeys_plan_id(self):
        plan = compile_invocation_plan(
            parameterized_battery_program(),
            registry_path=REGISTRY,
        )
        compatibility = build_invocation_compatibility(REGISTRY)
        changed = replace(
            compatibility,
            compiler_schema_version="chax.pl.compiler.invoke.v0.8-test",
        )
        changed_id = invocation_plan_id_for(
            plan.package,
            plan.schema,
            changed,
        )
        self.assertNotEqual(plan.plan_id, changed_id)

    def test_token_schema_rejects_unsafe_token(self):
        schema = InvocationSchema(
            (InvocationArgSpec("mode", "token"),)
        )
        from chax_pl_invocation import normalize_invocation_args

        with self.assertRaisesRegex(ValueError, "SAFE_TOKEN"):
            normalize_invocation_args(schema, ("bad token!",))


if __name__ == "__main__":
    unittest.main()
