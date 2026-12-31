from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, Tuple


SAFE_TOKEN_PATTERN = r"^[-A-Za-z0-9._:+]{1,48}$"
SAFE_TOKEN = re.compile(SAFE_TOKEN_PATTERN)


@dataclass(frozen=True)
class CapabilityArg:
    name: str
    type_name: str
    required: bool


@dataclass(frozen=True)
class CapabilityResultContract:
    delta_keys: Tuple[str, ...]
    allowed_result_codes: Tuple[int, ...]
    confidence_by_result: Tuple[Tuple[int, int], ...]
    required_delta_keys_by_result: Tuple[Tuple[int, Tuple[str, ...]], ...]
    forbidden_delta_keys_by_result: Tuple[Tuple[int, Tuple[str, ...]], ...]

    def expected_confidence(self, result_code: int) -> int | None:
        return dict(self.confidence_by_result).get(result_code)

    def required_keys(self, result_code: int) -> Tuple[str, ...]:
        return dict(self.required_delta_keys_by_result).get(result_code, ())

    def forbidden_keys(self, result_code: int) -> Tuple[str, ...]:
        return dict(self.forbidden_delta_keys_by_result).get(result_code, ())

    def validate(
        self,
        *,
        result_code: int,
        confidence: int,
        delta: dict[str, object] | None,
    ) -> None:
        if result_code not in self.allowed_result_codes:
            raise ValueError("result code not allowed")
        expected_confidence = self.expected_confidence(result_code)
        if expected_confidence is None:
            raise ValueError("confidence contract missing")
        if confidence != expected_confidence:
            raise ValueError("confidence mismatch")

        values = {} if delta is None else delta
        if any(key not in self.delta_keys for key in values):
            raise ValueError("unexpected delta key")
        if any(
            not isinstance(value, str) or SAFE_TOKEN.fullmatch(value) is None
            for value in values.values()
        ):
            raise ValueError("delta value invalid")

        required = self.required_keys(result_code)
        if any(key not in values for key in required):
            raise ValueError("required delta key missing")

        forbidden = self.forbidden_keys(result_code)
        if any(key in values for key in forbidden):
            raise ValueError("forbidden delta key present")


@dataclass(frozen=True)
class CapabilityBinding:
    namespace: int
    action: int
    name: str
    capability: str
    effect: str
    args: Tuple[CapabilityArg, ...]
    result_contract: CapabilityResultContract | None

    @property
    def min_args(self) -> int:
        return sum(1 for arg in self.args if arg.required)

    @property
    def max_args(self) -> int:
        return len(self.args)

    def validate_arity(self, argc: int) -> None:
        if not self.min_args <= argc <= self.max_args:
            if self.min_args == self.max_args:
                expected = str(self.min_args)
            else:
                expected = f"{self.min_args}..{self.max_args}"
            raise ValueError(
                f"capability {self.namespace:02X}:{self.action:02X} argc {argc} does not match {expected}"
            )

    def validate_result(
        self,
        *,
        result_code: int,
        confidence: int,
        delta: dict[str, object] | None,
    ) -> None:
        if self.result_contract is None:
            raise ValueError("capability result contract missing")
        self.result_contract.validate(
            result_code=result_code,
            confidence=confidence,
            delta=delta,
        )


def _parse_result_contract(action: dict) -> CapabilityResultContract | None:
    result = action.get("result_contract")
    if result is None:
        return None

    return CapabilityResultContract(
        delta_keys=tuple(str(key) for key in result.get("delta_keys", [])),
        allowed_result_codes=tuple(int(code) for code in result.get("allowed_result_codes", [])),
        confidence_by_result=tuple(
            sorted(
                (int(code), int(value))
                for code, value in result.get("confidence_by_result", {}).items()
            )
        ),
        required_delta_keys_by_result=tuple(
            sorted(
                (int(code), tuple(str(key) for key in keys))
                for code, keys in result.get("required_delta_keys_by_result", {}).items()
            )
        ),
        forbidden_delta_keys_by_result=tuple(
            sorted(
                (int(code), tuple(str(key) for key in keys))
                for code, keys in result.get("forbidden_delta_keys_by_result", {}).items()
            )
        ),
    )


def load_capability_bindings(
    registry_path: str | Path,
) -> Dict[Tuple[int, int], CapabilityBinding]:
    path = Path(registry_path)
    data = json.loads(path.read_text(encoding="utf-8"))

    if data.get("protocol_version") != 3:
        raise ValueError("CHA-X/PL bootstrap requires the CHA-X v3 semantic registry")
    if not str(data.get("schema_version", "")).startswith("chax.registry.v3."):
        raise ValueError("unsupported CHA-X registry schema")

    bindings: Dict[Tuple[int, int], CapabilityBinding] = {}
    for action in data.get("actions", []):
        namespace = int(action["namespace"], 16)
        action_id = int(action["id"], 16)
        key = (namespace, action_id)
        if key in bindings:
            raise ValueError(f"duplicate capability binding {key}")
        args = tuple(
            CapabilityArg(
                name=str(arg["name"]),
                type_name=str(arg["type"]),
                required=bool(arg.get("required", False)),
            )
            for arg in action.get("args", [])
        )
        bindings[key] = CapabilityBinding(
            namespace=namespace,
            action=action_id,
            name=str(action["name"]),
            capability=str(action["capability"]),
            effect=str(action["effect"]),
            args=args,
            result_contract=_parse_result_contract(action),
        )

    if not bindings:
        raise ValueError("registry contains no actions")
    return bindings


def allowed_capability_pairs(registry_path: str | Path) -> frozenset[tuple[int, int]]:
    return frozenset(load_capability_bindings(registry_path).keys())
