import json
from dataclasses import replace
from pathlib import Path
import tempfile
import unittest

from benchmark_chax_pl_hir_opt import BatteryAdapter, benchmark_program
from chax_pl_hir_opt import compile_optimized_named_arithmetic_program_hir
from chax_pl_plan_cache import (
    CompiledPlanCache,
    build_plan_compatibility,
    canonical_registry_fingerprint,
    plan_id_for,
    source_key_for,
)
from chax_pl_vm import ChaXReferenceVm


FOLD_LOCALAI_DIR = Path(__file__).resolve().parents[1]
REGISTRY = FOLD_LOCALAI_DIR / "spec" / "chax_v3_registry.json"


class CountingCompiler:
    def __init__(self):
        self.calls = 0

    def __call__(self, node, *, registry_path):
        self.calls += 1
        return compile_optimized_named_arithmetic_program_hir(
            node, registry_path=registry_path
        )


class ChaXPlPlanCacheTests(unittest.TestCase):
    def test_same_input_context_has_stable_plan_id(self):
        node = benchmark_program()
        cache_a = CompiledPlanCache()
        cache_b = CompiledPlanCache()
        a = cache_a.get_or_compile(node, registry_path=REGISTRY)
        b = cache_b.get_or_compile(node, registry_path=REGISTRY)
        self.assertEqual(a.plan.plan_id, b.plan.plan_id)
        self.assertEqual(a.plan.package, b.plan.package)
        self.assertEqual(a.plan.source_key, b.plan.source_key)

    def test_warm_source_key_hit_skips_compiler(self):
        compiler = CountingCompiler()
        cache = CompiledPlanCache(compiler=compiler)
        node = benchmark_program()
        cold = cache.get_or_compile(node, registry_path=REGISTRY)
        warm = cache.get_or_compile(node, registry_path=REGISTRY)

        self.assertFalse(cold.cache_hit)
        self.assertTrue(warm.cache_hit)
        self.assertEqual(1, compiler.calls)
        self.assertEqual(cold.plan.plan_id, warm.plan.plan_id)
        self.assertEqual(cold.plan.package, warm.plan.package)
        self.assertEqual(1, cache.stats.hits)
        self.assertEqual(1, cache.stats.misses)
        self.assertEqual(1, cache.stats.compiles)

    def test_plan_id_recomputes_from_optimized_bytes_and_compatibility(self):
        node = benchmark_program()
        cache = CompiledPlanCache()
        lookup = cache.get_or_compile(node, registry_path=REGISTRY)
        expected = plan_id_for(
            lookup.plan.package, lookup.plan.compatibility
        )
        self.assertEqual(expected, lookup.plan.plan_id)

    def test_source_key_recomputes_from_hir_and_compatibility(self):
        node = benchmark_program()
        compatibility = build_plan_compatibility(REGISTRY)
        self.assertEqual(
            source_key_for(node, compatibility),
            source_key_for(benchmark_program(), compatibility),
        )

    def test_compatibility_change_rekeys_source_and_plan(self):
        node = benchmark_program()
        base = build_plan_compatibility(REGISTRY)
        changed = replace(
            base, compiler_schema_version="chax.pl.compiler.plan.v2-test"
        )
        cache = CompiledPlanCache()
        a = cache.get_or_compile(
            node, registry_path=REGISTRY, compatibility=base
        )
        b = cache.get_or_compile(
            node, registry_path=REGISTRY, compatibility=changed
        )
        self.assertNotEqual(a.plan.source_key, b.plan.source_key)
        self.assertNotEqual(a.plan.plan_id, b.plan.plan_id)
        self.assertEqual(a.plan.package, b.plan.package)

    def test_registry_formatting_does_not_change_fingerprint(self):
        parsed = json.loads(REGISTRY.read_text(encoding="utf-8"))
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "registry.json"
            path.write_text(
                json.dumps(parsed, indent=7, ensure_ascii=False),
                encoding="utf-8",
            )
            self.assertEqual(
                canonical_registry_fingerprint(REGISTRY),
                canonical_registry_fingerprint(path),
            )

    def test_registry_semantic_change_rekeys_plan(self):
        parsed = json.loads(REGISTRY.read_text(encoding="utf-8"))
        parsed["actions"][0]["name"] += "_PLAN_CACHE_TEST"
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "registry.json"
            path.write_text(
                json.dumps(parsed, ensure_ascii=False),
                encoding="utf-8",
            )
            base_compat = build_plan_compatibility(REGISTRY)
            changed_compat = build_plan_compatibility(path)
            self.assertNotEqual(
                base_compat.registry_sha256,
                changed_compat.registry_sha256,
            )
            package, _ = compile_optimized_named_arithmetic_program_hir(
                benchmark_program(), registry_path=REGISTRY
            )
            self.assertNotEqual(
                plan_id_for(package, base_compat),
                plan_id_for(package, changed_compat),
            )

    def test_plan_lookup_can_require_compatibility_match(self):
        node = benchmark_program()
        cache = CompiledPlanCache()
        lookup = cache.get_or_compile(node, registry_path=REGISTRY)
        changed = replace(
            lookup.plan.compatibility,
            hir_schema_version="chax.pl.hir.v999-test",
        )
        self.assertIs(
            lookup.plan,
            cache.get_by_plan_id(
                lookup.plan.plan_id,
                compatibility=lookup.plan.compatibility,
            ),
        )
        self.assertIsNone(
            cache.get_by_plan_id(
                lookup.plan.plan_id, compatibility=changed
            )
        )

    def test_cached_plan_executes_with_same_result_and_capability_trace(self):
        node = benchmark_program()
        cache = CompiledPlanCache()
        cold = cache.get_or_compile(node, registry_path=REGISTRY)
        warm = cache.get_or_compile(node, registry_path=REGISTRY)

        cold_adapter = BatteryAdapter()
        warm_adapter = BatteryAdapter()
        cold_result = ChaXReferenceVm.from_registry(
            REGISTRY, capability_adapter=cold_adapter
        ).execute_package_bytes(cold.plan.package)
        warm_result = ChaXReferenceVm.from_registry(
            REGISTRY, capability_adapter=warm_adapter
        ).execute_package_bytes(warm.plan.package)

        self.assertEqual(74, cold_result.return_value)
        self.assertEqual(cold_result.return_value, warm_result.return_value)
        self.assertEqual(cold_adapter.calls, warm_adapter.calls)
        self.assertEqual([(0x01, 0x16, ())], warm_adapter.calls)

    def test_cache_stats_include_plan_storage(self):
        cache = CompiledPlanCache()
        lookup = cache.get_or_compile(
            benchmark_program(), registry_path=REGISTRY
        )
        stats = cache.stats
        self.assertEqual(1, stats.plans)
        self.assertEqual(1, stats.source_keys)
        self.assertGreater(stats.estimated_storage_bytes, len(lookup.plan.package))

    def test_clear_removes_all_cached_state(self):
        cache = CompiledPlanCache()
        cache.get_or_compile(benchmark_program(), registry_path=REGISTRY)
        cache.clear()
        self.assertEqual(0, cache.stats.plans)
        self.assertEqual(0, cache.stats.source_keys)
        self.assertEqual(0, cache.stats.hits)
        self.assertEqual(0, cache.stats.misses)
        self.assertEqual(0, cache.stats.compiles)


if __name__ == "__main__":
    unittest.main()
