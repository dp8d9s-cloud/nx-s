import json
from pathlib import Path
import tempfile
import unittest

from chax_pl_compiler import (
    ConstantIR,
    FunctionIR,
    IRInstruction,
    ModuleIR,
    PackageIR,
    compile_package_ir,
)
from chax_pl_data import TYPE_UTF8
from chax_pl_side_effects import (
    CachedSideEffectPolicyCatalog,
    KNOWN_SIDE_EFFECT_CLASSES,
    SideEffectPolicyValidationError,
    load_side_effect_policy_catalog,
)
from chax_pl_vm import CapabilityResult, ChaXReferenceVm, ChaXVmTrap
from generate_chax_pl_android_invocation_fixture import build_invocation_plan


FOLD_LOCALAI_DIR = Path(__file__).resolve().parents[1]
POLICY = FOLD_LOCALAI_DIR / "spec" / "chax_side_effect_policy_registry.json"
CHAX_REGISTRY = FOLD_LOCALAI_DIR / "spec" / "chax_v3_registry.json"
TOOL_REGISTRY = FOLD_LOCALAI_DIR / "spec" / "tool_capability_registry.json"


def load_catalog():
    return load_side_effect_policy_catalog(
        policy_path=POLICY,
        chax_registry_path=CHAX_REGISTRY,
        tool_registry_path=TOOL_REGISTRY,
    )


def side_effect_package() -> bytes:
    return compile_package_ir(
        PackageIR(
            module=ModuleIR(
                entry_function_id=0,
                functions=(
                    FunctionIR(
                        function_id=0,
                        arg_count=0,
                        register_count=2,
                        instructions=(
                            IRInstruction(
                                "LOAD_CONST",
                                (1, 1),
                            ),
                            IRInstruction(
                                "CAP_CALL",
                                (0, 0x02, 0x01, 1, 1),
                            ),
                            IRInstruction("RET", (0,)),
                        ),
                    ),
                ),
            ),
            constants=(
                ConstantIR(1, TYPE_UTF8, "demo_app"),
            ),
        ),
        registry_path=CHAX_REGISTRY,
    )


class CountingAdapter:
    def __init__(self):
        self.calls = []

    def call(self, namespace, action, args):
        self.calls.append((namespace, action, tuple(args)))
        return CapabilityResult(
            result_code=0,
            confidence=255,
            delta={},
            namespace=namespace,
            action=action,
        )


class ChaXPlSideEffectPolicyTests(unittest.TestCase):
    def test_catalog_covers_all_known_side_effect_classes(self):
        catalog = load_catalog()
        classes = {
            policy.side_effect_class
            for policy in catalog.policies
        }
        self.assertEqual(KNOWN_SIDE_EFFECT_CLASSES, classes)
        self.assertEqual(10, len(catalog.policies))

    def test_expected_tool_classifications_are_explicit(self):
        catalog = load_catalog()
        expected = {
            "app.open_registered": "reversible_low",
            "tasker.perform_task": "external_commit",
            "pc.powershell.registered": "destructive",
            "pc.adb_transport.recover": "destructive",
            "pc.adb_transport.rollback": "destructive",
            "quantum.run_real": "hardware_cost",
            "pc.executor.app_activate_chrome": "reversible_low",
            "pc.executor.browser_chrome_reload": "reversible_low",
            "pc.executor.desktop_session_v1": "external_commit",
            "pc.executor.owner_command_v1": "destructive",
        }
        self.assertEqual(
            expected,
            {
                tool_id: catalog.for_tool_id(tool_id).side_effect_class
                for tool_id in expected
            },
        )
        for tool_id in expected:
            self.assertEqual(
                "required",
                catalog.for_tool_id(tool_id).confirmation,
            )

    def test_chax_side_effect_pair_maps_to_app_policy(self):
        catalog = load_catalog()
        policy = catalog.for_chax_pair(0x02, 0x01)
        self.assertIsNotNone(policy)
        self.assertEqual("app.open_registered", policy.tool_id)
        self.assertEqual("reversible_low", policy.side_effect_class)
        self.assertEqual("required", policy.confirmation)

    def test_cached_lookup_matches_validated_catalog(self):
        cached = CachedSideEffectPolicyCatalog(
            policy_path=POLICY,
            chax_registry_path=CHAX_REGISTRY,
            tool_registry_path=TOOL_REGISTRY,
        )
        self.assertEqual(
            cached.catalog.for_tool_id("quantum.run_real"),
            cached.for_tool_id("quantum.run_real"),
        )
        self.assertEqual(
            cached.catalog.for_chax_pair(0x02, 0x01),
            cached.for_chax_pair(0x02, 0x01),
        )

    def test_missing_tool_policy_is_rejected(self):
        policy = json.loads(POLICY.read_text(encoding="utf-8"))
        policy["policies"] = [
            entry
            for entry in policy["policies"]
            if entry["tool_id"] != "tasker.perform_task"
        ]
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "policy.json"
            path.write_text(
                json.dumps(policy),
                encoding="utf-8",
            )
            with self.assertRaisesRegex(
                SideEffectPolicyValidationError,
                "missing policy for tool side effect",
            ):
                load_side_effect_policy_catalog(
                    policy_path=path,
                    chax_registry_path=CHAX_REGISTRY,
                    tool_registry_path=TOOL_REGISTRY,
                )

    def test_missing_chax_pair_policy_is_rejected(self):
        policy = json.loads(POLICY.read_text(encoding="utf-8"))
        app = next(
            entry
            for entry in policy["policies"]
            if entry["tool_id"] == "app.open_registered"
        )
        app.pop("chax_namespace")
        app.pop("chax_action")
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "policy.json"
            path.write_text(json.dumps(policy), encoding="utf-8")
            with self.assertRaisesRegex(
                SideEffectPolicyValidationError,
                "missing policy for CHA-X side effect",
            ):
                load_side_effect_policy_catalog(
                    policy_path=path,
                    chax_registry_path=CHAX_REGISTRY,
                    tool_registry_path=TOOL_REGISTRY,
                )

    def test_unknown_class_is_rejected(self):
        policy = json.loads(POLICY.read_text(encoding="utf-8"))
        policy["policies"][0]["side_effect_class"] = "unknown"
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "policy.json"
            path.write_text(json.dumps(policy), encoding="utf-8")
            with self.assertRaisesRegex(
                SideEffectPolicyValidationError,
                "unknown side-effect class",
            ):
                load_side_effect_policy_catalog(
                    policy_path=path,
                    chax_registry_path=CHAX_REGISTRY,
                    tool_registry_path=TOOL_REGISTRY,
                )

    def test_confirmation_must_be_required(self):
        policy = json.loads(POLICY.read_text(encoding="utf-8"))
        policy["policies"][0]["confirmation"] = "none"
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "policy.json"
            path.write_text(json.dumps(policy), encoding="utf-8")
            with self.assertRaisesRegex(
                SideEffectPolicyValidationError,
                "confirmation must be required",
            ):
                load_side_effect_policy_catalog(
                    policy_path=path,
                    chax_registry_path=CHAX_REGISTRY,
                    tool_registry_path=TOOL_REGISTRY,
                )

    def test_policy_cannot_target_read_tool(self):
        policy = json.loads(POLICY.read_text(encoding="utf-8"))
        policy["policies"].append(
            {
                "tool_id": "device.basic_state.read",
                "side_effect_class": "reversible_low",
                "confirmation": "required",
            }
        )
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "policy.json"
            path.write_text(json.dumps(policy), encoding="utf-8")
            with self.assertRaisesRegex(
                SideEffectPolicyValidationError,
                "incorrectly targets read tool",
            ):
                load_side_effect_policy_catalog(
                    policy_path=path,
                    chax_registry_path=CHAX_REGISTRY,
                    tool_registry_path=TOOL_REGISTRY,
                )

    def test_policy_cannot_target_chax_read(self):
        policy = json.loads(POLICY.read_text(encoding="utf-8"))
        tasker = next(
            entry
            for entry in policy["policies"]
            if entry["tool_id"] == "tasker.perform_task"
        )
        tasker["chax_namespace"] = 1
        tasker["chax_action"] = 0x16
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "policy.json"
            path.write_text(json.dumps(policy), encoding="utf-8")
            with self.assertRaisesRegex(
                SideEffectPolicyValidationError,
                "incorrectly targets CHA-X read",
            ):
                load_side_effect_policy_catalog(
                    policy_path=path,
                    chax_registry_path=CHAX_REGISTRY,
                    tool_registry_path=TOOL_REGISTRY,
                )

    def test_side_effect_policy_load_does_not_change_plan_id(self):
        before = build_invocation_plan().plan_id
        load_catalog()
        after = build_invocation_plan().plan_id
        self.assertEqual(before, after)

    def test_side_effect_class_change_does_not_change_plan_id(self):
        before = build_invocation_plan().plan_id
        policy = json.loads(POLICY.read_text(encoding="utf-8"))
        app = next(
            entry
            for entry in policy["policies"]
            if entry["tool_id"] == "app.open_registered"
        )
        app["side_effect_class"] = "external_commit"
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "policy.json"
            path.write_text(json.dumps(policy), encoding="utf-8")
            catalog = load_side_effect_policy_catalog(
                policy_path=path,
                chax_registry_path=CHAX_REGISTRY,
                tool_registry_path=TOOL_REGISTRY,
            )
            self.assertEqual(
                "external_commit",
                catalog.for_tool_id(
                    "app.open_registered"
                ).side_effect_class,
            )
        after = build_invocation_plan().plan_id
        self.assertEqual(before, after)

    def test_python_vm_rejects_registry_side_effect_before_adapter(self):
        adapter = CountingAdapter()
        vm = ChaXReferenceVm.from_registry(
            CHAX_REGISTRY,
            capability_adapter=adapter,
            capability_type_validators={
                "registered_app_id": lambda value: isinstance(value, str)
            },
        )
        with self.assertRaisesRegex(
            ChaXVmTrap,
            "non-read capability forbidden",
        ):
            vm.execute_package_bytes(side_effect_package())
        self.assertEqual([], adapter.calls)


if __name__ == "__main__":
    unittest.main()
