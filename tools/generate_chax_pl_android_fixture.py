from __future__ import annotations

import argparse
import json
import os
from pathlib import Path

from chax_pl_android_backend import AndroidAppIR, generate_android_project, write_android_project
from chax_pl_compiler import (
    ConstantIR, FunctionIR, IRInstruction, ModuleIR, PackageIR, compile_package_ir,
)
from chax_pl_data import TYPE_UTF8


def build_fixture_package() -> bytes:
    # The fixture intentionally requires multiple VM features to reach the
    # success string: CALL -> ADD -> EQ -> JMP_IF -> LOAD_CONST -> RET.
    package = PackageIR(
        module=ModuleIR(
            0,
            (
                FunctionIR(
                    0, 0, 5,
                    (
                        IRInstruction("U64_CONST", (0, 20)),
                        IRInstruction("U64_CONST", (1, 22)),
                        IRInstruction("CALL", (2, 1, 0, 2)),
                        IRInstruction("U64_CONST", (3, 42)),
                        IRInstruction("I64_EQ", (4, 2, 3)),
                        IRInstruction("JMP_IF", (4, 8)),
                        IRInstruction("LOAD_CONST", (0, 4)),
                        IRInstruction("RET", (0,)),
                        IRInstruction("LOAD_CONST", (0, 3)),
                        IRInstruction("RET", (0,)),
                    ),
                ),
                FunctionIR(
                    1, 2, 3,
                    (
                        IRInstruction("I64_ADD", (2, 0, 1)),
                        IRInstruction("RET", (2,)),
                    ),
                ),
            ),
        ),
        constants=(
            ConstantIR(1, TYPE_UTF8, "CHA-X Demo"),
            ConstantIR(2, TYPE_UTF8, "CHA-X/PL Android"),
            ConstantIR(3, TYPE_UTF8, "Hello from CHA-X/PL"),
            ConstantIR(4, TYPE_UTF8, "CHA-X runtime mismatch"),
        ),
    )
    return compile_package_ir(package)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("output", type=Path)
    parser.add_argument("--sdk-dir", type=Path, default=None)
    args = parser.parse_args()

    package_bytes = build_fixture_package()
    app = AndroidAppIR(
        application_id="com.kenta.chax.generated",
        namespace="com.kenta.chax.generated",
        app_name_constant_id=1,
        screen_title_constant_id=2,
    )
    files = generate_android_project(package_bytes, app)
    write_android_project(args.output, files)

    sdk_dir = args.sdk_dir
    if sdk_dir is None:
        for env_name in ("ANDROID_HOME", "ANDROID_SDK_ROOT"):
            value = os.environ.get(env_name)
            if value:
                sdk_dir = Path(value)
                break
    if sdk_dir is None:
        local_app_data = os.environ.get("LOCALAPPDATA")
        if local_app_data:
            candidate = Path(local_app_data) / "Android" / "Sdk"
            if candidate.is_dir():
                sdk_dir = candidate

    generated_files = sorted(files)
    if sdk_dir is not None and sdk_dir.is_dir():
        local_properties = args.output / "local.properties"
        local_properties.write_text(
            f"sdk.dir={sdk_dir.as_posix()}\n",
            encoding="utf-8",
            newline="\n",
        )
        generated_files.append("local.properties")

    print(json.dumps({
        "output": str(args.output),
        "files": sorted(generated_files),
        "cxp1_bytes": len(package_bytes),
        "sdk_dir": str(sdk_dir) if sdk_dir is not None else None,
    }, indent=2))


if __name__ == "__main__":
    main()
