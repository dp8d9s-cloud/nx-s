from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, Tuple

from chax_pl_capabilities import SAFE_TOKEN_PATTERN


@dataclass(frozen=True)
class AndroidResultContract:
    delta_keys: tuple[str, ...]
    allowed_result_codes: tuple[int, ...]
    confidence_by_result: tuple[tuple[int, int], ...]
    required_delta_keys_by_result: tuple[tuple[int, tuple[str, ...]], ...]
    forbidden_delta_keys_by_result: tuple[tuple[int, tuple[str, ...]], ...]


@dataclass(frozen=True)
class AndroidCapabilityContract:
    namespace: int
    action: int
    name: str
    effect: str
    capability: str
    arg_types: tuple[str, ...]
    min_args: int
    max_args: int
    result: AndroidResultContract | None


def load_android_capability_contracts(
    registry_path: str | Path,
) -> Dict[Tuple[int, int], AndroidCapabilityContract]:
    data = json.loads(Path(registry_path).read_text(encoding="utf-8"))
    if data.get("protocol_version") != 3:
        raise ValueError("expected CHA-X v3 registry")

    contracts: Dict[Tuple[int, int], AndroidCapabilityContract] = {}
    for action in data.get("actions", []):
        namespace = int(action["namespace"], 16)
        action_id = int(action["id"], 16)
        args = tuple(action.get("args", []))
        result_data = action.get("result_contract")
        result_contract = None
        if result_data is not None:
            required = tuple(
                sorted(
                    (
                        int(code),
                        tuple(keys),
                    )
                    for code, keys in result_data.get("required_delta_keys_by_result", {}).items()
                )
            )
            forbidden = tuple(
                sorted(
                    (
                        int(code),
                        tuple(keys),
                    )
                    for code, keys in result_data.get("forbidden_delta_keys_by_result", {}).items()
                )
            )
            confidence = tuple(
                sorted(
                    (int(code), int(value))
                    for code, value in result_data.get("confidence_by_result", {}).items()
                )
            )
            result_contract = AndroidResultContract(
                delta_keys=tuple(str(v) for v in result_data.get("delta_keys", [])),
                allowed_result_codes=tuple(int(v) for v in result_data["allowed_result_codes"]),
                confidence_by_result=confidence,
                required_delta_keys_by_result=required,
                forbidden_delta_keys_by_result=forbidden,
            )

        contract = AndroidCapabilityContract(
            namespace=namespace,
            action=action_id,
            name=str(action["name"]),
            effect=str(action["effect"]),
            capability=str(action["capability"]),
            arg_types=tuple(str(arg["type"]) for arg in args),
            min_args=sum(1 for arg in args if bool(arg.get("required", False))),
            max_args=len(args),
            result=result_contract,
        )
        key = (namespace, action_id)
        if key in contracts:
            raise ValueError(f"duplicate Android capability contract {key}")
        contracts[key] = contract

    if not contracts:
        raise ValueError("registry contains no actions")
    return contracts


def _kotlin_string(value: str) -> str:
    return json.dumps(value, ensure_ascii=False)


def _int_set(values: tuple[int, ...]) -> str:
    if not values:
        return "emptySet()"
    return "setOf(" + ", ".join(str(v) for v in values) + ")"


def _string_list(values: tuple[str, ...]) -> str:
    if not values:
        return "emptyList()"
    return "listOf(" + ", ".join(_kotlin_string(v) for v in values) + ")"


def _int_int_map(values: tuple[tuple[int, int], ...]) -> str:
    if not values:
        return "emptyMap()"
    return "mapOf(" + ", ".join(f"{k} to {v}" for k, v in values) + ")"


def _int_string_set_map(values: tuple[tuple[int, tuple[str, ...]], ...]) -> str:
    if not values:
        return "emptyMap()"
    entries = []
    for code, keys in values:
        if keys:
            key_set = "setOf(" + ", ".join(_kotlin_string(v) for v in keys) + ")"
        else:
            key_set = "emptySet()"
        entries.append(f"{code} to {key_set}")
    return "mapOf(" + ", ".join(entries) + ")"


def render_kotlin_contract_map(
    contracts: Dict[Tuple[int, int], AndroidCapabilityContract],
) -> str:
    entries = []
    for key in sorted(contracts):
        item = contracts[key]
        if item.result is None:
            result_source = "null"
        else:
            result_source = (
                "ResultContract(deltaKeys=%s, allowedResultCodes=%s, confidenceByResult=%s, "
                "requiredDeltaKeysByResult=%s, forbiddenDeltaKeysByResult=%s)"
                % (
                    "setOf(" + ", ".join(_kotlin_string(v) for v in item.result.delta_keys) + ")" if item.result.delta_keys else "emptySet()",
                    _int_set(item.result.allowed_result_codes),
                    _int_int_map(item.result.confidence_by_result),
                    _int_string_set_map(item.result.required_delta_keys_by_result),
                    _int_string_set_map(item.result.forbidden_delta_keys_by_result),
                )
            )
        entries.append(
            "CapabilityKey(%d, %d) to CapabilityContract("
            "name=%s, effect=%s, capability=%s, argTypes=%s, minArgs=%d, maxArgs=%d, result=%s)"
            % (
                item.namespace,
                item.action,
                _kotlin_string(item.name),
                _kotlin_string(item.effect),
                _kotlin_string(item.capability),
                _string_list(item.arg_types),
                item.min_args,
                item.max_args,
                result_source,
            )
        )
    return "mapOf(\n        " + ",\n        ".join(entries) + "\n    )"
