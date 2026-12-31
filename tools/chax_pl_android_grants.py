from __future__ import annotations


def android_grant_runtime_source(namespace: str) -> str:
    return f'''package {namespace}

internal object ChaXGrantRuntime {{
    data class GrantedResult(
        val execution: ChaXDataflowRuntime.CooperativeResult,
        val requiredByNode: Map<String, Set<ChaXRuntime.CapabilityKey>>,
        val grantedByNode: Map<String, Set<ChaXRuntime.CapabilityKey>>,
    ) {{
        val cancelled: Boolean
            get() = execution.cancelled
    }}

    class GrantEnforcingAdapter(
        private val inner: ChaXRuntime.CapabilityAdapter?,
        private val nodeGrants: Map<String, Set<ChaXRuntime.CapabilityKey>>,
        private val globalReadCapabilities: Set<ChaXRuntime.CapabilityKey>,
    ) : ChaXRuntime.CapabilityAdapter {{
        private var nodeId: String? = null

        fun beginNode(nodeId: String) {{
            check(this.nodeId == null) {{ "grant node already active" }}
            require(nodeId in nodeGrants) {{
                "missing runtime grant for node " + nodeId
            }}
            this.nodeId = nodeId
        }}

        fun endNode(nodeId: String) {{
            check(this.nodeId == nodeId) {{ "grant node context mismatch" }}
            this.nodeId = null
        }}

        override fun call(
            namespace: Int,
            action: Int,
            args: List<Any>,
        ): ChaXRuntime.CapabilityResult {{
            val currentNode = nodeId
                ?: error("capability call missing grant node context")
            val key = ChaXRuntime.CapabilityKey(namespace, action)
            require(key in globalReadCapabilities) {{
                "runtime capability grant rejected non-read or unknown " +
                    "%02X:%02X".format(namespace, action)
            }}
            val grant = nodeGrants.getValue(currentNode)
            require(key in grant) {{
                "runtime capability grant rejected " +
                    "%02X:%02X".format(namespace, action) +
                    " for node " + currentNode
            }}
            val delegate = inner
                ?: error("capability adapter unavailable")
            return delegate.call(namespace, action, args)
        }}
    }}

    fun executeCooperative(
        requestId: String,
        parentRequestId: String?,
        nodes: List<ChaXDataflowRuntime.Node>,
        plans: Map<String, ChaXDataflowRuntime.TypedPlanHandle>,
        nodeGrants: Map<String, Set<ChaXRuntime.CapabilityKey>>,
        cancellation: ChaXDataflowRuntime.CancellationControl,
        capabilityAdapter: ChaXRuntime.CapabilityAdapter? = null,
    ): GrantedResult {{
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

        val unknownGrantNodes = nodeGrants.keys - nodeMap.keys
        require(unknownGrantNodes.isEmpty()) {{
            "grant supplied for unknown node " + unknownGrantNodes.sorted().first()
        }}
        val missingGrantNodes = nodeMap.keys - nodeGrants.keys
        require(missingGrantNodes.isEmpty()) {{
            "missing capability grant for node " + missingGrantNodes.sorted().first()
        }}

        val globalReads = ChaXRuntime.registeredReadCapabilities()
        val requiredByPlan = mutableMapOf<String, Set<ChaXRuntime.CapabilityKey>>()
        val requiredByNode = linkedMapOf<String, Set<ChaXRuntime.CapabilityKey>>()
        val normalizedGrants = linkedMapOf<String, Set<ChaXRuntime.CapabilityKey>>()

        for (nodeId in order) {{
            val node = nodeMap.getValue(nodeId)
            val plan = plans[node.planId]
                ?: error("unknown PlanID " + node.planId)
            require(plan.planId == node.planId) {{ "PlanID resolver mismatch" }}
            val grant = nodeGrants.getValue(nodeId).toSet()
            require(grant.all {{ it in globalReads }}) {{
                val invalid = grant.first {{ it !in globalReads }}
                "node " + nodeId +
                    ": grant contains non-read or unknown capability " +
                    "%02X:%02X".format(invalid.namespace, invalid.action)
            }}

            val required = requiredByPlan.getOrPut(plan.planId) {{
                ChaXRuntime.requiredReadCapabilities(plan.packageBytes)
            }}
            if (required.isEmpty()) {{
                require(grant.isEmpty()) {{
                    "node " + nodeId + ": pure node requires empty grant"
                }}
            }} else {{
                require(grant.containsAll(required)) {{
                    val missing = required.first {{ it !in grant }}
                    "node " + nodeId +
                        ": grant missing required capability " +
                        "%02X:%02X".format(missing.namespace, missing.action)
                }}
            }}
            requiredByNode[nodeId] = required
            normalizedGrants[nodeId] = grant
        }}

        val grantAdapter = GrantEnforcingAdapter(
            capabilityAdapter,
            normalizedGrants,
            globalReads,
        )

        val execution = ChaXDataflowRuntime.executeCooperative(
            requestId = requestId,
            parentRequestId = parentRequestId,
            nodes = nodes,
            plans = plans,
            cancellation = cancellation,
            capabilityAdapter = grantAdapter,
            nodeStartCallback = {{ nodeId ->
                grantAdapter.beginNode(nodeId)
            }},
            nodeEndCallback = {{ nodeId ->
                grantAdapter.endNode(nodeId)
            }},
        )

        return GrantedResult(
            execution = execution,
            requiredByNode = requiredByNode.toMap(),
            grantedByNode = normalizedGrants.toMap(),
        )
    }}
}}
'''
