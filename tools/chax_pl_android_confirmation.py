from __future__ import annotations


def android_confirmation_requirement_source(
    namespace: str,
) -> str:
    return f'''package {namespace}

import java.math.BigInteger
import java.security.MessageDigest

internal object ChaXConfirmationRequirement {{
    private const val VERSION = "chax.confirmation_requirement.v1"
    private const val DOMAIN = "CHAX-CONFIRMATION-REQUIREMENT-v1"
    private val safeToken = Regex("^[A-Za-z0-9._:@/+-]{{1,128}}$")
    private val u64Max = BigInteger("18446744073709551615")

    data class Requirement(
        val requirementId: String,
        val requestId: String,
        val nodeId: String,
        val toolId: String,
        val chaxKey: ChaXRuntime.CapabilityKey?,
        val sideEffectClass: String,
        val confirmation: String,
        val argsSha256: String,
        val policySha256: String,
    )

    private fun ByteArray.hex(): String =
        joinToString("") {{ "%02x".format(it) }}

    private fun sha256(data: ByteArray): String =
        MessageDigest.getInstance("SHA-256")
            .digest(data)
            .hex()

    private fun jsonString(value: String): String {{
        require(
            value.none {{ ch ->
                ch == '"' || ch.code == 92 || ch.code < 0x20
            }}
        ) {{ "canonical JSON string contains forbidden character" }}
        return '"' + value + '"'
    }}

    private fun normalizeU64(value: Any): BigInteger {{
        val normalized = when (value) {{
            is BigInteger -> value
            is Int -> BigInteger.valueOf(value.toLong())
            is Long -> BigInteger.valueOf(value)
            else -> error("confirmation arg must be u64")
        }}
        require(normalized >= BigInteger.ZERO && normalized <= u64Max) {{
            "confirmation arg u64 out of range"
        }}
        return normalized
    }}

    private fun canonicalTypedArgsJson(
        argTypes: List<String>,
        args: List<Any>,
    ): String {{
        require(argTypes.size <= 32) {{
            "confirmation argument count out of range"
        }}
        require(argTypes.size == args.size) {{
            "invocation arg_count mismatch"
        }}
        val items = argTypes.indices.map {{ index ->
            val kind = argTypes[index]
            val valueJson = when (kind) {{
                "u64" -> jsonString(
                    normalizeU64(args[index]).toString()
                )
                "token" -> {{
                    val token = args[index] as? String
                        ?: error("invocation arg[" + index + "] must be SAFE_TOKEN")
                    require(safeToken.matches(token)) {{
                        "invocation arg[" + index + "] must be SAFE_TOKEN"
                    }}
                    jsonString(token)
                }}
                else -> error("unsupported invocation arg type " + kind)
            }}
            "{{" + jsonString("index") + ":" + index +
                "," + jsonString("type") + ":" + jsonString(kind) +
                "," + jsonString("value") + ":" + valueJson + "}}"
        }}
        return "{{" + jsonString("args") + ":[" +
            items.joinToString(",") + "]," +
            jsonString("version") + ":" + jsonString(VERSION) + "}}"
    }}

    fun typedArgsSha256(
        argTypes: List<String>,
        args: List<Any>,
    ): String = sha256(
        canonicalTypedArgsJson(argTypes, args)
            .toByteArray(Charsets.UTF_8)
    )

    private fun requirementPayloadJson(
        requestId: String,
        nodeId: String,
        policy: ChaXSideEffectPolicy.Policy,
        argsSha256: String,
    ): String {{
        val chaxJson = if (policy.chaxKey == null) {{
            "null"
        }} else {{
            "{{" + jsonString("action") + ":" + policy.chaxKey.action +
                "," + jsonString("namespace") + ":" + policy.chaxKey.namespace + "}}"
        }}
        return "{{" +
            jsonString("args_sha256") + ":" + jsonString(argsSha256) + "," +
            jsonString("chax") + ":" + chaxJson + "," +
            jsonString("confirmation") + ":" + jsonString(policy.confirmation) + "," +
            jsonString("node_id") + ":" + jsonString(nodeId) + "," +
            jsonString("policy_sha256") + ":" +
                jsonString(ChaXSideEffectPolicy.POLICY_SHA256) + "," +
            jsonString("request_id") + ":" + jsonString(requestId) + "," +
            jsonString("side_effect_class") + ":" +
                jsonString(policy.sideEffectClass) + "," +
            jsonString("tool_id") + ":" + jsonString(policy.toolId) + "," +
            jsonString("version") + ":" + jsonString(VERSION) + "}}"
    }}

    private fun requirementId(payload: String): String {{
        val digest = MessageDigest.getInstance("SHA-256")
        digest.update(DOMAIN.toByteArray(Charsets.UTF_8))
        digest.update(byteArrayOf(0))
        digest.update(payload.toByteArray(Charsets.UTF_8))
        return digest.digest().hex()
    }}

    private fun build(
        requestId: String,
        nodeId: String,
        policy: ChaXSideEffectPolicy.Policy,
        argTypes: List<String>,
        args: List<Any>,
    ): Requirement {{
        require(safeToken.matches(requestId)) {{
            "request_id must be SAFE_TOKEN"
        }}
        require(safeToken.matches(nodeId)) {{
            "node_id must be SAFE_TOKEN"
        }}
        require(policy.confirmation == "required") {{
            "side-effect policy must require confirmation"
        }}
        val argsDigest = typedArgsSha256(argTypes, args)
        val payload = requirementPayloadJson(
            requestId,
            nodeId,
            policy,
            argsDigest,
        )
        return Requirement(
            requirementId = requirementId(payload),
            requestId = requestId,
            nodeId = nodeId,
            toolId = policy.toolId,
            chaxKey = policy.chaxKey,
            sideEffectClass = policy.sideEffectClass,
            confirmation = policy.confirmation,
            argsSha256 = argsDigest,
            policySha256 = ChaXSideEffectPolicy.POLICY_SHA256,
        )
    }}

    fun forToolId(
        requestId: String,
        nodeId: String,
        toolId: String,
        argTypes: List<String>,
        args: List<Any>,
    ): Requirement {{
        val policy = ChaXSideEffectPolicy.forToolId(toolId)
            ?: error("tool is not a registered side effect")
        return build(
            requestId,
            nodeId,
            policy,
            argTypes,
            args,
        )
    }}

    fun forChaxPair(
        requestId: String,
        nodeId: String,
        namespace: Int,
        action: Int,
        argTypes: List<String>,
        args: List<Any>,
    ): Requirement {{
        require(namespace in 0..255 && action in 0..255) {{
            "CHA-X capability identity must be u8:u8"
        }}
        val policy = ChaXSideEffectPolicy.forChaxPair(
            namespace,
            action,
        ) ?: error("CHA-X capability is not a registered side effect")
        return build(
            requestId,
            nodeId,
            policy,
            argTypes,
            args,
        )
    }}
}}
'''
