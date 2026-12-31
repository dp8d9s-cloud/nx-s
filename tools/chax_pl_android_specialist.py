from __future__ import annotations

from pathlib import Path

from chax_pl_specialist import load_specialist_registry


def _kotlin_string(value: str) -> str:
    return '"' + value.replace('\\', '\\\\').replace('"', '\\"') + '"'


def android_specialist_source(
    namespace: str,
    *,
    registry_path: str | Path,
) -> str:
    registry = load_specialist_registry(registry_path)
    operation_lines = []
    for op in registry.operations:
        inputs = ", ".join(
            "InputSpec("
            f"name = {_kotlin_string(spec.name)}, "
            f"kind = {_kotlin_string(spec.kind)}"
            ")"
            for spec in op.inputs
        )
        operation_lines.append(
            "        Operation("
            f"specialistId = {_kotlin_string(op.specialist_id)}, "
            f"operationId = {_kotlin_string(op.operation_id)}, "
            f"authority = {_kotlin_string(op.authority)}, "
            f"inputs = listOf({inputs}), "
            f"resultKind = {_kotlin_string(op.result_kind)}"
            ")"
        )
    operations = ",\n".join(operation_lines)

    template = r'''package __NAMESPACE__

import java.math.BigInteger
import java.security.MessageDigest

internal object ChaXSpecialist {
    private const val REQUEST_VERSION = "chax.specialist_request.v1"
    private const val RESULT_VERSION = "chax.specialist_result.v1"
    private const val REQUEST_DOMAIN = "CHAX-SPECIALIST-REQUEST-v1"
    private const val RESULT_DOMAIN = "CHAX-SPECIALIST-RESULT-v1"
    private val safeToken = Regex("^[A-Za-z0-9._:@/+-]{1,128}$")
    private val u64Max = BigInteger("18446744073709551615")

    data class InputSpec(
        val name: String,
        val kind: String,
    )

    data class Operation(
        val specialistId: String,
        val operationId: String,
        val authority: String,
        val inputs: List<InputSpec>,
        val resultKind: String,
    )

    data class Request(
        val requestId: String,
        val correlationRequestId: String,
        val nodeId: String,
        val specialistId: String,
        val operationId: String,
        val inputs: List<Any>,
    )

    data class Provenance(
        val sourceId: String,
        val sourceRevision: String,
        val recordId: String,
    )

    data class ProviderResult(
        val value: Any,
        val provenance: Provenance,
    )

    data class Result(
        val resultId: String,
        val specialistRequestId: String,
        val specialistId: String,
        val operationId: String,
        val resultKind: String,
        val resultValue: Any,
        val provenance: Provenance,
        val verifierStatus: String = "verified",
    )

    interface Provider {
        val specialistId: String
        fun dispatch(
            operationId: String,
            inputs: List<Any>,
        ): ProviderResult
    }

    private val operations: List<Operation> = listOf(
__OPS__
    )

    private fun ByteArray.hex(): String =
        joinToString("") { "%02x".format(it) }

    private fun hash(
        domain: String,
        payload: String,
    ): String {
        val digest = MessageDigest.getInstance("SHA-256")
        digest.update(domain.toByteArray(Charsets.UTF_8))
        digest.update(byteArrayOf(0))
        digest.update(payload.toByteArray(Charsets.UTF_8))
        return digest.digest().hex()
    }

    private fun q(value: String): String {
        require(
            value.none { ch ->
                ch.code == 34 || ch.code == 92 || ch.code < 0x20
            }
        ) { "canonical JSON string contains forbidden character" }
        return 34.toChar() + value + 34.toChar()
    }

    private fun requireToken(
        value: String,
        role: String,
    ): String {
        require(safeToken.matches(value)) {
            role + " must be SAFE_TOKEN"
        }
        return value
    }

    private fun operationFor(
        specialistId: String,
        operationId: String,
    ): Operation {
        requireToken(specialistId, "specialist_id")
        requireToken(operationId, "operation_id")
        return operations.firstOrNull {
            it.specialistId == specialistId &&
                it.operationId == operationId
        } ?: error(
            "unknown specialist operation " +
                specialistId + "." + operationId
        )
    }

    private fun normalizeU64(value: Any): BigInteger {
        val normalized = when (value) {
            is BigInteger -> value
            is Int -> BigInteger.valueOf(value.toLong())
            is Long -> BigInteger.valueOf(value)
            else -> error("specialist value must be u64")
        }
        require(normalized >= BigInteger.ZERO && normalized <= u64Max) {
            "specialist value u64 out of range"
        }
        return normalized
    }

    private fun normalizeValue(
        kind: String,
        value: Any,
        role: String,
    ): Any = when (kind) {
        "u64" -> normalizeU64(value)
        "token" -> {
            val token = value as? String
                ?: error(role + " must be SAFE_TOKEN")
            requireToken(token, role)
        }
        else -> error("unsupported specialist value type " + kind)
    }

    private fun valueJson(
        kind: String,
        value: Any,
    ): String = when (kind) {
        "u64" -> q((value as BigInteger).toString())
        "token" -> q(value as String)
        else -> error("unsupported specialist value type " + kind)
    }

    private fun normalizeInputs(
        operation: Operation,
        inputs: List<Any>,
    ): List<Any> {
        require(inputs.size == operation.inputs.size) {
            "specialist input_count mismatch"
        }
        return operation.inputs.mapIndexed { index, spec ->
            normalizeValue(
                spec.kind,
                inputs[index],
                "specialist input[" + index + "]",
            )
        }
    }

    private fun requestPayloadJson(
        correlationRequestId: String,
        nodeId: String,
        operation: Operation,
        inputs: List<Any>,
    ): String {
        val inputItems = operation.inputs.indices.map { index ->
            val spec = operation.inputs[index]
            "{" +
                q("kind") + ":" + q(spec.kind) + "," +
                q("name") + ":" + q(spec.name) + "," +
                q("value") + ":" +
                valueJson(spec.kind, inputs[index]) +
                "}"
        }
        return "{" +
            q("correlation_request_id") + ":" +
                q(correlationRequestId) + "," +
            q("inputs") + ":[" + inputItems.joinToString(",") + "]," +
            q("node_id") + ":" + q(nodeId) + "," +
            q("operation_id") + ":" + q(operation.operationId) + "," +
            q("specialist_id") + ":" + q(operation.specialistId) + "," +
            q("version") + ":" + q(REQUEST_VERSION) +
            "}"
    }

    fun buildRequest(
        correlationRequestId: String,
        nodeId: String,
        specialistId: String,
        operationId: String,
        inputs: List<Any>,
    ): Request {
        requireToken(
            correlationRequestId,
            "correlation_request_id",
        )
        requireToken(nodeId, "node_id")
        val operation = operationFor(
            specialistId,
            operationId,
        )
        val normalized = normalizeInputs(
            operation,
            inputs,
        )
        val payload = requestPayloadJson(
            correlationRequestId,
            nodeId,
            operation,
            normalized,
        )
        return Request(
            requestId = hash(REQUEST_DOMAIN, payload),
            correlationRequestId = correlationRequestId,
            nodeId = nodeId,
            specialistId = operation.specialistId,
            operationId = operation.operationId,
            inputs = normalized,
        )
    }

    private fun validateRequest(
        request: Request,
    ): Operation {
        val rebuilt = buildRequest(
            request.correlationRequestId,
            request.nodeId,
            request.specialistId,
            request.operationId,
            request.inputs,
        )
        require(rebuilt == request) {
            "specialist request identity/metadata mismatch"
        }
        return operationFor(
            request.specialistId,
            request.operationId,
        )
    }

    private fun validateProvenance(
        provenance: Provenance,
    ): Provenance = Provenance(
        sourceId = requireToken(
            provenance.sourceId,
            "provenance source_id",
        ),
        sourceRevision = requireToken(
            provenance.sourceRevision,
            "provenance source_revision",
        ),
        recordId = requireToken(
            provenance.recordId,
            "provenance record_id",
        ),
    )

    private fun resultPayloadJson(
        request: Request,
        operation: Operation,
        value: Any,
        provenance: Provenance,
    ): String {
        val provenanceJson = "{" +
            q("record_id") + ":" + q(provenance.recordId) + "," +
            q("source_id") + ":" + q(provenance.sourceId) + "," +
            q("source_revision") + ":" +
                q(provenance.sourceRevision) +
            "}"
        return "{" +
            q("operation_id") + ":" + q(operation.operationId) + "," +
            q("provenance") + ":" + provenanceJson + "," +
            q("result_kind") + ":" + q(operation.resultKind) + "," +
            q("result_value") + ":" +
                valueJson(operation.resultKind, value) + "," +
            q("specialist_id") + ":" + q(operation.specialistId) + "," +
            q("specialist_request_id") + ":" +
                q(request.requestId) + "," +
            q("verifier_status") + ":" + q("verified") + "," +
            q("version") + ":" + q(RESULT_VERSION) +
            "}"
    }

    private fun buildResult(
        request: Request,
        operation: Operation,
        providerResult: ProviderResult,
    ): Result {
        val value = normalizeValue(
            operation.resultKind,
            providerResult.value,
            "specialist result",
        )
        val provenance = validateProvenance(
            providerResult.provenance
        )
        val payload = resultPayloadJson(
            request,
            operation,
            value,
            provenance,
        )
        return Result(
            resultId = hash(RESULT_DOMAIN, payload),
            specialistRequestId = request.requestId,
            specialistId = operation.specialistId,
            operationId = operation.operationId,
            resultKind = operation.resultKind,
            resultValue = value,
            provenance = provenance,
            verifierStatus = "verified",
        )
    }

    fun execute(
        request: Request,
        providers: Map<String, Provider>,
        isCancelled: (() -> Boolean)? = null,
    ): Result {
        val operation = validateRequest(request)
        if (isCancelled?.invoke() == true) {
            error("specialist request cancelled before dispatch")
        }
        val provider = providers[request.specialistId]
            ?: error(
                "specialist provider unavailable " +
                    request.specialistId
            )
        require(provider.specialistId == request.specialistId) {
            "specialist provider identity mismatch"
        }
        val providerResult = provider.dispatch(
            request.operationId,
            request.inputs,
        )
        val result = buildResult(
            request,
            operation,
            providerResult,
        )
        if (isCancelled?.invoke() == true) {
            error(
                "specialist request cancelled after provider return"
            )
        }
        return result
    }

    class InMemoryMemoryProvider(
        records: Map<String, String>,
        private val sourceRevision: String = "memory-v1",
    ) : Provider {
        override val specialistId: String = "memory"
        private val records = records.toMap()
        var calls: Int = 0
            private set

        init {
            requireToken(
                sourceRevision,
                "memory source_revision",
            )
        }

        override fun dispatch(
            operationId: String,
            inputs: List<Any>,
        ): ProviderResult {
            require(operationId == "read_token") {
                "memory provider operation forbidden"
            }
            require(inputs.size == 1 && inputs[0] is String) {
                "memory provider input invalid"
            }
            calls++
            val key = inputs[0] as String
            val value = records[key]
                ?: error("memory record not found " + key)
            requireToken(value, "memory value")
            return ProviderResult(
                value = value,
                provenance = Provenance(
                    sourceId = "memory.local",
                    sourceRevision = sourceRevision,
                    recordId = key,
                ),
            )
        }
    }

    class MockEchoProvider : Provider {
        override val specialistId: String = "mock"
        var calls: Int = 0
            private set

        override fun dispatch(
            operationId: String,
            inputs: List<Any>,
        ): ProviderResult {
            require(operationId == "echo_u64") {
                "mock provider operation forbidden"
            }
            calls++
            return ProviderResult(
                value = inputs[0],
                provenance = Provenance(
                    sourceId = "mock.local",
                    sourceRevision = "mock-v1",
                    recordId = "echo",
                ),
            )
        }
    }
}
'''
    return (
        template
        .replace("__NAMESPACE__", namespace)
        .replace("__OPS__", operations)
    )
