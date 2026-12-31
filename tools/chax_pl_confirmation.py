from __future__ import annotations

from dataclasses import dataclass
from hashlib import sha256
import json
from pathlib import Path
from typing import Sequence

from chax_pl_capabilities import SAFE_TOKEN
from chax_pl_invocation import (
    InvocationArgSpec,
    InvocationSchema,
    normalize_invocation_args,
)
from chax_pl_side_effects import (
    CachedSideEffectPolicyCatalog,
    SideEffectPolicy,
)


CONFIRMATION_REQUIREMENT_SCHEMA_VERSION = (
    "chax.confirmation_requirement.v1"
)
CONFIRMATION_REQUIREMENT_DOMAIN = (
    b"CHAX-CONFIRMATION-REQUIREMENT-v1\x00"
)


class ConfirmationRequirementValidationError(ValueError):
    pass


@dataclass(frozen=True)
class ConfirmationRequirement:
    requirement_id: str
    request_id: str
    node_id: str
    tool_id: str
    chax_namespace: int | None
    chax_action: int | None
    side_effect_class: str
    confirmation: str
    args_sha256: str
    policy_sha256: str

    @property
    def chax_pair(self) -> tuple[int, int] | None:
        if (
            self.chax_namespace is None
            or self.chax_action is None
        ):
            return None
        return self.chax_namespace, self.chax_action


def _canonical_json_bytes(value: object) -> bytes:
    return json.dumps(
        value,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    ).encode("utf-8")


def _validate_correlation(
    request_id: object,
    node_id: object,
) -> tuple[str, str]:
    if (
        not isinstance(request_id, str)
        or SAFE_TOKEN.fullmatch(request_id) is None
    ):
        raise ConfirmationRequirementValidationError(
            "request_id must be SAFE_TOKEN"
        )
    if (
        not isinstance(node_id, str)
        or SAFE_TOKEN.fullmatch(node_id) is None
    ):
        raise ConfirmationRequirementValidationError(
            "node_id must be SAFE_TOKEN"
        )
    return request_id, node_id


def canonical_typed_args_bytes(
    arg_types: Sequence[str],
    args: Sequence[object],
) -> bytes:
    if len(arg_types) > 32:
        raise ConfirmationRequirementValidationError(
            "confirmation argument count out of range"
        )
    try:
        schema = InvocationSchema(
            tuple(
                InvocationArgSpec(
                    name=f"arg{index}",
                    kind=kind,
                )
                for index, kind in enumerate(arg_types)
            )
        )
        normalized = normalize_invocation_args(
            schema,
            args,
        )
    except ValueError as error:
        raise ConfirmationRequirementValidationError(
            str(error)
        ) from error

    payload = {
        "version": CONFIRMATION_REQUIREMENT_SCHEMA_VERSION,
        "args": [
            {
                "index": index,
                "type": kind,
                "value": (
                    str(value)
                    if kind == "u64"
                    else value
                ),
            }
            for index, (kind, value) in enumerate(
                zip(arg_types, normalized)
            )
        ],
    }
    return _canonical_json_bytes(payload)


def typed_args_sha256(
    arg_types: Sequence[str],
    args: Sequence[object],
) -> str:
    return sha256(
        canonical_typed_args_bytes(
            arg_types,
            args,
        )
    ).hexdigest()


def _requirement_payload(
    *,
    request_id: str,
    node_id: str,
    policy: SideEffectPolicy,
    args_sha256: str,
    policy_sha256: str,
) -> dict[str, object]:
    return {
        "version": CONFIRMATION_REQUIREMENT_SCHEMA_VERSION,
        "request_id": request_id,
        "node_id": node_id,
        "tool_id": policy.tool_id,
        "chax": (
            None
            if policy.chax_pair is None
            else {
                "namespace": policy.chax_namespace,
                "action": policy.chax_action,
            }
        ),
        "side_effect_class": policy.side_effect_class,
        "confirmation": policy.confirmation,
        "args_sha256": args_sha256,
        "policy_sha256": policy_sha256,
    }


def confirmation_requirement_id(
    *,
    request_id: str,
    node_id: str,
    policy: SideEffectPolicy,
    args_sha256: str,
    policy_sha256: str,
) -> str:
    digest = sha256()
    digest.update(
        CONFIRMATION_REQUIREMENT_DOMAIN
    )
    digest.update(
        _canonical_json_bytes(
            _requirement_payload(
                request_id=request_id,
                node_id=node_id,
                policy=policy,
                args_sha256=args_sha256,
                policy_sha256=policy_sha256,
            )
        )
    )
    return digest.hexdigest()


def canonical_confirmation_requirement_bytes(
    requirement: ConfirmationRequirement,
) -> bytes:
    payload = {
        "requirement_id": requirement.requirement_id,
        "request_id": requirement.request_id,
        "node_id": requirement.node_id,
        "tool_id": requirement.tool_id,
        "chax": (
            None
            if requirement.chax_pair is None
            else {
                "namespace": requirement.chax_namespace,
                "action": requirement.chax_action,
            }
        ),
        "side_effect_class": requirement.side_effect_class,
        "confirmation": requirement.confirmation,
        "args_sha256": requirement.args_sha256,
        "policy_sha256": requirement.policy_sha256,
        "version": CONFIRMATION_REQUIREMENT_SCHEMA_VERSION,
    }
    return _canonical_json_bytes(payload)


class ConfirmationRequirementFactory:
    def __init__(
        self,
        *,
        policy_path: str | Path,
        chax_registry_path: str | Path,
        tool_registry_path: str | Path,
    ) -> None:
        self.catalog = CachedSideEffectPolicyCatalog(
            policy_path=policy_path,
            chax_registry_path=chax_registry_path,
            tool_registry_path=tool_registry_path,
        )

    @property
    def policy_sha256(self) -> str:
        return self.catalog.catalog.policy_sha256

    def _build(
        self,
        *,
        request_id: str,
        node_id: str,
        policy: SideEffectPolicy,
        arg_types: Sequence[str],
        args: Sequence[object],
    ) -> ConfirmationRequirement:
        request_id, node_id = _validate_correlation(
            request_id,
            node_id,
        )
        if policy.confirmation != "required":
            raise ConfirmationRequirementValidationError(
                "side-effect policy must require confirmation"
            )

        args_digest = typed_args_sha256(
            arg_types,
            args,
        )
        requirement_id = confirmation_requirement_id(
            request_id=request_id,
            node_id=node_id,
            policy=policy,
            args_sha256=args_digest,
            policy_sha256=self.policy_sha256,
        )
        return ConfirmationRequirement(
            requirement_id=requirement_id,
            request_id=request_id,
            node_id=node_id,
            tool_id=policy.tool_id,
            chax_namespace=policy.chax_namespace,
            chax_action=policy.chax_action,
            side_effect_class=policy.side_effect_class,
            confirmation=policy.confirmation,
            args_sha256=args_digest,
            policy_sha256=self.policy_sha256,
        )

    def for_tool_id(
        self,
        *,
        request_id: str,
        node_id: str,
        tool_id: str,
        arg_types: Sequence[str],
        args: Sequence[object],
    ) -> ConfirmationRequirement:
        policy = self.catalog.for_tool_id(
            tool_id
        )
        if policy is None:
            raise ConfirmationRequirementValidationError(
                "tool is not a registered side effect"
            )
        return self._build(
            request_id=request_id,
            node_id=node_id,
            policy=policy,
            arg_types=arg_types,
            args=args,
        )

    def for_chax_pair(
        self,
        *,
        request_id: str,
        node_id: str,
        namespace: int,
        action: int,
        arg_types: Sequence[str],
        args: Sequence[object],
    ) -> ConfirmationRequirement:
        if (
            isinstance(namespace, bool)
            or isinstance(action, bool)
            or not isinstance(namespace, int)
            or not isinstance(action, int)
            or not 0 <= namespace <= 0xFF
            or not 0 <= action <= 0xFF
        ):
            raise ConfirmationRequirementValidationError(
                "CHA-X capability identity must be u8:u8"
            )
        policy = self.catalog.for_chax_pair(
            namespace,
            action,
        )
        if policy is None:
            raise ConfirmationRequirementValidationError(
                "CHA-X capability is not a registered side effect"
            )
        return self._build(
            request_id=request_id,
            node_id=node_id,
            policy=policy,
            arg_types=arg_types,
            args=args,
        )
