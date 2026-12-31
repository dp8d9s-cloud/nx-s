from __future__ import annotations

import argparse
import os
from pathlib import Path

from chax_pl_android_backend import AndroidAppIR, generate_android_project, write_android_project
from chax_pl_hir import NamedReadHIR, VerifiedReadHIR
from chax_pl_hir_arith import ArithHIR
from chax_pl_hir_expr import CompareHIR
from chax_pl_hir_invoke import NamedParameterHIR, ParameterizedProgramHIR
from chax_pl_invocation import canonical_invocation_schema_bytes
from chax_pl_invocation_plan import compile_invocation_plan
from chax_pl_plan_cache import compatibility_bytes
from generate_chax_pl_android_fixture import build_fixture_package


HERE = Path(__file__).resolve().parent
REGISTRY = HERE.parent / "spec" / "chax_v3_registry.json"


def build_parameterized_program() -> ParameterizedProgramHIR:
    battery = NamedReadHIR(
        "battery",
        VerifiedReadHIR(
            namespace=0x01,
            action=0x16,
            delta_key="bat",
            value_kind="u64",
            predicate="none",
            failure_trap_code=0xC101,
        ),
    )
    return ParameterizedProgramHIR(
        parameters=(
            NamedParameterHIR("limit", "u64"),
            NamedParameterHIR("bias", "u64"),
        ),
        reads=(battery,),
        literals=(),
        expressions=(
            ArithHIR("adjusted", "add", "battery", right_name="bias"),
            CompareHIR("under", "adjusted", "lt", right_name="limit"),
        ),
        condition_name="under",
        then_name="adjusted",
        else_name="battery",
    )


def build_invocation_plan():
    return compile_invocation_plan(
        build_parameterized_program(),
        registry_path=REGISTRY,
    )


def _adapter_source(namespace: str) -> str:
    return f'''package {namespace}

import android.content.Context
import android.os.BatteryManager

internal class InvokeAdapter(context: Context) : ChaXRuntime.CapabilityAdapter {{
    private val batteryManager = context.getSystemService(BatteryManager::class.java)
    var calls: Int = 0
        private set
    val sources = mutableListOf<Int>()

    override fun call(namespace: Int, action: Int, args: List<Any>): ChaXRuntime.CapabilityResult {{
        require(namespace == 0x01 && action == 0x16) {{ "adapter only supports Action16" }}
        require(args.isEmpty()) {{ "Action16 takes no args" }}
        calls++
        val level = batteryManager.getIntProperty(BatteryManager.BATTERY_PROPERTY_CAPACITY)
        sources += level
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

def _main_source(namespace: str) -> str:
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
import java.security.MessageDigest

private fun ByteArray.hex(): String = joinToString("") {{ "%02x".format(it) }}

private fun computePlanId(
    compatibility: ByteArray,
    schema: ByteArray,
    packageBytes: ByteArray,
): String {{
    val digest = MessageDigest.getInstance("SHA-256")
    digest.update("CHAX-INVOKE-PLAN-v0.8".toByteArray(Charsets.UTF_8))
    digest.update(byteArrayOf(0))
    digest.update(compatibility)
    digest.update(byteArrayOf(0))
    digest.update(schema)
    digest.update(byteArrayOf(0))
    digest.update(packageBytes)
    return digest.digest().hex()
}}

class MainActivity : ComponentActivity() {{
    override fun onCreate(savedInstanceState: Bundle?) {{
        super.onCreate(savedInstanceState)
        val lines = mutableListOf<String>()
        var passed = 0

        val packageBytes = assets.open("invocation_plan.cxp").use {{ it.readBytes() }}
        val compatibility = assets.open("compatibility.json").use {{ it.readBytes() }}
        val schemaBytes = assets.open("invocation_schema.json").use {{ it.readBytes() }}
        val expectedPlanId = assets.open("plan_id.txt")
            .bufferedReader().use {{ it.readText().trim() }}
        val computedPlanId = computePlanId(
            compatibility,
            schemaBytes,
            packageBytes,
        )

        val idLine = if (computedPlanId == expectedPlanId) {{
            passed++
            "V08_ID=PASS;plan=" + expectedPlanId
        }} else {{
            "V08_ID=FAIL;expected=" + expectedPlanId + ";computed=" + computedPlanId
        }}
        Log.i("ChaXV08", idLine)
        lines += idLine

        val adapter = InvokeAdapter(this)
        val argTypes = listOf("u64", "u64")

        val first = runCatching {{
            ChaXRuntime.invoke(
                packageBytes,
                argTypes,
                listOf(BigInteger.valueOf(200L), BigInteger.ONE),
                adapter,
            ) as? BigInteger ?: error("first invocation result is not U64")
        }}
        val source1 = adapter.sources.getOrNull(0)
        val expected1 = source1?.let {{ BigInteger.valueOf(it.toLong() + 1L) }}
        val firstLine = if (
            first.isSuccess &&
            expected1 != null &&
            first.getOrNull() == expected1 &&
            adapter.calls == 1
        ) {{
            passed++
            "V08_ARGS1=PASS;source=" + source1 +
                ";result=" + first.getOrNull() + ";calls16=1"
        }} else {{
            "V08_ARGS1=FAIL;source=" + source1 +
                ";result=" + first.getOrNull() + ";calls16=" + adapter.calls +
                ";error=" + first.exceptionOrNull()?.message
        }}
        Log.i("ChaXV08", firstLine)
        lines += firstLine

        val second = runCatching {{
            ChaXRuntime.invoke(
                packageBytes,
                argTypes,
                listOf(BigInteger.ZERO, BigInteger.ONE),
                adapter,
            ) as? BigInteger ?: error("second invocation result is not U64")
        }}
        val source2 = adapter.sources.getOrNull(1)
        val expected2 = source2?.let {{ BigInteger.valueOf(it.toLong()) }}
        val secondLine = if (
            second.isSuccess &&
            expected2 != null &&
            second.getOrNull() == expected2 &&
            adapter.calls == 2
        ) {{
            passed++
            "V08_ARGS2=PASS;source=" + source2 +
                ";result=" + second.getOrNull() + ";calls16=2"
        }} else {{
            "V08_ARGS2=FAIL;source=" + source2 +
                ";result=" + second.getOrNull() + ";calls16=" + adapter.calls +
                ";error=" + second.exceptionOrNull()?.message
        }}
        Log.i("ChaXV08", secondLine)
        lines += secondLine

        val callsBeforeInvalid = adapter.calls
        val invalid = runCatching {{
            ChaXRuntime.invoke(
                packageBytes,
                argTypes,
                listOf("bad", BigInteger.ONE),
                adapter,
            )
        }}
        val invalidMessage = invalid.exceptionOrNull()?.message ?: ""
        val invalidLine = if (
            invalid.isFailure &&
            invalidMessage.contains("invocation arg must be u64") &&
            adapter.calls == callsBeforeInvalid
        ) {{
            passed++
            "V08_INVALID=PASS;calls16=" + adapter.calls +
                ";error=" + invalidMessage
        }} else {{
            "V08_INVALID=FAIL;calls16=" + adapter.calls +
                ";error=" + invalidMessage
        }}
        Log.i("ChaXV08", invalidLine)
        lines += invalidLine

        val summary = "V08_SUMMARY=" + passed + "/4"
        Log.i("ChaXV08", summary)
        lines += summary
        setContent {{ InvocationScreen(lines) }}
    }}
}}

@Composable
private fun InvocationScreen(lines: List<String>) {{
    MaterialTheme {{
        Surface(modifier = Modifier.fillMaxSize()) {{
            Column(modifier = Modifier.padding(24.dp)) {{
                Text("CHA-X Higher IR v0.8")
                for (line in lines) Text(line)
            }}
        }}
    }}
}}
'''

def build_project_files() -> dict[str, str | bytes]:
    plan = build_invocation_plan()
    base = build_fixture_package()
    app = AndroidAppIR(
        application_id="com.kenta.chax.invoke",
        namespace="com.kenta.chax.invoke",
        app_name_constant_id=1,
        screen_title_constant_id=2,
    )
    files = generate_android_project(base, app)
    root = "app/src/main/java/com/kenta/chax/invoke"
    files[f"{root}/MainActivity.kt"] = _main_source(app.namespace)
    files[f"{root}/InvokeAdapter.kt"] = _adapter_source(app.namespace)
    files.pop("app/src/main/assets/program.cxp", None)
    files["app/src/main/assets/invocation_plan.cxp"] = plan.package
    files["app/src/main/assets/compatibility.json"] = compatibility_bytes(
        plan.compatibility
    )
    files["app/src/main/assets/invocation_schema.json"] = (
        canonical_invocation_schema_bytes(plan.schema)
    )
    files["app/src/main/assets/plan_id.txt"] = plan.plan_id + "\n"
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

    plan = build_invocation_plan()
    print(f"plan_id={plan.plan_id}")
    print(f"plan_bytes={len(plan.package)}")
    print(f"schema_bytes={len(canonical_invocation_schema_bytes(plan.schema))}")
    print(f"compatibility_bytes={len(compatibility_bytes(plan.compatibility))}")
    print(f"output={args.output}")


if __name__ == "__main__":
    main()
