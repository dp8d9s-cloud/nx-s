from __future__ import annotations

import json

from chax_pl_capabilities import SAFE_TOKEN_PATTERN


def android_dag_runtime_source(namespace: str) -> str:
    safe_token = json.dumps(SAFE_TOKEN_PATTERN)
    return f'''package {namespace}

import java.util.PriorityQueue

internal object ChaXDagRuntime {{
    private val safeToken = Regex({safe_token})
    private val planIdPattern = Regex("^[0-9a-f]{{64}}$")
    private const val MAX_NODES = 128

    data class PlanHandle(
        val planId: String,
        val packageBytes: ByteArray,
        val argTypes: List<String>,
    )

    data class Node(
        val nodeId: String,
        val planId: String,
        val args: List<Any>,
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
                ?: error("capability call missing DAG request context")
            val currentNode = nodeId
                ?: error("capability call missing DAG node context")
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

    private fun validateToken(value: String, role: String) {{
        require(safeToken.matches(value)) {{ role + " must be SAFE_TOKEN" }}
    }}

    private fun validateStructure(
        requestId: String,
        parentRequestId: String?,
        nodes: List<Node>,
    ): Map<String, Node> {{
        validateToken(requestId, "request_id")
        if (parentRequestId != null) {{
            validateToken(parentRequestId, "parent_request_id")
        }}
        require(nodes.size in 1..MAX_NODES) {{ "DAG requires 1..128 nodes" }}

        val nodeMap = linkedMapOf<String, Node>()
        for (node in nodes) {{
            validateToken(node.nodeId, "node_id")
            require(planIdPattern.matches(node.planId)) {{
                "plan_id must be lowercase SHA-256 hex"
            }}
            require(node.nodeId !in nodeMap) {{
                "duplicate node_id " + node.nodeId
            }}

            val seen = mutableSetOf<String>()
            for (dependency in node.dependencies) {{
                validateToken(dependency, "dependency")
                require(dependency != node.nodeId) {{
                    "node cannot depend on itself"
                }}
                require(seen.add(dependency)) {{
                    "duplicate dependency " + dependency
                }}
            }}
            nodeMap[node.nodeId] = node
        }}

        for (node in nodes) {{
            for (dependency in node.dependencies) {{
                require(dependency in nodeMap) {{
                    "unknown dependency " + dependency
                }}
            }}
        }}
        return nodeMap
    }}

    fun topologicalOrder(
        requestId: String,
        parentRequestId: String?,
        nodes: List<Node>,
    ): List<String> {{
        val nodeMap = validateStructure(requestId, parentRequestId, nodes)
        val indegree = nodeMap.mapValues {{ (_, node) ->
            node.dependencies.size
        }}.toMutableMap()
        val dependents = nodeMap.keys.associateWith {{
            mutableListOf<String>()
        }}

        for (node in nodeMap.values) {{
            for (dependency in node.dependencies) {{
                dependents.getValue(dependency).add(node.nodeId)
            }}
        }}

        val ready = PriorityQueue<String>()
        for ((nodeId, degree) in indegree) {{
            if (degree == 0) ready.add(nodeId)
        }}
        val order = mutableListOf<String>()

        while (ready.isNotEmpty()) {{
            val nodeId = ready.remove()
            order += nodeId
            for (dependent in dependents.getValue(nodeId).sorted()) {{
                val next = indegree.getValue(dependent) - 1
                indegree[dependent] = next
                if (next == 0) ready.add(dependent)
            }}
        }}

        require(order.size == nodeMap.size) {{ "dependency cycle detected" }}
        return order
    }}

    fun execute(
        requestId: String,
        parentRequestId: String?,
        nodes: List<Node>,
        plans: Map<String, PlanHandle>,
        capabilityAdapter: ChaXRuntime.CapabilityAdapter? = null,
    ): Result {{
        val nodeMap = validateStructure(requestId, parentRequestId, nodes)
        val order = topologicalOrder(requestId, parentRequestId, nodes)
        val correlator = CorrelatingAdapter(capabilityAdapter)

        // Preflight every node before the first instruction/capability call.
        for (nodeId in order) {{
            val node = nodeMap.getValue(nodeId)
            val plan = plans[node.planId]
                ?: error("unknown PlanID " + node.planId)
            require(plan.planId == node.planId) {{ "PlanID resolver mismatch" }}
            ChaXRuntime.validateInvocation(
                plan.packageBytes,
                plan.argTypes,
                node.args,
                correlator,
            )
        }}

        val results = mutableListOf<NodeResult>()
        for ((executionIndex, nodeId) in order.withIndex()) {{
            val node = nodeMap.getValue(nodeId)
            val plan = plans.getValue(node.planId)
            correlator.beginNode(requestId, nodeId)
            val value = ChaXRuntime.invoke(
                plan.packageBytes,
                plan.argTypes,
                node.args,
                correlator,
            )
            val nodeTrace = correlator.endNode()
            results += NodeResult(
                requestId = requestId,
                nodeId = nodeId,
                planId = node.planId,
                executionIndex = executionIndex,
                returnValue = value,
                capabilityTrace = nodeTrace,
            )
        }}

        return Result(
            requestId = requestId,
            parentRequestId = parentRequestId,
            executionOrder = order,
            nodeResults = results.toList(),
            capabilityTrace = correlator.allTraces(),
        )
    }}
}}
'''
