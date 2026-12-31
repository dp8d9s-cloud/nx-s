from __future__ import annotations

import json

from chax_pl_capabilities import SAFE_TOKEN_PATTERN


def android_dataflow_runtime_source(namespace: str) -> str:
    safe_token = json.dumps(SAFE_TOKEN_PATTERN)
    return f'''package {namespace}

import java.math.BigInteger

internal object ChaXDataflowRuntime {{
    private val safeToken = Regex({safe_token})
    private val u64Max = BigInteger.ONE.shiftLeft(64).subtract(BigInteger.ONE)
    private val supportedResultKinds = setOf("u64", "token", "bool")

    sealed interface ArgSource

    data class LiteralArg(val value: Any) : ArgSource

    data class ResultArg(val nodeId: String) : ArgSource

    data class TypedPlanHandle(
        val planId: String,
        val packageBytes: ByteArray,
        val argTypes: List<String>,
        val resultKind: String,
    )

    data class Node(
        val nodeId: String,
        val planId: String,
        val args: List<ArgSource>,
        val dependencies: List<String> = emptyList(),
    )

    data class CapabilityTrace(
        val requestId: String,
        val nodeId: String,
        val callIndex: Int,
        val namespace: Int,
        val action: Int,
        val args: List<Any>,
        val resultCode: Int,
        val confidence: Int,
        val delta: Map<String, String>,
        val error: String?,
    )

    data class NodeResult(
        val requestId: String,
        val nodeId: String,
        val planId: String,
        val executionIndex: Int,
        val returnValue: Any,
        val capabilityTrace: List<CapabilityTrace>,
    )

    data class Result(
        val requestId: String,
        val parentRequestId: String?,
        val executionOrder: List<String>,
        val nodeResults: List<NodeResult>,
        val capabilityTrace: List<CapabilityTrace>,
    )

    class CancellationControl(
        val cancellationId: String,
    ) {{
        @Volatile
        private var cancelledFlag: Boolean = false
        @Volatile
        private var cancellationReason: String = "REQUESTED"

        init {{
            require(safeToken.matches(cancellationId)) {{
                "cancellation_id must be SAFE_TOKEN"
            }}
        }}

        @Synchronized
        fun cancel(reason: String = "REQUESTED") {{
            require(safeToken.matches(reason)) {{
                "cancellation reason must be SAFE_TOKEN"
            }}
            if (!cancelledFlag) {{
                cancellationReason = reason
                cancelledFlag = true
            }}
        }}

        fun isCancelled(): Boolean = cancelledFlag

        fun reason(): String = cancellationReason
    }}

    data class CancellationStatus(
        val cancellationId: String,
        val requestId: String,
        val nodeId: String?,
        val checkpointId: BigInteger?,
        val stage: String,
        val reason: String,
        val completedNodes: List<String>,
    )

    data class CooperativeResult(
        val requestId: String,
        val parentRequestId: String?,
        val plannedOrder: List<String>,
        val completedOrder: List<String>,
        val nodeResults: List<NodeResult>,
        val capabilityTrace: List<CapabilityTrace>,
        val cancellation: CancellationStatus?,
    ) {{
        val cancelled: Boolean
            get() = cancellation != null
    }}

    private class CheckpointCancelled(
        val checkpointId: BigInteger,
    ) : RuntimeException("cancelled at checkpoint " + checkpointId)

    private class CorrelatingAdapter(
        private val inner: ChaXRuntime.CapabilityAdapter?,
    ) : ChaXRuntime.CapabilityAdapter {{
        private var requestId: String? = null
        private var nodeId: String? = null
        private var nodeStart: Int = 0
        private val traces = mutableListOf<CapabilityTrace>()

        fun beginNode(requestId: String, nodeId: String) {{
            check(this.nodeId == null) {{ "correlation node already active" }}
            this.requestId = requestId
            this.nodeId = nodeId
            nodeStart = traces.size
        }}

        fun endNode(): List<CapabilityTrace> {{
            check(nodeId != null) {{ "no active correlation node" }}
            val result = traces.subList(nodeStart, traces.size).toList()
            requestId = null
            nodeId = null
            return result
        }}

        fun allTraces(): List<CapabilityTrace> = traces.toList()

        override fun call(
            namespace: Int,
            action: Int,
            args: List<Any>,
        ): ChaXRuntime.CapabilityResult {{
            val currentRequest = requestId
                ?: error("capability call missing dataflow request context")
            val currentNode = nodeId
                ?: error("capability call missing dataflow node context")
            val delegate = inner
                ?: error("capability adapter unavailable")
            val result = delegate.call(namespace, action, args)
            traces += CapabilityTrace(
                requestId = currentRequest,
                nodeId = currentNode,
                callIndex = traces.size - nodeStart,
                namespace = namespace,
                action = action,
                args = args.toList(),
                resultCode = result.resultCode,
                confidence = result.confidence,
                delta = result.delta.toMap(),
                error = result.error,
            )
            return result
        }}
    }}

    private fun validateResultKind(kind: String, value: Any): Any =
        when (kind) {{
            "u64" -> {{
                val number = value as? BigInteger
                    ?: error("typed plan returned non-u64 result")
                require(number >= BigInteger.ZERO && number <= u64Max) {{
                    "typed plan returned non-u64 result"
                }}
                number
            }}
            "token" -> {{
                val token = value as? String
                    ?: error("typed plan returned non-token result")
                require(safeToken.matches(token)) {{
                    "typed plan returned non-token result"
                }}
                token
            }}
            "bool" -> {{
                val number = value as? BigInteger
                    ?: error("typed plan returned non-bool result")
                require(number == BigInteger.ZERO || number == BigInteger.ONE) {{
                    "typed plan returned non-bool result"
                }}
                number
            }}
            else -> error("unsupported typed plan result kind")
        }}

    fun execute(
        requestId: String,
        parentRequestId: String?,
        nodes: List<Node>,
        plans: Map<String, TypedPlanHandle>,
        capabilityAdapter: ChaXRuntime.CapabilityAdapter? = null,
    ): Result {{
        val structuralNodes = nodes.map {{ node ->
            ChaXDagRuntime.Node(
                nodeId = node.nodeId,
                planId = node.planId,
                args = emptyList(),
                dependencies = node.dependencies,
            )
        }}
        val order = ChaXDagRuntime.topologicalOrder(
            requestId,
            parentRequestId,
            structuralNodes,
        )
        val nodeMap = nodes.associateBy {{ it.nodeId }}
        val resolvedPlans = mutableMapOf<String, TypedPlanHandle>()
        val correlator = CorrelatingAdapter(capabilityAdapter)
        val runtimeAdapter: ChaXRuntime.CapabilityAdapter? =
            if (capabilityAdapter != null) correlator else null

        // Resolve and verify every plan/schema before first node execution.
        for (nodeId in order) {{
            val node = nodeMap.getValue(nodeId)
            val plan = plans[node.planId]
                ?: error("unknown PlanID " + node.planId)
            require(plan.planId == node.planId) {{ "PlanID resolver mismatch" }}
            require(plan.resultKind in supportedResultKinds) {{
                "unsupported typed plan result kind"
            }}
            if (plan.planId !in resolvedPlans) {{
                ChaXRuntime.validateInvocationSchema(
                    plan.packageBytes,
                    plan.argTypes,
                    runtimeAdapter,
                )
            }}
            resolvedPlans[nodeId] = plan
        }}

        // Validate all literal values and all result-reference type edges.
        for (nodeId in order) {{
            val node = nodeMap.getValue(nodeId)
            val plan = resolvedPlans.getValue(nodeId)
            require(node.args.size == plan.argTypes.size) {{
                "node " + nodeId + ": invocation arg_count mismatch"
            }}
            val dependencies = node.dependencies.toSet()

            for ((index, source) in node.args.withIndex()) {{
                val destinationKind = plan.argTypes[index]
                when (source) {{
                    is LiteralArg -> ChaXRuntime.validateInvocationArg(
                        destinationKind,
                        source.value,
                    )
                    is ResultArg -> {{
                        require(source.nodeId in nodeMap) {{
                            "node " + nodeId + ": unknown result reference " + source.nodeId
                        }}
                        require(source.nodeId in dependencies) {{
                            "node " + nodeId + ": result reference " +
                                source.nodeId + " is not a declared dependency"
                        }}
                        val sourcePlan = resolvedPlans.getValue(source.nodeId)
                        require(sourcePlan.resultKind == destinationKind) {{
                            "node " + nodeId + " arg[" + index +
                                "]: result kind " + sourcePlan.resultKind +
                                " does not match destination kind " + destinationKind
                        }}
                    }}
                }}
            }}
        }}

        val nodeResults = mutableListOf<NodeResult>()
        val resultByNode = mutableMapOf<String, Any>()

        for ((executionIndex, nodeId) in order.withIndex()) {{
            val node = nodeMap.getValue(nodeId)
            val plan = resolvedPlans.getValue(nodeId)
            val materialized = node.args.map {{ source ->
                when (source) {{
                    is LiteralArg -> source.value
                    is ResultArg -> resultByNode[source.nodeId]
                        ?: error("dependency result unavailable: " + source.nodeId)
                }}
            }}

            correlator.beginNode(requestId, nodeId)
            val rawValue = ChaXRuntime.invoke(
                plan.packageBytes,
                plan.argTypes,
                materialized,
                runtimeAdapter,
            )
            val value = validateResultKind(plan.resultKind, rawValue)
            val nodeTrace = correlator.endNode()
            nodeResults += NodeResult(
                requestId = requestId,
                nodeId = nodeId,
                planId = node.planId,
                executionIndex = executionIndex,
                returnValue = value,
                capabilityTrace = nodeTrace,
            )
            resultByNode[nodeId] = value
        }}

        return Result(
            requestId = requestId,
            parentRequestId = parentRequestId,
            executionOrder = order,
            nodeResults = nodeResults.toList(),
            capabilityTrace = correlator.allTraces(),
        )
    }}

    fun executeCooperative(
        requestId: String,
        parentRequestId: String?,
        nodes: List<Node>,
        plans: Map<String, TypedPlanHandle>,
        cancellation: CancellationControl,
        capabilityAdapter: ChaXRuntime.CapabilityAdapter? = null,
        nodeStartCallback: ((String) -> Unit)? = null,
        nodeEndCallback: ((String) -> Unit)? = null,
    ): CooperativeResult {{
        val structuralNodes = nodes.map {{ node ->
            ChaXDagRuntime.Node(
                nodeId = node.nodeId,
                planId = node.planId,
                args = emptyList(),
                dependencies = node.dependencies,
            )
        }}
        val order = ChaXDagRuntime.topologicalOrder(
            requestId,
            parentRequestId,
            structuralNodes,
        )
        val nodeMap = nodes.associateBy {{ it.nodeId }}
        val resolvedPlans = mutableMapOf<String, TypedPlanHandle>()
        val correlator = CorrelatingAdapter(capabilityAdapter)
        val runtimeAdapter: ChaXRuntime.CapabilityAdapter? =
            if (capabilityAdapter != null) correlator else null

        // Full preflight before the first cancellation-sensitive execution step.
        for (nodeId in order) {{
            val node = nodeMap.getValue(nodeId)
            val plan = plans[node.planId]
                ?: error("unknown PlanID " + node.planId)
            require(plan.planId == node.planId) {{ "PlanID resolver mismatch" }}
            require(plan.resultKind in supportedResultKinds) {{
                "unsupported typed plan result kind"
            }}
            if (plan.planId !in resolvedPlans) {{
                ChaXRuntime.validateInvocationSchema(
                    plan.packageBytes,
                    plan.argTypes,
                    runtimeAdapter,
                )
            }}
            resolvedPlans[nodeId] = plan
        }}

        for (nodeId in order) {{
            val node = nodeMap.getValue(nodeId)
            val plan = resolvedPlans.getValue(nodeId)
            require(node.args.size == plan.argTypes.size) {{
                "node " + nodeId + ": invocation arg_count mismatch"
            }}
            val dependencies = node.dependencies.toSet()
            for ((index, source) in node.args.withIndex()) {{
                val destinationKind = plan.argTypes[index]
                when (source) {{
                    is LiteralArg -> ChaXRuntime.validateInvocationArg(
                        destinationKind,
                        source.value,
                    )
                    is ResultArg -> {{
                        require(source.nodeId in nodeMap) {{
                            "node " + nodeId + ": unknown result reference " + source.nodeId
                        }}
                        require(source.nodeId in dependencies) {{
                            "node " + nodeId + ": result reference " +
                                source.nodeId + " is not a declared dependency"
                        }}
                        val sourcePlan = resolvedPlans.getValue(source.nodeId)
                        require(sourcePlan.resultKind == destinationKind) {{
                            "node " + nodeId + " arg[" + index +
                                "]: result kind " + sourcePlan.resultKind +
                                " does not match destination kind " + destinationKind
                        }}
                    }}
                }}
            }}
        }}

        val nodeResults = mutableListOf<NodeResult>()
        val resultByNode = mutableMapOf<String, Any>()

        fun cancellationResult(
            nodeId: String?,
            checkpointId: BigInteger?,
            stage: String,
        ): CooperativeResult {{
            val completed = nodeResults.map {{ it.nodeId }}
            return CooperativeResult(
                requestId = requestId,
                parentRequestId = parentRequestId,
                plannedOrder = order,
                completedOrder = completed,
                nodeResults = nodeResults.toList(),
                capabilityTrace = correlator.allTraces(),
                cancellation = CancellationStatus(
                    cancellationId = cancellation.cancellationId,
                    requestId = requestId,
                    nodeId = nodeId,
                    checkpointId = checkpointId,
                    stage = stage,
                    reason = cancellation.reason(),
                    completedNodes = completed,
                ),
            )
        }}

        for ((executionIndex, nodeId) in order.withIndex()) {{
            if (cancellation.isCancelled()) {{
                return cancellationResult(
                    nodeId = nodeId,
                    checkpointId = null,
                    stage = "before_node",
                )
            }}

            val node = nodeMap.getValue(nodeId)
            val plan = resolvedPlans.getValue(nodeId)
            val materialized = node.args.map {{ source ->
                when (source) {{
                    is LiteralArg -> source.value
                    is ResultArg -> resultByNode[source.nodeId]
                        ?: error("dependency result unavailable: " + source.nodeId)
                }}
            }}

            nodeStartCallback?.invoke(nodeId)
            correlator.beginNode(requestId, nodeId)
            val rawValue = try {{
                ChaXRuntime.invoke(
                    plan.packageBytes,
                    plan.argTypes,
                    materialized,
                    runtimeAdapter,
                    checkpointCallback = {{ checkpointId ->
                        if (cancellation.isCancelled()) {{
                            throw CheckpointCancelled(checkpointId)
                        }}
                    }},
                )
            }} catch (cancelled: CheckpointCancelled) {{
                correlator.endNode()
                nodeEndCallback?.invoke(nodeId)
                return cancellationResult(
                    nodeId = nodeId,
                    checkpointId = cancelled.checkpointId,
                    stage = "checkpoint",
                )
            }} catch (error: Throwable) {{
                try {{
                    correlator.endNode()
                }} catch (_: Throwable) {{
                    // Preserve original execution failure.
                }}
                try {{
                    nodeEndCallback?.invoke(nodeId)
                }} catch (_: Throwable) {{
                    // Preserve original execution failure.
                }}
                throw error
            }}

            val value = validateResultKind(plan.resultKind, rawValue)
            val nodeTrace = correlator.endNode()
            nodeEndCallback?.invoke(nodeId)
            nodeResults += NodeResult(
                requestId = requestId,
                nodeId = nodeId,
                planId = node.planId,
                executionIndex = executionIndex,
                returnValue = value,
                capabilityTrace = nodeTrace,
            )
            resultByNode[nodeId] = value
        }}

        return CooperativeResult(
            requestId = requestId,
            parentRequestId = parentRequestId,
            plannedOrder = order,
            completedOrder = nodeResults.map {{ it.nodeId }},
            nodeResults = nodeResults.toList(),
            capabilityTrace = correlator.allTraces(),
            cancellation = null,
        )
    }}
}}
'''
