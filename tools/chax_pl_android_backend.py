from __future__ import annotations

import html
import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Union

from chax_pl_android_registry import (
    SAFE_TOKEN_PATTERN,
    load_android_capability_contracts,
    render_kotlin_contract_map,
)
from chax_pl_package import decode_package
from chax_pl_vm import ChaXReferenceVm


GeneratedFile = Union[str, bytes]
ANDROID_REGISTRY_PATH = Path(__file__).resolve().parents[1] / "spec" / "chax_v3_registry.json"

_JAVA_PACKAGE_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*)+$")


@dataclass(frozen=True)
class AndroidAppIR:
    application_id: str
    namespace: str
    app_name_constant_id: int
    screen_title_constant_id: int
    version_code: int = 1
    version_name: str = "0.1.0"


def _validate_app_ir(app: AndroidAppIR) -> None:
    for label, value in (("application_id", app.application_id), ("namespace", app.namespace)):
        if not _JAVA_PACKAGE_RE.fullmatch(value):
            raise ValueError(f"invalid {label}")
    if app.version_code <= 0:
        raise ValueError("version_code must be positive")
    if not app.version_name:
        raise ValueError("version_name must not be empty")
    for constant_id in (app.app_name_constant_id, app.screen_title_constant_id):
        if not 0 <= constant_id <= 0xFFFF:
            raise ValueError("constant id out of range")


def _kotlin_string(value: str) -> str:
    return json.dumps(value, ensure_ascii=False)


def _runtime_source(namespace: str) -> str:
    contracts = load_android_capability_contracts(ANDROID_REGISTRY_PATH)
    contract_map_source = render_kotlin_contract_map(contracts)
    safe_token_source = _kotlin_string(SAFE_TOKEN_PATTERN)
    # Adapter-less execution remains pure/default-deny. CAP_CALL/VERIFY are
    # enabled only when an explicit adapter is supplied by an isolated backend.
    return f'''package {namespace}

import java.math.BigInteger
import java.nio.ByteBuffer
import java.nio.charset.CodingErrorAction
import java.nio.charset.StandardCharsets

internal object ChaXRuntime {{
    private const val MAX_PACKAGE_BYTES = 1_048_576
    private const val MAX_STEPS = 10_000
    private const val MAX_CALL_DEPTH = 64
    private val U64_MAX = BigInteger.ONE.shiftLeft(64).subtract(BigInteger.ONE)
    private val safeToken = Regex({safe_token_source})
    private val supportedArgTypes = setOf("device_id", "registered_app_id")

    private data class Instruction(val opcode: Int, val operands: List<BigInteger>)
    private data class FunctionDef(
        val id: Int,
        val argCount: Int,
        val registerCount: Int,
        val instructions: List<Instruction>,
    )
    private data class Module(val entryFunctionId: Int, val functions: Map<Int, FunctionDef>)
    private data class Package(val module: Module, val constants: Map<Int, Any>)

    data class CapabilityKey(val namespace: Int, val action: Int)

    data class ResultContract(
        val deltaKeys: Set<String>,
        val allowedResultCodes: Set<Int>,
        val confidenceByResult: Map<Int, Int>,
        val requiredDeltaKeysByResult: Map<Int, Set<String>>,
        val forbiddenDeltaKeysByResult: Map<Int, Set<String>>,
    )

    data class CapabilityContract(
        val name: String,
        val effect: String,
        val capability: String,
        val argTypes: List<String>,
        val minArgs: Int,
        val maxArgs: Int,
        val result: ResultContract?,
    )

    data class CapabilityResult(
        val namespace: Int,
        val action: Int,
        val resultCode: Int,
        val delta: Map<String, String>,
        val confidence: Int,
        val error: String? = null,
    )

    fun interface CapabilityAdapter {{
        fun call(namespace: Int, action: Int, args: List<Any>): CapabilityResult
    }}

    private val capabilityContracts: Map<CapabilityKey, CapabilityContract> =
        {contract_map_source}

    private fun validateCapabilityArg(type: String, value: Any): Boolean =
        when (type) {{
            "device_id", "registered_app_id" ->
                value is String && safeToken.matches(value)
            else -> false
        }}

    fun validateInvocationArg(type: String, value: Any) {{
        normalizeInvocationArg(type, value)
    }}

    fun registeredReadCapabilities(): Set<CapabilityKey> =
        capabilityContracts
            .filterValues {{ it.effect == "read" }}
            .keys
            .toSet()

    fun requiredReadCapabilities(
        packageBytes: ByteArray,
    ): Set<CapabilityKey> {{
        require(packageBytes.size <= MAX_PACKAGE_BYTES) {{
            "package size limit exceeded"
        }}
        val packageData = decodePackage(packageBytes)
        verifyPackage(
            packageData,
            capabilityMode = true,
            allowEntryArgs = true,
        )
        val required = mutableSetOf<CapabilityKey>()
        for (functionDef in packageData.module.functions.values) {{
            for (instruction in functionDef.instructions) {{
                if (instruction.opcode != 0x30) continue
                val namespace = instruction.operands[1].toIntExact("namespace")
                val action = instruction.operands[2].toIntExact("action")
                val key = CapabilityKey(namespace, action)
                val contract = capabilityContracts[key]
                    ?: error("capability not registered")
                require(contract.effect == "read") {{
                    "non-read capability forbidden in grant derivation"
                }}
                required += key
            }}
        }}
        return required.toSet()
    }}

    private fun normalizeInvocationArg(type: String, value: Any): Any =
        when (type) {{
            "u64" -> {{
                val normalized = when (value) {{
                    is BigInteger -> value
                    is Int -> BigInteger.valueOf(value.toLong())
                    is Long -> BigInteger.valueOf(value)
                    else -> error("invocation arg must be u64")
                }}
                require(normalized >= BigInteger.ZERO && normalized <= U64_MAX) {{
                    "invocation arg u64 out of range"
                }}
                normalized
            }}
            "token" -> {{
                val token = value as? String ?: error("invocation arg must be SAFE_TOKEN")
                require(safeToken.matches(token)) {{ "invocation arg must be SAFE_TOKEN" }}
                token
            }}
            else -> error("unsupported invocation arg type")
        }}

    private class Cursor(private val data: ByteArray) {{
        var pos: Int = 0
            private set

        fun remaining(): Int = data.size - pos

        fun requireMagic(expected: String) {{
            val actual = readBytes(expected.length).toString(StandardCharsets.US_ASCII)
            require(actual == expected) {{ "bad magic: expected " + expected }}
        }}

        fun readU8(): Int {{
            require(pos < data.size) {{ "truncated byte" }}
            return data[pos++].toInt() and 0xFF
        }}

        fun readBytes(length: Int): ByteArray {{
            require(length >= 0 && pos + length <= data.size) {{ "truncated bytes" }}
            val result = data.copyOfRange(pos, pos + length)
            pos += length
            return result
        }}

        fun readUleb(): BigInteger {{
            var value = BigInteger.ZERO
            var shift = 0
            repeat(10) {{
                val b = readU8()
                value = value.or(BigInteger.valueOf((b and 0x7F).toLong()).shiftLeft(shift))
                if ((b and 0x80) == 0) return value
                shift += 7
            }}
            error("ULEB128 too long")
        }}
    }}

    private class StepBudget {{
        var steps: Int = 0
        fun tick() {{
            require(steps < MAX_STEPS) {{ "step limit exceeded" }}
            steps++
        }}
    }}

    fun execute(
        packageBytes: ByteArray,
        capabilityAdapter: CapabilityAdapter? = null,
        checkpointCallback: ((BigInteger) -> Unit)? = null,
    ): Any {{
        require(packageBytes.size <= MAX_PACKAGE_BYTES) {{ "package size limit exceeded" }}
        val packageData = decodePackage(packageBytes)
        verifyPackage(packageData, capabilityAdapter != null)
        val budget = StepBudget()
        val entry = packageData.module.functions.getValue(packageData.module.entryFunctionId)
        return runFunction(
            functionDef = entry,
            args = emptyList(),
            module = packageData.module,
            constants = packageData.constants,
            depth = 1,
            budget = budget,
            capabilityAdapter = capabilityAdapter,
            checkpointCallback = checkpointCallback,
        )
    }}

    fun validateInvocationSchema(
        packageBytes: ByteArray,
        entryArgTypes: List<String>,
        capabilityAdapter: CapabilityAdapter? = null,
    ) {{
        prepareInvocationSchema(
            packageBytes,
            entryArgTypes,
            capabilityAdapter,
        )
    }}

    fun validateInvocation(
        packageBytes: ByteArray,
        entryArgTypes: List<String>,
        entryArgs: List<Any>,
        capabilityAdapter: CapabilityAdapter? = null,
    ) {{
        prepareInvocation(
            packageBytes,
            entryArgTypes,
            entryArgs,
            capabilityAdapter,
        )
    }}

    fun invoke(
        packageBytes: ByteArray,
        entryArgTypes: List<String>,
        entryArgs: List<Any>,
        capabilityAdapter: CapabilityAdapter? = null,
        checkpointCallback: ((BigInteger) -> Unit)? = null,
    ): Any {{
        val prepared = prepareInvocation(
            packageBytes,
            entryArgTypes,
            entryArgs,
            capabilityAdapter,
        )
        val budget = StepBudget()
        return runFunction(
            functionDef = prepared.first.module.functions.getValue(
                prepared.first.module.entryFunctionId
            ),
            args = prepared.second,
            module = prepared.first.module,
            constants = prepared.first.constants,
            depth = 1,
            budget = budget,
            capabilityAdapter = capabilityAdapter,
            checkpointCallback = checkpointCallback,
        )
    }}

    private fun prepareInvocationSchema(
        packageBytes: ByteArray,
        entryArgTypes: List<String>,
        capabilityAdapter: CapabilityAdapter?,
    ): Package {{
        require(packageBytes.size <= MAX_PACKAGE_BYTES) {{ "package size limit exceeded" }}
        val packageData = decodePackage(packageBytes)
        verifyPackage(
            packageData,
            capabilityAdapter != null,
            allowEntryArgs = true,
        )
        val entry = packageData.module.functions.getValue(packageData.module.entryFunctionId)
        require(entry.argCount == entryArgTypes.size) {{ "invocation schema arg_count mismatch" }}
        return packageData
    }}

    private fun prepareInvocation(
        packageBytes: ByteArray,
        entryArgTypes: List<String>,
        entryArgs: List<Any>,
        capabilityAdapter: CapabilityAdapter?,
    ): Pair<Package, List<Any>> {{
        val packageData = prepareInvocationSchema(
            packageBytes,
            entryArgTypes,
            capabilityAdapter,
        )
        require(entryArgs.size == entryArgTypes.size) {{ "invocation arg_count mismatch" }}
        val normalizedArgs = entryArgs.mapIndexed {{ index, value ->
            normalizeInvocationArg(entryArgTypes[index], value)
        }}
        return packageData to normalizedArgs
    }}

    private fun decodePackage(data: ByteArray): Package {{
        val cursor = Cursor(data)
        cursor.requireMagic("CXP1")
        require(cursor.readU8() == 1) {{ "unsupported CXP version" }}
        val moduleLength = cursor.readUleb().toIntExact("module length")
        val module = decodeModule(cursor.readBytes(moduleLength))
        val dataLength = cursor.readUleb().toIntExact("data length")
        val constants = decodeData(cursor.readBytes(dataLength))
        require(cursor.remaining() == 0) {{ "trailing package bytes" }}
        return Package(module, constants)
    }}

    private fun decodeModule(data: ByteArray): Module {{
        val cursor = Cursor(data)
        cursor.requireMagic("CXM1")
        require(cursor.readU8() == 1) {{ "unsupported CXM version" }}
        val entryId = cursor.readUleb().toIntExact("entry function id")
        val count = cursor.readUleb().toIntExact("function count")
        val functions = linkedMapOf<Int, FunctionDef>()
        repeat(count) {{
            val functionId = cursor.readUleb().toIntExact("function id")
            require(functionId in 0..0xFFFF) {{ "function id out of range" }}
            val argCount = cursor.readU8()
            val codeLength = cursor.readUleb().toIntExact("code length")
            require(functionId !in functions) {{ "duplicate function id " + functionId }}
            functions[functionId] = decodeProgram(functionId, argCount, cursor.readBytes(codeLength))
        }}
        require(cursor.remaining() == 0) {{ "trailing module bytes" }}
        return Module(entryId, functions)
    }}

    private fun decodeProgram(functionId: Int, argCount: Int, data: ByteArray): FunctionDef {{
        val cursor = Cursor(data)
        cursor.requireMagic("CXB1")
        require(cursor.readU8() == 1) {{ "unsupported CXB version" }}
        val registerCount = cursor.readU8()
        require(registerCount in 1..255) {{ "register_count out of range" }}
        require(argCount <= registerCount) {{ "arg_count exceeds register count" }}
        val instructionCount = cursor.readUleb().toIntExact("instruction count")
        val instructions = ArrayList<Instruction>(instructionCount)
        repeat(instructionCount) {{
            val opcode = cursor.readU8()
            val operandCount = cursor.readU8()
            val operands = ArrayList<BigInteger>(operandCount)
            repeat(operandCount) {{ operands += cursor.readUleb() }}
            instructions += Instruction(opcode, operands)
        }}
        require(cursor.remaining() == 0) {{ "trailing CXB bytes" }}
        return FunctionDef(functionId, argCount, registerCount, instructions)
    }}

    private fun decodeData(data: ByteArray): Map<Int, Any> {{
        val cursor = Cursor(data)
        cursor.requireMagic("CXD1")
        require(cursor.readU8() == 1) {{ "unsupported CXD version" }}
        val count = cursor.readUleb().toIntExact("constant count")
        val constants = linkedMapOf<Int, Any>()
        repeat(count) {{
            val id = cursor.readUleb().toIntExact("constant id")
            require(id in 0..0xFFFF) {{ "constant id out of range" }}
            require(id !in constants) {{ "duplicate constant id " + id }}
            val type = cursor.readU8()
            val length = cursor.readUleb().toIntExact("constant payload length")
            val payload = cursor.readBytes(length)
            constants[id] = when (type) {{
                0x01 -> {{
                    require(payload.size == 8) {{ "invalid U64 payload length" }}
                    BigInteger(1, payload.reversedArray())
                }}
                0x02 -> {{
                    require(payload.size == 8) {{ "invalid I64 payload length" }}
                    BigInteger(payload.reversedArray())
                }}
                0x03 -> {{
                    require(payload.size == 1 && (payload[0].toInt() == 0 || payload[0].toInt() == 1)) {{
                        "invalid BOOL payload"
                    }}
                    payload[0].toInt() == 1
                }}
                0x04 -> decodeUtf8Strict(payload)
                0x05 -> payload
                else -> error("unknown constant type 0x" + type.toString(16))
            }}
        }}
        require(cursor.remaining() == 0) {{ "trailing data bytes" }}
        return constants
    }}

    private fun decodeUtf8Strict(payload: ByteArray): String {{
        val decoder = StandardCharsets.UTF_8.newDecoder()
            .onMalformedInput(CodingErrorAction.REPORT)
            .onUnmappableCharacter(CodingErrorAction.REPORT)
        return decoder.decode(ByteBuffer.wrap(payload)).toString()
    }}

    private fun verifyPackage(
        packageData: Package,
        capabilityMode: Boolean,
        allowEntryArgs: Boolean = false,
    ) {{
        val module = packageData.module
        require(module.functions.isNotEmpty()) {{ "module contains no functions" }}
        val entry = module.functions[module.entryFunctionId] ?: error("entry function does not exist")
        if (!allowEntryArgs) {{
            require(entry.argCount == 0) {{ "entry function must take zero arguments" }}
        }}

        for (functionDef in module.functions.values) {{
            val instructions = functionDef.instructions
            for ((pc, instruction) in instructions.withIndex()) {{
                val expectedOperands = when (instruction.opcode) {{
                    0x00 -> 0
                    0x01, 0x02, 0x03 -> 2
                    in 0x10..0x16 -> 3
                    0x17 -> 2
                    0x20 -> 1
                    0x21 -> 2
                    0x22 -> 4
                    0x23 -> 1
                    0x30 -> if (capabilityMode) 5 else error("CAP_CALL forbidden in pure Android runtime")
                    0x31 -> if (capabilityMode) 1 else error("VERIFY forbidden in pure Android runtime")
                    0x32 -> 1
                    0x33 -> 1
                    0x34, 0x35 -> 2
                    0x36 -> 3
                    else -> error("unknown opcode 0x" + instruction.opcode.toString(16))
                }}
                require(instruction.operands.size == expectedOperands) {{
                    "bad operand count at function " + functionDef.id + " pc=" + pc
                }}

                fun reg(index: Int): Int {{
                    val value = instruction.operands[index].toIntExact("register")
                    require(value in 0 until functionDef.registerCount) {{
                        "register out of range at function " + functionDef.id + " pc=" + pc
                    }}
                    return value
                }}

                when (instruction.opcode) {{
                    0x01 -> {{
                        reg(0)
                        require(instruction.operands[1] <= U64_MAX) {{ "U64 constant out of range" }}
                    }}
                    0x02 -> {{ reg(0); reg(1) }}
                    0x03 -> {{
                        reg(0)
                        val constantId = instruction.operands[1].toIntExact("constant id")
                        require(constantId in packageData.constants) {{ "unknown constant id " + constantId }}
                    }}
                    in 0x10..0x16 -> {{ reg(0); reg(1); reg(2) }}
                    0x17 -> {{ reg(0); reg(1) }}
                    0x20 -> {{
                        val target = instruction.operands[0].toIntExact("branch target")
                        require(target in instructions.indices) {{ "branch target out of range" }}
                    }}
                    0x21 -> {{
                        reg(0)
                        val target = instruction.operands[1].toIntExact("branch target")
                        require(target in instructions.indices) {{ "branch target out of range" }}
                    }}
                    0x22 -> {{
                        reg(0)
                        val calleeId = instruction.operands[1].toIntExact("function id")
                        val argBase = instruction.operands[2].toIntExact("arg base")
                        val argc = instruction.operands[3].toIntExact("argc")
                        val callee = module.functions[calleeId] ?: error("unknown function id " + calleeId)
                        require(argc == callee.argCount) {{ "call arg_count mismatch" }}
                        require(argBase >= 0 && argBase + argc <= functionDef.registerCount) {{
                            "call argument window out of range"
                        }}
                    }}
                    0x23 -> reg(0)
                    0x30 -> {{
                        reg(0)
                        val namespace = instruction.operands[1].toIntExact("namespace")
                        val action = instruction.operands[2].toIntExact("action")
                        val argBase = instruction.operands[3].toIntExact("arg base")
                        val argc = instruction.operands[4].toIntExact("argc")
                        require(namespace in 0..0xFF && action in 0..0xFF) {{ "capability id out of range" }}
                        require(argBase in 0 until functionDef.registerCount) {{ "capability arg base out of range" }}
                        require(argBase + argc <= functionDef.registerCount) {{ "capability argument window out of range" }}
                        val contract = capabilityContracts[CapabilityKey(namespace, action)]
                            ?: error("capability not registered")
                        require(contract.effect == "read") {{ "non-read capability forbidden in Android bootstrap" }}
                        require(contract.result != null) {{ "capability result contract missing" }}
                        require(argc in contract.minArgs..contract.maxArgs) {{ "capability argc mismatch" }}
                        require(contract.argTypes.size == contract.maxArgs) {{ "capability arg schema mismatch" }}
                        for (index in 0 until argc) {{
                            require(contract.argTypes[index] in supportedArgTypes) {{ "unsupported capability arg type" }}
                        }}
                    }}
                    0x31 -> reg(0)
                    0x34, 0x35 -> {{ reg(0); reg(1) }}
                    0x36 -> {{
                        reg(0)
                        reg(1)
                        val constantId = instruction.operands[2].toIntExact("constant id")
                        val key = packageData.constants[constantId]
                            ?: error("unknown constant id " + constantId)
                        require(key is String) {{ "RESULT_DELTA_GET key must be UTF8/string" }}
                    }}
                    0x32, 0x33, 0x00 -> Unit
                }}
            }}
        }}
    }}

    private fun runFunction(
        functionDef: FunctionDef,
        args: List<Any>,
        module: Module,
        constants: Map<Int, Any>,
        depth: Int,
        budget: StepBudget,
        capabilityAdapter: CapabilityAdapter?,
        checkpointCallback: ((BigInteger) -> Unit)?,
    ): Any {{
        require(depth <= MAX_CALL_DEPTH) {{ "call depth limit exceeded" }}
        require(args.size == functionDef.argCount) {{ "call arg_count mismatch" }}
        val registers = arrayOfNulls<Any>(functionDef.registerCount)
        for (index in args.indices) registers[index] = args[index]
        for (index in args.size until registers.size) registers[index] = BigInteger.ZERO

        var pc = 0
        while (true) {{
            budget.tick()
            require(pc in functionDef.instructions.indices) {{ "pc out of range" }}
            val instruction = functionDef.instructions[pc]
            val op = instruction.operands
            var nextPc = pc + 1

            fun reg(index: Int): Int = op[index].toIntExact("register")
            fun intValue(register: Int): BigInteger =
                registers[register] as? BigInteger ?: error("integer register required at pc=" + pc)

            when (instruction.opcode) {{
                0x00 -> Unit
                0x01 -> registers[reg(0)] = op[1]
                0x02 -> registers[reg(0)] = registers[reg(1)]
                0x03 -> {{
                    val constantId = op[1].toIntExact("constant id")
                    registers[reg(0)] = constants.getValue(constantId)
                }}
                0x10 -> registers[reg(0)] = intValue(reg(1)).add(intValue(reg(2)))
                0x11 -> registers[reg(0)] = intValue(reg(1)).subtract(intValue(reg(2)))
                0x12 -> registers[reg(0)] = intValue(reg(1)).multiply(intValue(reg(2)))
                0x13 -> {{
                    val rhs = intValue(reg(2))
                    require(rhs != BigInteger.ZERO) {{ "division by zero" }}
                    registers[reg(0)] = intValue(reg(1)).divide(rhs)
                }}
                0x14 -> registers[reg(0)] =
                    if (valueEquals(registers[reg(1)], registers[reg(2)])) BigInteger.ONE else BigInteger.ZERO
                0x15 -> registers[reg(0)] =
                    if (intValue(reg(1)) < intValue(reg(2))) BigInteger.ONE else BigInteger.ZERO
                0x16 -> {{
                    val lhs = registers[reg(1)] as? String
                        ?: error("TOKEN_EQ lhs must be SAFE_TOKEN")
                    val rhs = registers[reg(2)] as? String
                        ?: error("TOKEN_EQ rhs must be SAFE_TOKEN")
                    require(safeToken.matches(lhs)) {{ "TOKEN_EQ lhs must be SAFE_TOKEN" }}
                    require(safeToken.matches(rhs)) {{ "TOKEN_EQ rhs must be SAFE_TOKEN" }}
                    registers[reg(0)] = if (lhs == rhs) BigInteger.ONE else BigInteger.ZERO
                }}
                0x17 -> {{
                    val token = registers[reg(1)] as? String
                        ?: error("TOKEN_TO_U64 source must be SAFE_TOKEN")
                    require(safeToken.matches(token)) {{ "TOKEN_TO_U64 source must be SAFE_TOKEN" }}
                    require(token.isNotEmpty() && token.all {{ it in '0'..'9' }}) {{
                        "TOKEN_TO_U64 requires canonical decimal token"
                    }}
                    require(token.length == 1 || token[0] != '0') {{
                        "TOKEN_TO_U64 requires canonical decimal token"
                    }}
                    val parsed = try {{
                        BigInteger(token)
                    }} catch (error: NumberFormatException) {{
                        throw IllegalArgumentException("TOKEN_TO_U64 requires canonical decimal token", error)
                    }}
                    require(parsed >= BigInteger.ZERO && parsed <= U64_MAX) {{ "TOKEN_TO_U64 out of range" }}
                    registers[reg(0)] = parsed
                }}
                0x20 -> nextPc = op[0].toIntExact("branch target")
                0x21 -> {{
                    if (intValue(reg(0)) != BigInteger.ZERO) nextPc = op[1].toIntExact("branch target")
                }}
                0x22 -> {{
                    val dst = reg(0)
                    val callee = module.functions.getValue(op[1].toIntExact("function id"))
                    val argBase = op[2].toIntExact("arg base")
                    val argc = op[3].toIntExact("argc")
                    val childArgs = (0 until argc).map {{ registers[argBase + it] ?: error("null arg") }}
                    registers[dst] = runFunction(
                        callee,
                        childArgs,
                        module,
                        constants,
                        depth + 1,
                        budget,
                        capabilityAdapter,
                        checkpointCallback,
                    )
                }}
                0x23 -> return registers[reg(0)] ?: error("null return value")
                0x30 -> {{
                    val adapter = capabilityAdapter ?: error("CAP_CALL forbidden in pure Android runtime")
                    val dst = reg(0)
                    val namespace = op[1].toIntExact("namespace")
                    val action = op[2].toIntExact("action")
                    val argBase = op[3].toIntExact("arg base")
                    val argc = op[4].toIntExact("argc")
                    val contract = capabilityContracts[CapabilityKey(namespace, action)]
                        ?: error("capability not registered")
                    require(contract.effect == "read") {{ "non-read capability forbidden in Android bootstrap" }}
                    require(contract.result != null) {{ "capability result contract missing" }}
                    require(argc in contract.minArgs..contract.maxArgs) {{ "capability argc mismatch" }}
                    require(contract.argTypes.size == contract.maxArgs) {{ "capability arg schema mismatch" }}
                    for (index in 0 until argc) {{
                        require(contract.argTypes[index] in supportedArgTypes) {{ "unsupported capability arg type" }}
                    }}
                    val callArgs = (0 until argc).map {{
                        registers[argBase + it] ?: error("null capability arg")
                    }}
                    for ((index, value) in callArgs.withIndex()) {{
                        val type = contract.argTypes[index]
                        require(validateCapabilityArg(type, value)) {{ "capability arg type mismatch" }}
                    }}
                    val result = adapter.call(namespace, action, callArgs)
                    require(result.namespace == namespace && result.action == action) {{
                        "capability adapter result identity mismatch"
                    }}
                    registers[dst] = result
                }}
                0x31 -> {{
                    val result = registers[reg(0)] as? CapabilityResult
                        ?: error("VERIFY requires CapabilityResult")
                    verifyCapabilityResult(result)
                }}
                0x32 -> {{
                    val checkpointId = op[0] as? BigInteger
                        ?: error("CHECKPOINT id must be u64")
                    checkpointCallback?.invoke(checkpointId)
                }}
                0x33 -> error("explicit trap " + op[0])
                0x34 -> {{
                    val dst = reg(0)
                    val result = registers[reg(1)] as? CapabilityResult
                        ?: error("RESULT_CODE requires CapabilityResult")
                    registers[dst] = BigInteger.valueOf(result.resultCode.toLong())
                }}
                0x35 -> {{
                    val dst = reg(0)
                    val result = registers[reg(1)] as? CapabilityResult
                        ?: error("RESULT_CONFIDENCE requires CapabilityResult")
                    registers[dst] = BigInteger.valueOf(result.confidence.toLong())
                }}
                0x36 -> {{
                    val dst = reg(0)
                    val result = registers[reg(1)] as? CapabilityResult
                        ?: error("RESULT_DELTA_GET requires CapabilityResult")
                    val constantId = op[2].toIntExact("constant id")
                    val key = constants[constantId] as? String
                        ?: error("RESULT_DELTA_GET key must be UTF8/string")
                    registers[dst] = result.delta[key]
                        ?: error("capability delta key missing: " + key)
                }}
                else -> error("forbidden/unsupported opcode 0x" + instruction.opcode.toString(16))
            }}
            pc = nextPc
        }}
    }}

    private fun verifyCapabilityResult(result: CapabilityResult) {{
        val contract = capabilityContracts[CapabilityKey(result.namespace, result.action)]
            ?: error("capability result contract not registered")
        val resultContract = contract.result ?: error("capability result contract missing")
        require(result.resultCode in resultContract.allowedResultCodes) {{ "result code not allowed" }}
        require(result.confidence in 0..255) {{ "confidence out of range" }}
        val expectedConfidence = resultContract.confidenceByResult[result.resultCode]
            ?: error("confidence contract missing")
        require(result.confidence == expectedConfidence) {{ "confidence mismatch" }}
        require(result.delta.keys.all {{ it in resultContract.deltaKeys }}) {{ "unexpected delta key" }}
        require(result.delta.values.all {{ safeToken.matches(it) }}) {{ "delta value invalid" }}
        val required = resultContract.requiredDeltaKeysByResult[result.resultCode].orEmpty()
        require(required.all {{ it in result.delta }}) {{ "required delta key missing" }}
        val forbidden = resultContract.forbiddenDeltaKeysByResult[result.resultCode].orEmpty()
        require(forbidden.none {{ it in result.delta }}) {{ "forbidden delta key present" }}
    }}

    private fun valueEquals(left: Any?, right: Any?): Boolean =
        if (left is ByteArray && right is ByteArray) left.contentEquals(right) else left == right

    private fun BigInteger.toIntExact(label: String): Int =
        try {{
            intValueExact()
        }} catch (e: ArithmeticException) {{
            throw IllegalArgumentException(label + " out of range", e)
        }}
}}
'''


def generate_android_project(package_bytes: bytes, app: AndroidAppIR) -> dict[str, GeneratedFile]:
    _validate_app_ir(app)

    # Build-time verification stays default-deny. The generated Android runtime
    # independently decodes/verifies the exact same CXP1 asset at app launch.
    package = decode_package(package_bytes, allowed_capabilities=())
    constants = package.constants.as_dict()

    try:
        app_name = constants[app.app_name_constant_id]
        screen_title = constants[app.screen_title_constant_id]
    except KeyError as exc:
        raise ValueError(f"missing app constant {exc.args[0]}") from exc

    if not isinstance(app_name, str):
        raise ValueError("app name constant must be UTF8/string")
    if not isinstance(screen_title, str):
        raise ValueError("screen title constant must be UTF8/string")

    # Build-time preflight proves this pure package returns the UI contract, but
    # the returned text is not embedded in MainActivity. Android executes the
    # exact CXP1 asset again at runtime and renders that runtime result.
    preflight_result = ChaXReferenceVm().execute_package(package).return_value
    if not isinstance(preflight_result, str):
        raise ValueError("CXP1 entry function must return UTF8/string for Android fixture")

    namespace_path = app.namespace.replace(".", "/")
    settings = '''pluginManagement {
    repositories {
        google()
        mavenCentral()
        gradlePluginPortal()
    }
}

dependencyResolutionManagement {
    repositoriesMode.set(RepositoriesMode.FAIL_ON_PROJECT_REPOS)
    repositories {
        google()
        mavenCentral()
    }
}

rootProject.name = "ChaXGenerated"
include(":app")
'''

    root_build = '''plugins {
    id("com.android.application") version "8.7.3" apply false
    id("org.jetbrains.kotlin.android") version "2.0.21" apply false
    id("org.jetbrains.kotlin.plugin.compose") version "2.0.21" apply false
}
'''

    app_build = f'''plugins {{
    id("com.android.application")
    id("org.jetbrains.kotlin.android")
    id("org.jetbrains.kotlin.plugin.compose")
}}

android {{
    namespace = {_kotlin_string(app.namespace)}
    compileSdk = 36

    defaultConfig {{
        applicationId = {_kotlin_string(app.application_id)}
        minSdk = 33
        targetSdk = 36
        versionCode = {app.version_code}
        versionName = {_kotlin_string(app.version_name)}
    }}

    compileOptions {{
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }}

    kotlinOptions {{
        jvmTarget = "17"
    }}

    buildFeatures {{
        compose = true
    }}
}}

dependencies {{
    implementation("androidx.core:core-ktx:1.15.0")
    implementation("androidx.activity:activity-compose:1.10.0")
    implementation(platform("androidx.compose:compose-bom:2024.12.01"))
    implementation("androidx.compose.ui:ui")
    implementation("androidx.compose.foundation:foundation")
    implementation("androidx.compose.material3:material3")
}}
'''

    manifest = f'''<?xml version="1.0" encoding="utf-8"?>
<manifest xmlns:android="http://schemas.android.com/apk/res/android">
    <application
        android:allowBackup="false"
        android:label="{html.escape(app_name, quote=True)}"
        android:supportsRtl="true">
        <activity
            android:name=".MainActivity"
            android:exported="true">
            <intent-filter>
                <action android:name="android.intent.action.MAIN" />
                <category android:name="android.intent.category.LAUNCHER" />
            </intent-filter>
        </activity>
    </application>
</manifest>
'''

    activity = f'''package {app.namespace}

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

class MainActivity : ComponentActivity() {{
    override fun onCreate(savedInstanceState: Bundle?) {{
        super.onCreate(savedInstanceState)

        val runtimeText = runCatching {{
            val packageBytes = assets.open("program.cxp").use {{ it.readBytes() }}
            ChaXRuntime.execute(packageBytes) as? String
                ?: error("CHA-X/PL entry result is not UTF8/string")
        }}.getOrElse {{ runtimeError ->
            "CHA-X runtime error: " + (runtimeError.message ?: runtimeError::class.java.simpleName)
        }}
        Log.i("ChaXRuntime", "CXP1_RESULT=" + runtimeText)

        setContent {{
            GeneratedScreen(runtimeText)
        }}
    }}
}}

@Composable
private fun GeneratedScreen(runtimeText: String) {{
    MaterialTheme {{
        Surface(modifier = Modifier.fillMaxSize()) {{
            Column(modifier = Modifier.padding(24.dp)) {{
                Text(
                    text = {_kotlin_string(screen_title)},
                    style = MaterialTheme.typography.headlineMedium,
                )
                Text(text = runtimeText)
            }}
        }}
    }}
}}
'''

    return {
        "settings.gradle.kts": settings,
        "build.gradle.kts": root_build,
        "gradle.properties": "android.useAndroidX=true\nkotlin.code.style=official\n",
        "app/build.gradle.kts": app_build,
        "app/proguard-rules.pro": "",
        "app/src/main/AndroidManifest.xml": manifest,
        f"app/src/main/java/{namespace_path}/MainActivity.kt": activity,
        f"app/src/main/java/{namespace_path}/ChaXRuntime.kt": _runtime_source(app.namespace),
        "app/src/main/assets/program.cxp": bytes(package_bytes),
    }


def write_android_project(output_dir: str | Path, files: dict[str, GeneratedFile]) -> None:
    root = Path(output_dir)
    for relative_path, content in files.items():
        target = root / relative_path
        target.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(content, bytes):
            target.write_bytes(content)
        else:
            target.write_text(content, encoding="utf-8", newline="\n")
