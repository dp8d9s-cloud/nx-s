from __future__ import annotations

from dataclasses import dataclass
from hashlib import sha256
import json
from pathlib import Path
from typing import Mapping


POLICY_SCHEMA_VERSION = "chax.side_effect_policy.v1"
KNOWN_SIDE_EFFECT_CLASSES = frozenset(
    {
        "reversible_low",
        "external_commit",
        "destructive",
        "hardware_cost",
    }
)
KNOWN_CONFIRMATION_POLICIES = frozenset({"required"})


class SideEffectPolicyValidationError(ValueError):
    pass


@dataclass(frozen=True)
class SideEffectPolicy:
    tool_id: str
    side_effect_class: str
    confirmation: str
    chax_namespace: int | None = None
    chax_action: int | None = None

    @property
    def chax_pair(self) -> tuple[int, int] | None:
        if self.chax_namespace is None or self.chax_action is None:
            return None
        return self.chax_namespace, self.chax_action


@dataclass(frozen=True)
class SideEffectPolicyCatalog:
    policies: tuple[SideEffectPolicy, ...]
    policy_sha256: str

    @property
    def by_tool_id(self) -> dict[str, SideEffectPolicy]:
        return {
            policy.tool_id: policy
            for policy in self.policies
        }

    @property
    def by_chax_pair(
        self,
    ) -> dict[tuple[int, int], SideEffectPolicy]:
        return {
            policy.chax_pair: policy
            for policy in self.policies
            if policy.chax_pair is not None
        }

    def for_tool_id(
        self,
        tool_id: str,
    ) -> SideEffectPolicy | None:
        return self.by_tool_id.get(tool_id)

    def for_chax_pair(
        self,
        namespace: int,
        action: int,
    ) -> SideEffectPolicy | None:
        return self.by_chax_pair.get(
            (namespace, action)
        )


def _canonical_json_bytes(value: object) -> bytes:
    return json.dumps(
        value,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    ).encode("utf-8")


def _load_json(path: str | Path) -> dict:
    parsed = json.loads(
        Path(path).read_text(encoding="utf-8")
    )
    if not isinstance(parsed, dict):
        raise SideEffectPolicyValidationError(
            "registry root must be an object"
        )
    return parsed


def _validate_u8(value: object, role: str) -> int:
    if (
        isinstance(value, bool)
        or not isinstance(value, int)
        or not 0 <= value <= 0xFF
    ):
        raise SideEffectPolicyValidationError(
            f"{role} must be u8"
        )
    return value


def load_side_effect_policy_catalog(
    *,
    policy_path: str | Path,
    chax_registry_path: str | Path,
    tool_registry_path: str | Path,
) -> SideEffectPolicyCatalog:
    policy_doc = _load_json(policy_path)
    chax_doc = _load_json(chax_registry_path)
    tool_doc = _load_json(tool_registry_path)

    if policy_doc.get("schema_version") != POLICY_SCHEMA_VERSION:
        raise SideEffectPolicyValidationError(
            "unsupported side-effect policy schema"
        )

    class_enum = policy_doc.get("class_enum")
    if (
        not isinstance(class_enum, list)
        or frozenset(class_enum) != KNOWN_SIDE_EFFECT_CLASSES
        or len(class_enum) != len(KNOWN_SIDE_EFFECT_CLASSES)
    ):
        raise SideEffectPolicyValidationError(
            "side-effect class enum mismatch"
        )

    confirmation_enum = policy_doc.get(
        "confirmation_enum"
    )
    if (
        not isinstance(confirmation_enum, list)
        or frozenset(confirmation_enum)
        != KNOWN_CONFIRMATION_POLICIES
        or len(confirmation_enum)
        != len(KNOWN_CONFIRMATION_POLICIES)
    ):
        raise SideEffectPolicyValidationError(
            "confirmation enum mismatch"
        )

    raw_policies = policy_doc.get("policies")
    if not isinstance(raw_policies, list):
        raise SideEffectPolicyValidationError(
            "policies must be a list"
        )

    policies: list[SideEffectPolicy] = []
    seen_tool_ids: set[str] = set()
    seen_pairs: set[tuple[int, int]] = set()

    for index, raw in enumerate(raw_policies):
        if not isinstance(raw, dict):
            raise SideEffectPolicyValidationError(
                f"policy[{index}] must be an object"
            )
        tool_id = raw.get("tool_id")
        if not isinstance(tool_id, str) or not tool_id:
            raise SideEffectPolicyValidationError(
                f"policy[{index}] tool_id invalid"
            )
        if tool_id in seen_tool_ids:
            raise SideEffectPolicyValidationError(
                f"duplicate policy tool_id {tool_id}"
            )
        seen_tool_ids.add(tool_id)

        side_effect_class = raw.get(
            "side_effect_class"
        )
        if side_effect_class not in KNOWN_SIDE_EFFECT_CLASSES:
            raise SideEffectPolicyValidationError(
                f"policy {tool_id}: unknown side-effect class"
            )
        confirmation = raw.get("confirmation")
        if confirmation not in KNOWN_CONFIRMATION_POLICIES:
            raise SideEffectPolicyValidationError(
                f"policy {tool_id}: confirmation must be required"
            )

        has_namespace = "chax_namespace" in raw
        has_action = "chax_action" in raw
        if has_namespace != has_action:
            raise SideEffectPolicyValidationError(
                f"policy {tool_id}: incomplete CHA-X pair"
            )

        namespace = None
        action = None
        if has_namespace:
            namespace = _validate_u8(
                raw["chax_namespace"],
                "chax_namespace",
            )
            action = _validate_u8(
                raw["chax_action"],
                "chax_action",
            )
            pair = (namespace, action)
            if pair in seen_pairs:
                raise SideEffectPolicyValidationError(
                    "duplicate CHA-X policy pair "
                    f"{namespace:02X}:{action:02X}"
                )
            seen_pairs.add(pair)

        policies.append(
            SideEffectPolicy(
                tool_id=tool_id,
                side_effect_class=side_effect_class,
                confirmation=confirmation,
                chax_namespace=namespace,
                chax_action=action,
            )
        )

    by_tool = {
        policy.tool_id: policy
        for policy in policies
    }
    by_pair = {
        policy.chax_pair: policy
        for policy in policies
        if policy.chax_pair is not None
    }

    tool_capabilities = tool_doc.get("capabilities")
    if not isinstance(tool_capabilities, list):
        raise SideEffectPolicyValidationError(
            "tool capability registry malformed"
        )

    tool_side_effect_ids: set[str] = set()
    for entry in tool_capabilities:
        if not isinstance(entry, dict):
            raise SideEffectPolicyValidationError(
                "tool capability entry malformed"
            )
        effect = entry.get("effect")
        tool_id = entry.get("id")
        if not isinstance(tool_id, str):
            raise SideEffectPolicyValidationError(
                "tool capability id malformed"
            )

        if effect == "side_effect":
            tool_side_effect_ids.add(tool_id)
            policy = by_tool.get(tool_id)
            if policy is None:
                raise SideEffectPolicyValidationError(
                    f"missing policy for tool side effect {tool_id}"
                )
            if entry.get("confirmation") != "required":
                raise SideEffectPolicyValidationError(
                    f"tool side effect {tool_id} must require confirmation"
                )
        elif effect == "read":
            if tool_id in by_tool:
                raise SideEffectPolicyValidationError(
                    f"policy incorrectly targets read tool {tool_id}"
                )
            confirmation = entry.get("confirmation")
            if confirmation not in (None, "none"):
                raise SideEffectPolicyValidationError(
                    f"read tool {tool_id} has invalid confirmation"
                )
        else:
            raise SideEffectPolicyValidationError(
                f"tool capability {tool_id} has unknown effect"
            )

    extra_tools = seen_tool_ids - tool_side_effect_ids
    if extra_tools:
        raise SideEffectPolicyValidationError(
            "policy targets unknown/non-side-effect tool "
            f"{sorted(extra_tools)[0]}"
        )

    chax_actions = chax_doc.get("actions")
    if not isinstance(chax_actions, list):
        raise SideEffectPolicyValidationError(
            "CHA-X registry malformed"
        )

    chax_side_effect_pairs: set[tuple[int, int]] = set()
    for entry in chax_actions:
        if not isinstance(entry, dict):
            raise SideEffectPolicyValidationError(
                "CHA-X action entry malformed"
            )
        effect = entry.get("effect")
        namespace_raw = entry.get("namespace")
        action_raw = entry.get("id")
        try:
            namespace = int(str(namespace_raw), 16)
            action = int(str(action_raw), 16)
        except ValueError as error:
            raise SideEffectPolicyValidationError(
                "CHA-X namespace/action malformed"
            ) from error
        pair = (namespace, action)

        if effect == "side_effect":
            chax_side_effect_pairs.add(pair)
            policy = by_pair.get(pair)
            if policy is None:
                raise SideEffectPolicyValidationError(
                    "missing policy for CHA-X side effect "
                    f"{namespace:02X}:{action:02X}"
                )
        elif effect == "read":
            if pair in by_pair:
                raise SideEffectPolicyValidationError(
                    "policy incorrectly targets CHA-X read "
                    f"{namespace:02X}:{action:02X}"
                )
        else:
            raise SideEffectPolicyValidationError(
                "CHA-X action has unknown effect"
            )

    extra_pairs = set(by_pair) - chax_side_effect_pairs
    if extra_pairs:
        namespace, action = sorted(extra_pairs)[0]
        raise SideEffectPolicyValidationError(
            "policy targets unknown/non-side-effect CHA-X action "
            f"{namespace:02X}:{action:02X}"
        )

    sorted_policies = tuple(
        sorted(
            policies,
            key=lambda item: item.tool_id,
        )
    )
    return SideEffectPolicyCatalog(
        policies=sorted_policies,
        policy_sha256=sha256(
            _canonical_json_bytes(policy_doc)
        ).hexdigest(),
    )


class CachedSideEffectPolicyCatalog:
    def __init__(
        self,
        *,
        policy_path: str | Path,
        chax_registry_path: str | Path,
        tool_registry_path: str | Path,
    ) -> None:
        self.catalog = load_side_effect_policy_catalog(
            policy_path=policy_path,
            chax_registry_path=chax_registry_path,
            tool_registry_path=tool_registry_path,
        )
        self._by_tool = self.catalog.by_tool_id
        self._by_pair = self.catalog.by_chax_pair

    def for_tool_id(
        self,
        tool_id: str,
    ) -> SideEffectPolicy | None:
        return self._by_tool.get(tool_id)

    def for_chax_pair(
        self,
        namespace: int,
        action: int,
    ) -> SideEffectPolicy | None:
        return self._by_pair.get((namespace, action))
