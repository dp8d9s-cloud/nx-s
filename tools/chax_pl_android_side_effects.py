from __future__ import annotations

import json
from pathlib import Path

from chax_pl_side_effects import load_side_effect_policy_catalog


def _kotlin_string(value: str) -> str:
    return json.dumps(value, ensure_ascii=False)


def android_side_effect_policy_source(
    namespace: str,
    *,
    policy_path: str | Path,
    chax_registry_path: str | Path,
    tool_registry_path: str | Path,
) -> str:
    catalog = load_side_effect_policy_catalog(
        policy_path=policy_path,
        chax_registry_path=chax_registry_path,
        tool_registry_path=tool_registry_path,
    )

    entries = []
    for policy in catalog.policies:
        if policy.chax_pair is None:
            chax_key = "null"
        else:
            namespace_id, action_id = policy.chax_pair
            chax_key = (
                f"ChaXRuntime.CapabilityKey({namespace_id}, {action_id})"
            )
        entries.append(
            "        Policy("
            f"toolId = {_kotlin_string(policy.tool_id)}, "
            f"sideEffectClass = {_kotlin_string(policy.side_effect_class)}, "
            f"confirmation = {_kotlin_string(policy.confirmation)}, "
            f"chaxKey = {chax_key}"
            ")"
        )
    policy_lines = ",\n".join(entries)

    classes = sorted(
        {
            policy.side_effect_class
            for policy in catalog.policies
        }
    )
    class_source = ", ".join(
        _kotlin_string(value)
        for value in classes
    )

    return f'''package {namespace}

internal object ChaXSideEffectPolicy {{
    const val POLICY_SHA256: String = "{catalog.policy_sha256}"
    const val EXECUTION_ENABLED: Boolean = false
    const val CONFIRMATION_TOKENS_DEFINED: Boolean = false
    const val NONCE_REPLAY_DEFINED: Boolean = false
    const val AUTHENTICATION_DEFINED: Boolean = false

    val KNOWN_CLASSES: Set<String> = setOf({class_source})

    data class Policy(
        val toolId: String,
        val sideEffectClass: String,
        val confirmation: String,
        val chaxKey: ChaXRuntime.CapabilityKey?,
    )

    private val policies: List<Policy> = listOf(
{policy_lines}
    )

    fun all(): List<Policy> = policies.toList()

    fun forToolId(toolId: String): Policy? =
        policies.firstOrNull {{ it.toolId == toolId }}

    fun forChaxPair(namespace: Int, action: Int): Policy? {{
        val key = ChaXRuntime.CapabilityKey(namespace, action)
        return policies.firstOrNull {{ it.chaxKey == key }}
    }}
}}
'''
