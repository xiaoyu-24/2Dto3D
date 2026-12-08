import ast
import base64
import hashlib
import json
import os
import subprocess
import sys
import time
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

ROOT = Path(__file__).resolve().parent
BUILD_SCRIPT = ROOT / "scripts" / "build_cad.py"

ALLOWED_IMPORT_ROOTS = frozenset({
    "cadquery",
    "OCP",
    "math",
    "itertools",
    "functools",
    "collections",
    "dataclasses",
    "typing",
    "decimal",
    "fractions",
    "enum",
    "statistics",
})

FORBIDDEN_CALLS = frozenset({
    "eval",
    "exec",
    "__import__",
    "open",
    "compile",
    "globals",
    "locals",
    "vars",
    "breakpoint",
    "input",
})

FORBIDDEN_ATTRIBUTES = frozenset({
    "__subclasses__",
    "__bases__",
    "__mro__",
    "__globals__",
    "__code__",
    "__builtins__",
    "__import__",
})


def validate_job_source(source: str, *, require_part_manifest: bool = False) -> ast.Module:
    if not isinstance(source, str) or not source.strip():
        raise ValueError("CAD 建模脚本不能为空")
    if len(source.encode("utf-8")) > 200_000:
        raise ValueError("CAD 建模脚本超过 200 KB 限制")
    try:
        tree = ast.parse(source, filename="job.py")
    except SyntaxError as error:
        raise ValueError(f"CAD 建模脚本语法错误（第 {error.lineno} 行）：{error.msg}") from error

    defined_names: set[str] = set()
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            defined_names.add(node.name)
        elif isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name):
                    defined_names.add(target.id)
        elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
            defined_names.add(node.target.id)

    required = ["PRODUCT", "EXPECTED_SOLIDS", "build", "checks"]
    if require_part_manifest:
        required.append("PART_MANIFEST")
    missing = [name for name in required if name not in defined_names]
    if missing:
        raise ValueError(f"CAD 建模脚本缺少必需定义：{', '.join(missing)}")

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                root = alias.name.split(".", 1)[0]
                if root not in ALLOWED_IMPORT_ROOTS:
                    raise ValueError(f"禁止导入非白名单模块：{alias.name}")
        elif isinstance(node, ast.ImportFrom):
            if node.level != 0 or not node.module:
                raise ValueError("禁止相对导入")
            root = node.module.split(".", 1)[0]
            if root not in ALLOWED_IMPORT_ROOTS:
                raise ValueError(f"禁止导入非白名单模块：{node.module}")
        elif isinstance(node, ast.Call):
            if isinstance(node.func, ast.Name) and node.func.id in FORBIDDEN_CALLS:
                raise ValueError(f"禁止调用内置函数：{node.func.id}")
        elif isinstance(node, ast.Attribute):
            if node.attr in FORBIDDEN_ATTRIBUTES:
                raise ValueError(f"禁止访问受限属性：{node.attr}")

    return tree


def _clean_env(work: Path) -> dict[str, str]:
    env: dict[str, str] = {
        "PYTHONUTF8": "1",
        "PYTHONDONTWRITEBYTECODE": "1",
        "HOME": str(work),
        "USERPROFILE": str(work),
        "XDG_CONFIG_HOME": str(work),
        "TEMP": str(work),
        "TMP": str(work),
    }
    for key in ("PATH", "SYSTEMROOT", "WINDIR", "LD_LIBRARY_PATH", "OMP_NUM_THREADS", "NEW_MEASURES_MODE"):
        if key in os.environ:
            env[key] = os.environ[key]
    return env


def run_cad_job(
    source: str,
    *,
    timeout_seconds: int = 90,
    python_executable: str | None = None,
    require_part_manifest: bool = False,
    expected_part_manifest: dict[str, Any] | None = None,
    reading_spec: dict[str, Any] | None = None,
    independent_verify_mode: str = "shadow",
    new_measures_mode: str | None = None,
) -> dict[str, Any]:
    started = time.monotonic()
    try:
        validate_job_source(source, require_part_manifest=require_part_manifest)
    except ValueError as error:
        return {
            "ok": False,
            "error": str(error),
            "stdout": "",
            "stderr": "",
            "elapsed_ms": round((time.monotonic() - started) * 1000),
        }

    py = python_executable or sys.executable
    timeout_seconds = max(10, min(int(timeout_seconds), 240))
    with TemporaryDirectory(prefix="cad-job-") as tmp:
        work = Path(tmp)
        job_file = work / "job.py"
        out_dir = work / "out"
        job_file.write_text(source, encoding="utf-8")
        cmd = [py, "-X", "utf8", str(BUILD_SCRIPT), str(job_file), str(out_dir)]
        if require_part_manifest:
            cmd.append("--require-manifest")
        if expected_part_manifest is not None:
            expected_file = work / "expected_manifest.json"
            expected_file.write_text(json.dumps(expected_part_manifest, ensure_ascii=False), encoding="utf-8")
            cmd.extend(["--expected-manifest", str(expected_file)])
        if reading_spec is not None:
            spec_file = work / "reading_spec.json"
            spec_file.write_text(json.dumps(reading_spec, ensure_ascii=False), encoding="utf-8")
            mode = independent_verify_mode if independent_verify_mode in ("shadow", "gate") else "shadow"
            cmd.extend(["--reading-spec", str(spec_file), "--verify-mode", mode])
            if new_measures_mode in ("shadow", "gate"):
                cmd.extend(["--new-measures-mode", new_measures_mode])
        try:
            proc = subprocess.run(
                cmd,
                cwd=str(work),
                env=_clean_env(work),
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=timeout_seconds,
            )
        except subprocess.TimeoutExpired:
            return {
                "ok": False,
                "error": f"CAD 建模或回读验证超时（>{timeout_seconds}s），请简化高复杂度网格/扫掠或检查布尔几何。",
                "stdout": "",
                "stderr": "",
                "elapsed_ms": round((time.monotonic() - started) * 1000),
            }

        elapsed_ms = round((time.monotonic() - started) * 1000)
        stdout = (proc.stdout or "")[-4000:]
        stderr = (proc.stderr or "")[-4000:]
        if proc.returncode != 0:
            err_lines = [line for line in stderr.strip().splitlines() if line.strip()]
            summary = err_lines[-1] if err_lines else f"build_cad.py 退出码 {proc.returncode}"
            return {
                "ok": False,
                "error": summary,
                "stdout": stdout,
                "stderr": stderr,
                "elapsed_ms": elapsed_ms,
            }

        validation_path = out_dir / "validation.json"
        if not validation_path.is_file():
            return {
                "ok": False,
                "error": "未生成 validation.json 验收文件",
                "stdout": stdout,
                "stderr": stderr,
                "elapsed_ms": elapsed_ms,
            }
        validation = json.loads(validation_path.read_text(encoding="utf-8"))
        step_path = out_dir / validation["step"]
        html_path = out_dir / validation["html"]
        step_bytes = step_path.read_bytes()
        html_bytes = html_path.read_bytes()
        step_sha = hashlib.sha256(step_bytes).hexdigest()
        html_sha = hashlib.sha256(html_bytes).hexdigest()
        if step_sha != validation.get("step_sha256"):
            return {
                "ok": False,
                "error": "生成的 STEP 文件 SHA-256 与 validation.json 不一致",
                "stdout": stdout,
                "stderr": stderr,
                "elapsed_ms": elapsed_ms,
            }

        return {
            "ok": True,
            "product": step_path.stem,
            "step_filename": step_path.name,
            "html_filename": html_path.name,
            "step_sha256": step_sha,
            "html_sha256": html_sha,
            "step_bytes_len": len(step_bytes),
            "html_bytes_len": len(html_bytes),
            "step_b64": base64.b64encode(step_bytes).decode("ascii"),
            "html_b64": base64.b64encode(html_bytes).decode("ascii"),
            "validation": validation,
            "stdout": stdout,
            "elapsed_ms": elapsed_ms,
        }
