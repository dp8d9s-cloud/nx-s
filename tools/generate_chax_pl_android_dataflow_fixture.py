from __future__ import annotations

import argparse
import os
from pathlib import Path

from chax_pl_android_backend import (
    AndroidAppIR,
    generate_android_project,
    write_android_project,
)
from chax_pl_android_dag import android_dag_runtime_source
from chax_pl_android_dataflow import android_dataflow_runtime_source
from chax_pl_dataflow import compile_typed_invocation_plan
from chax_pl_hir_arith import ArithHIR
from chax_pl_hir_expr import CompareHIR
from chax_pl_hir_invoke import (
    NamedParameterHIR,
    ParameterizedProgramHIR,
)
from generate_chax_pl_android_fixture import build_fixture_package
from generate_chax_pl_android_invocation_fixture import (
    build_parameterized_program,
)


HERE = Path(__file__).resolve().parent
REGISTRY = HERE.parent / "spec" / "chax_v3_registry.json"


def add_program() -> ParameterizedProgramHIR:
    return ParameterizedProgramHIR(
        parameters=(
            NamedParameterHIR("base", "u64"),
            NamedParameterHIR("bias", "u64"),
        ),
        reads=(),
        literals=(),
        expressions=(
            ArithHIR("sum", "add", "base", right_name="bias"),
            CompareHIR("ok", "sum", "eq", right_name="sum"),
        ),
        condition_name="ok",
        then_name="sum",
        else_name="sum",
    )


def token_program() -> ParameterizedProgramHIR:
    return ParameterizedProgramHIR(
        parameters=(NamedParameterHIR("tok", "token"),),
        reads=(),
        literals=(),
        expressions=(
            CompareHIR("ok", "tok", "eq", right_name="tok"),
        ),
        condition_name="ok",
        then_name="tok",
        else_name="tok",
    )


def build_typed_plans():
    battery = compile_typed_invocation_plan(
        build_parameterized_program(),
        registry_path=REGISTRY,
    )
    add = compile_typed_invocation_plan(
        add_program(),
        registry_path=REGISTRY,
    )
    token = compile_typed_invocation_plan(
        token_program(),
        registry_path=REGISTRY,
    )
    return battery, add, token


def _adapter_source(namespace: str) -> str:
    return f'''package {namespace}

import android.content.Context
import android.os.BatteryManager

internal class DataflowBatteryAdapter(context: Context) : ChaXRuntime.CapabilityAdapter {{
    private val batteryManager = context.getSystemService(BatteryManager::class.java)
    var calls: Int = 0
        private set

    override fun call(
        namespace: Int,
        action: Int,
        args: List<Any>,
    ): ChaXRuntime.CapabilityResult {{
        require(namespace == 0x01 && action == 0x16) {{ "adapter only supports Action16" }}
        require(args.isEmpty()) {{ "Action16 takes no args" }}
        calls++
        val level = batteryManager.getIntProperty(BatteryManager.BATTERY_PROPERTY_CAPACITY)
        return if (level in 0..100) {{
            ChaXRuntime.CapabilityResult(
                namespace = namespace,
                action = action,
                resultCode = 0,
                delta = mapOf("bat" to level.toString()),
                confidence = 255,
            )
        }} else {{
            ChaXRuntime.CapabilityResult(
                namespace = namespace,
                action = action,
                resultCode = 1,
                delta = emptyMap(),
                confidence = 0,
                error = "battery unavailable",
            )
        }}
    }}
}}
'''

def _main_source(
    namespace: str,
    battery_plan_id: str,
    add_plan_id: str,
    token_plan_id: str,
) -> str:
    return f'''package {namespace}

import android.os.Bundle
import android.util.Log
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.padding
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.Modifier
import androidx.compose.ui.unit.dp
import java.math.BigInteger

class MainActivity : ComponentActivity() {{
    override fun onCreate(savedInstanceState: Bundle?) {{
        super.onCreate(savedInstanceState)
        val lines = mutableListOf<String>()
        var passed = 0

        val batteryPlanId = "{battery_plan_id}"
        val addPlanId = "{add_plan_id}"
        val tokenPlanId = "{token_plan_id}"

        val plans = mapOf(
            batteryPlanId to ChaXDataflowRuntime.TypedPlanHandle(
                planId = batteryPlanId,
                packageBytes = assets.open("battery_plan.cxp").use {{ it.readBytes() }},
                argTypes = listOf("u64", "u64"),
                resultKind = "u64",
            ),
            addPlanId to ChaXDataflowRuntime.TypedPlanHandle(
                planId = addPlanId,
                packageBytes = assets.open("add_plan.cxp").use {{ it.readBytes() }},
                argTypes = listOf("u64", "u64"),
                resultKind = "u64",
            ),
            tokenPlanId to ChaXDataflowRuntime.TypedPlanHandle(
                planId = tokenPlanId,
                packageBytes = assets.open("token_plan.cxp").use {{ it.readBytes() }},
                argTypes = listOf("token"),
                resultKind = "token",
            ),
        )

        val adapter = DataflowBatteryAdapter(this)
        val positiveNodes = listOf(
            ChaXDataflowRuntime.Node(
                nodeId = "c",
                planId = addPlanId,
                args = listOf(
                    ChaXDataflowRuntime.ResultArg("b"),
                    ChaXDataflowRuntime.LiteralArg(BigInteger.ONE),
                ),
                dependencies = listOf("b"),
            ),
            ChaXDataflowRuntime.Node(
                nodeId = "b",
                planId = addPlanId,
                args = listOf(
                    ChaXDataflowRuntime.ResultArg("a"),
                    ChaXDataflowRuntime.LiteralArg(BigInteger.valueOf(2L)),
                ),
                dependencies = listOf("a"),
            ),
            ChaXDataflowRuntime.Node(
                nodeId = "a",
                planId = batteryPlanId,
                args = listOf(
                    ChaXDataflowRuntime.LiteralArg(BigInteger.valueOf(200L)),
                    ChaXDataflowRuntime.LiteralArg(BigInteger.ZERO),
                ),
            ),
        )

        val result = ChaXDataflowRuntime.execute(
            requestId = "REQ-V10",
            parentRequestId = "ROOT-V10",
            nodes = positiveNodes,
            plans = plans,
            capabilityAdapter = adapter,
        )

        val byId = result.nodeResults.associateBy {{ it.nodeId }}
        val trace = result.capabilityTrace.singleOrNull()
        val source = trace?.delta?.get("bat")?.toIntOrNull()
        val valueA = byId["a"]?.returnValue as? BigInteger
        val valueB = byId["b"]?.returnValue as? BigInteger
        val valueC = byId["c"]?.returnValue as? BigInteger

        val flowLine = if (
            result.executionOrder == listOf("a", "b", "c") &&
            source != null &&
            valueA == BigInteger.valueOf(source.toLong()) &&
            valueB == BigInteger.valueOf(source.toLong() + 2L) &&
            valueC == BigInteger.valueOf(source.toLong() + 3L) &&
            adapter.calls == 1
        ) {{
            passed++
            "V10_FLOW=PASS;source=" + source +
                ";a=" + valueA + ";b=" + valueB + ";c=" + valueC +
                ";calls16=1"
        }} else {{
            "V10_FLOW=FAIL;source=" + source +
                ";a=" + valueA + ";b=" + valueB + ";c=" + valueC +
                ";calls16=" + adapter.calls
        }}
        Log.i("ChaXV10", flowLine)
        lines += flowLine

        val correlated = (
            result.requestId == "REQ-V10" &&
            result.parentRequestId == "ROOT-V10" &&
            result.nodeResults.map {{ it.nodeId }} == listOf("a", "b", "c") &&
            result.nodeResults.map {{ it.executionIndex }} == listOf(0, 1, 2) &&
            result.nodeResults.map {{ it.requestId }} == listOf(
                "REQ-V10", "REQ-V10", "REQ-V10"
            ) &&
            result.capabilityTrace.size == 1 &&
            result.capabilityTrace[0].requestId == "REQ-V10" &&
            result.capabilityTrace[0].nodeId == "a" &&
            result.capabilityTrace[0].callIndex == 0
        )
        val corrLine = if (correlated) {{
            passed++
            "V10_CORR=PASS;traceNode=a;results=a,b,c"
        }} else {{
            "V10_CORR=FAIL;trace=" + result.capabilityTrace +
                ";results=" + result.nodeResults.map {{ it.nodeId }}
        }}
        Log.i("ChaXV10", corrLine)
        lines += corrLine

        val callsBeforeType = adapter.calls
        val typeMismatch = runCatching {{
            ChaXDataflowRuntime.execute(
                requestId = "REQ-V10-TYPE",
                parentRequestId = null,
                nodes = listOf(
                    ChaXDataflowRuntime.Node(
                        nodeId = "t",
                        planId = tokenPlanId,
                        args = listOf(
                            ChaXDataflowRuntime.LiteralArg("ON"),
                        ),
                    ),
                    ChaXDataflowRuntime.Node(
                        nodeId = "u",
                        planId = addPlanId,
                        args = listOf(
                            ChaXDataflowRuntime.ResultArg("t"),
                            ChaXDataflowRuntime.LiteralArg(BigInteger.ONE),
                        ),
                        dependencies = listOf("t"),
                    ),
                ),
                plans = plans,
                capabilityAdapter = adapter,
            )
        }}
        val typeMessage = typeMismatch.exceptionOrNull()?.message ?: ""
        val typeLine = if (
            typeMismatch.isFailure &&
            typeMessage.contains(
                "result kind token does not match destination kind u64"
            ) &&
            adapter.calls == callsBeforeType
        ) {{
            passed++
            "V10_TYPE=PASS;calls16=" + adapter.calls +
                ";error=" + typeMessage
        }} else {{
            "V10_TYPE=FAIL;calls16=" + adapter.calls +
                ";error=" + typeMessage
        }}
        Log.i("ChaXV10", typeLine)
        lines += typeLine

        val callsBeforeRef = adapter.calls
        val badReference = runCatching {{
            ChaXDataflowRuntime.execute(
                requestId = "REQ-V10-REF",
                parentRequestId = null,
                nodes = listOf(
                    ChaXDataflowRuntime.Node(
                        nodeId = "a",
                        planId = batteryPlanId,
                        args = listOf(
                            ChaXDataflowRuntime.LiteralArg(
                                BigInteger.valueOf(200L)
                            ),
                            ChaXDataflowRuntime.LiteralArg(BigInteger.ZERO),
                        ),
                    ),
                    ChaXDataflowRuntime.Node(
                        nodeId = "b",
                        planId = addPlanId,
                        args = listOf(
                            ChaXDataflowRuntime.ResultArg("a"),
                            ChaXDataflowRuntime.LiteralArg(BigInteger.ONE),
                        ),
                        dependencies = emptyList(),
                    ),
                ),
                plans = plans,
                capabilityAdapter = adapter,
            )
        }}
        val refMessage = badReference.exceptionOrNull()?.message ?: ""
        val refLine = if (
            badReference.isFailure &&
            refMessage.contains("is not a declared dependency") &&
            adapter.calls == callsBeforeRef
        ) {{
            passed++
            "V10_REF=PASS;calls16=" + adapter.calls +
                ";error=" + refMessage
        }} else {{
            "V10_REF=FAIL;calls16=" + adapter.calls +
                ";error=" + refMessage
        }}
        Log.i("ChaXV10", refLine)
        lines += refLine

        val summary = "V10_SUMMARY=" + passed + "/4"
        Log.i("ChaXV10", summary)
        lines += summary
        setContent {{ DataflowScreen(lines) }}
    }}
}}

@Composable
private fun DataflowScreen(lines: List<String>) {{
    MaterialTheme {{
        Surface(modifier = Modifier.fillMaxSize()) {{
            Column(modifier = Modifier.padding(24.dp)) {{
                Text("CHA-X Higher IR v1.0")
                for (line in lines) Text(line)
            }}
        }}
    }}
}}
'''

def build_project_files() -> dict[str, str | bytes]:
    battery, add, token = build_typed_plans()
    base = build_fixture_package()
    app = AndroidAppIR(
        application_id="com.kenta.chax.dataflow",
        namespace="com.kenta.chax.dataflow",
        app_name_constant_id=1,
        screen_title_constant_id=2,
    )
    files = generate_android_project(base, app)
    root = "app/src/main/java/com/kenta/chax/dataflow"
    files[f"{root}/MainActivity.kt"] = _main_source(
        app.namespace,
        battery.plan_id,
        add.plan_id,
        token.plan_id,
    )
    files[f"{root}/DataflowBatteryAdapter.kt"] = _adapter_source(
        app.namespace
    )
    files[f"{root}/ChaXDagRuntime.kt"] = android_dag_runtime_source(
        app.namespace
    )
    files[f"{root}/ChaXDataflowRuntime.kt"] = android_dataflow_runtime_source(
        app.namespace
    )
    files.pop("app/src/main/assets/program.cxp", None)
    files["app/src/main/assets/battery_plan.cxp"] = battery.package
    files["app/src/main/assets/add_plan.cxp"] = add.package
    files["app/src/main/assets/token_plan.cxp"] = token.package
    return files


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("output", type=Path)
    parser.add_argument("--sdk-dir", type=Path, default=None)
    args = parser.parse_args()

    files = build_project_files()
    write_android_project(args.output, files)

    sdk_dir = args.sdk_dir
    if sdk_dir is None:
        for env_name in ("ANDROID_HOME", "ANDROID_SDK_ROOT"):
            value = os.environ.get(env_name)
            if value:
                sdk_dir = Path(value)
                break
    if sdk_dir is None and os.environ.get("LOCALAPPDATA"):
        candidate = Path(os.environ["LOCALAPPDATA"]) / "Android" / "Sdk"
        if candidate.is_dir():
            sdk_dir = candidate
    if sdk_dir is not None and sdk_dir.is_dir():
        (args.output / "local.properties").write_text(
            f"sdk.dir={sdk_dir.as_posix()}\n",
            encoding="utf-8",
            newline="\n",
        )

    battery, add, token = build_typed_plans()
    print(f"battery_plan_id={battery.plan_id}")
    print(f"battery_plan_bytes={len(battery.package)}")
    print(f"add_plan_id={add.plan_id}")
    print(f"add_plan_bytes={len(add.package)}")
    print(f"token_plan_id={token.plan_id}")
    print(f"token_plan_bytes={len(token.package)}")
    print(f"output={args.output}")


if __name__ == "__main__":
    main()
