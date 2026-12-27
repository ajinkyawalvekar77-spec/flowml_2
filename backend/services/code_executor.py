"""Execute user-authored Python only inside a digest-pinned Docker worker."""

import ast
import os
import json
import time
import uuid
import shutil
import re
import tempfile
import threading
import subprocess
from dataclasses import dataclass
from typing import Dict, Any, Optional, List

from services.store import StoreBackend, get_store

# ── Security Configuration ───────────────────────────────────────────────────
ALLOWED_ROOT_MODULES = {
    "numpy", "np",
    "pandas", "pd",
    "sklearn", "scikit-learn",
    "matplotlib", "plt",
    "math", "json", "random", "re",
    "datetime", "collections", "itertools",
}

BLOCKED_MODULES = {
    "socket", "http", "urllib", "requests", "aiohttp", "ftplib", "telnetlib",
    "subprocess", "multiprocessing", "threading", "pty", "shutil",
    "ctypes", "pickle", "marshal", "builtins", "importlib",
    "webbrowser", "smtplib", "imaplib", "poplib"
}

BLOCKED_CALLS = {
    "eval", "exec", "compile", "__import__", "input"
}

@dataclass
class ActiveCodeRun:
    owner_uid: str
    process: subprocess.Popen
    docker_bin: str
    container_name: str


_IMAGE_DIGEST_PATTERN = re.compile(
    r"(?:sha256:[0-9a-f]{64}|[A-Za-z0-9._:/-]+@sha256:[0-9a-f]{64})\Z"
)

# In-flight Docker workers for owner-checked cancellation.
_ACTIVE_CODE_PROCESSES: Dict[str, ActiveCodeRun] = {}
_ACTIVE_LOCK = threading.Lock()


def get_secure_worker_config() -> tuple[Optional[str], Optional[str], Optional[str]]:
    """Return Docker executable/image or a safe reason execution is unavailable."""
    if os.getenv("FORCE_DOCKER", "0") != "1":
        return None, None, "Secure Python execution is not enabled."

    docker_bin = shutil.which("docker")
    if not docker_bin:
        return None, None, "Secure Python execution requires an available Docker runtime."

    worker_image = os.getenv("DOCKER_WORKER_IMAGE", "").strip()
    if not _IMAGE_DIGEST_PATTERN.fullmatch(worker_image):
        return (
            None,
            None,
            "Secure Python execution requires DOCKER_WORKER_IMAGE pinned to an immutable SHA-256 digest.",
        )

    return docker_bin, worker_image, None


def secure_worker_configured() -> bool:
    docker_bin, worker_image, error = get_secure_worker_config()
    return bool(docker_bin and worker_image and not error)


def validate_code_security(code: str) -> Optional[str]:
    """
    Analyzes Python AST to catch unauthorized network, subprocess,
    or internal secret access before any execution occurs.
    Returns error string if unsafe, None if clean.
    """
    try:
        tree = ast.parse(code)
    except SyntaxError as e:
        return f"Syntax Error: {e}"

    for node in ast.walk(tree):
        # 1. Check imports
        if isinstance(node, ast.Import):
            for alias in node.names:
                root_pkg = alias.name.split(".")[0]
                if root_pkg in BLOCKED_MODULES:
                    return f"Security Violation: Import of '{root_pkg}' is forbidden (network/system operations prohibited)."
                if root_pkg not in ALLOWED_ROOT_MODULES:
                    return f"Security Violation: Package '{root_pkg}' is not in the allowed libraries list (numpy, pandas, matplotlib, scikit-learn)."

        elif isinstance(node, ast.ImportFrom):
            if node.module:
                root_pkg = node.module.split(".")[0]
                if root_pkg in BLOCKED_MODULES:
                    return f"Security Violation: Import from '{root_pkg}' is forbidden."
                if root_pkg not in ALLOWED_ROOT_MODULES:
                    return f"Security Violation: Package '{root_pkg}' is not in the allowed libraries list."

        # 2. Check forbidden function calls
        elif isinstance(node, ast.Call):
            func = node.func
            if isinstance(func, ast.Name) and func.id in BLOCKED_CALLS:
                return f"Security Violation: Call to built-in '{func.id}' is forbidden."

        # 3. Check access to os.system, os.popen, os.environ, etc.
        elif isinstance(node, ast.Attribute):
            if node.attr in {"system", "popen", "spawn", "environ", "getenv"}:
                return f"Security Violation: Access to system environment or process execution via '{node.attr}' is prohibited."
            if node.attr.startswith("__") and node.attr.endswith("__") and node.attr not in {"__name__", "__doc__"}:
                return f"Security Violation: Access to dunder attribute '{node.attr}' is prohibited."

    return None


def _terminate_docker_worker(
    docker_bin: str,
    container_name: str,
    proc: subprocess.Popen,
) -> bool:
    """Stop the container itself before terminating its Docker client process."""
    try:
        result = subprocess.run(
            [docker_bin, "kill", container_name],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=5,
            check=False,
        )
        stopped = result.returncode == 0
    except (OSError, subprocess.SubprocessError):
        stopped = False

    if proc.poll() is None:
        try:
            proc.kill()
        except OSError:
            pass
    return stopped


def execute_python_code(
    uid: str,
    code: str,
    input_dataset_id: Optional[str] = None,
    timeout_seconds: int = 10,
    memory_limit_mb: int = 256,
    input_data_path: Optional[str] = None,
    store: Optional[StoreBackend] = None,
) -> Dict[str, Any]:
    """
    Executes Python user code in an isolated worker process.
    Guarantees zero execution inside the main FastAPI process.
    """
    run_id = f"crun_{uuid.uuid4().hex[:12]}"
    start_time = time.time()

    # Step 1: Pre-execution AST validation
    security_err = validate_code_security(code)
    if security_err:
        return {
            "run_id": run_id,
            "status": "failed",
            "stdout": "",
            "stderr": security_err,
            "traceback": security_err,
            "duration_ms": int((time.time() - start_time) * 1000),
            "plots": [],
            "output_preview": None,
            "error_type": "SecurityViolation",
        }

    docker_bin, worker_image, worker_error = get_secure_worker_config()
    if worker_error or not docker_bin or not worker_image:
        return {
            "run_id": run_id,
            "status": "failed",
            "stdout": "",
            "stderr": worker_error or "Secure Python execution is unavailable.",
            "traceback": None,
            "duration_ms": int((time.time() - start_time) * 1000),
            "plots": [],
            "output_preview": None,
            "error_type": "SandboxUnavailable",
        }

    # Step 2: Prepare an isolated Docker worker directory.
    store = store or get_store()
    sandbox_dir = tempfile.mkdtemp(prefix=f"flowml_box_{run_id}_")

    resolved_input_path = input_data_path
    if not resolved_input_path and input_dataset_id:
        try:
            resolved_input_path = store.get_dataset_path(uid, input_dataset_id)
        except Exception as e:
            shutil.rmtree(sandbox_dir, ignore_errors=True)
            return {
                "run_id": run_id,
                "status": "failed",
                "stdout": "",
                "stderr": f"Failed to locate input dataset: {e}",
                "traceback": str(e),
                "duration_ms": 0,
                "plots": [],
                "output_preview": None,
            }

    container_input_path = None
    if resolved_input_path and os.path.isfile(resolved_input_path):
        input_extension = os.path.splitext(resolved_input_path)[1].lower()
        if input_extension not in {".csv", ".xls", ".xlsx"}:
            shutil.rmtree(sandbox_dir, ignore_errors=True)
            return {
                "run_id": run_id,
                "status": "failed",
                "stdout": "",
                "stderr": "Input dataset format is not supported by the isolated worker.",
                "traceback": None,
                "duration_ms": int((time.time() - start_time) * 1000),
                "plots": [],
                "output_preview": None,
                "error_type": "InvalidInput",
            }
        container_input_path = f"/data/input{input_extension}"

    spec = {
        "run_id": run_id,
        "code": code,
        "input_data_path": container_input_path,
        "output_data_dir": "/sandbox",
    }

    spec_file = os.path.join(sandbox_dir, "input_spec.json")
    result_file = os.path.join(sandbox_dir, "output_result.json")

    with open(spec_file, "w", encoding="utf-8") as f:
        json.dump(spec, f)

    runner_script = os.path.abspath(
        os.path.join(os.path.dirname(__file__), "sandbox_runner.py")
    )

    # Step 3: Launch the pinned, isolated Docker worker. There is no host fallback.
    proc = None
    container_name = f"flowml-{run_id}"
    killed_reason = None
    worker_start_error = None
    stdout_data = ""
    stderr_data = ""
    try:
        cmd = [
            docker_bin, "run", "--rm", "--init",
            "--name", container_name,
            "--network", "none",
            "--read-only",
            "--cap-drop=ALL",
            "--security-opt=no-new-privileges:true",
            "--tmpfs", "/tmp:rw,noexec,nosuid,nodev,size=64m",
            "--user", "1000:1000",
            "--cpus", "1.0",
            "-m", f"{memory_limit_mb}m",
            "--memory-swap", f"{memory_limit_mb}m",
            "--pids-limit", "64",
            "-v", f"{sandbox_dir}:/sandbox:rw",
            "-v", f"{runner_script}:/app/sandbox_runner.py:ro",
        ]
        if container_input_path:
            cmd.extend(["-v", f"{resolved_input_path}:{container_input_path}:ro"])

        cmd.extend([
            worker_image,
            "python", "/app/sandbox_runner.py",
            "/sandbox/input_spec.json",
            "/sandbox/output_result.json"
        ])

        proc = subprocess.Popen(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            cwd=sandbox_dir,
        )

        with _ACTIVE_LOCK:
            _ACTIVE_CODE_PROCESSES[run_id] = ActiveCodeRun(
                owner_uid=uid,
                process=proc,
                docker_bin=docker_bin,
                container_name=container_name,
            )

        # Docker enforces the container memory limit; the API enforces wall time.
        poll_interval = 0.05
        max_polls = int(timeout_seconds / poll_interval)

        for _ in range(max_polls):
            if proc.poll() is not None:
                break

            time.sleep(poll_interval)
        else:
            if proc.poll() is None:
                killed_reason = f"TimeoutError: Execution exceeded {timeout_seconds}s time limit. Process terminated."
                _terminate_docker_worker(docker_bin, container_name, proc)

        try:
            stdout_data, stderr_data = proc.communicate(timeout=2)
        except subprocess.TimeoutExpired:
            _terminate_docker_worker(docker_bin, container_name, proc)
            stdout_data, stderr_data = proc.communicate()

    except OSError:
        worker_start_error = "Unable to start the isolated Python worker."

    finally:
        with _ACTIVE_LOCK:
            _ACTIVE_CODE_PROCESSES.pop(run_id, None)

    # Step 5: Parse results or construct killed report
    res_data = None
    if os.path.exists(result_file):
        try:
            with open(result_file, "r", encoding="utf-8") as f:
                res_data = json.load(f)
        except (OSError, json.JSONDecodeError, TypeError):
            pass

    if worker_start_error:
        final_result = {
            "run_id": run_id,
            "status": "failed",
            "stdout": "",
            "stderr": worker_start_error,
            "traceback": None,
            "duration_ms": int((time.time() - start_time) * 1000),
            "plots": [],
            "output_preview": None,
            "output_df": None,
            "error_type": "SandboxUnavailable",
        }
    elif killed_reason:
        final_result = {
            "run_id": run_id,
            "status": "failed",
            "stdout": stdout_data[:10000],
            "stderr": killed_reason,
            "traceback": killed_reason,
            "duration_ms": int((time.time() - start_time) * 1000),
            "plots": [],
            "output_preview": None,
            "output_df": None,
            "error_type": "Killed" if "Memory" in killed_reason else "Timeout",
        }
    elif proc is not None and proc.returncode != 0 and not res_data:
        final_result = {
            "run_id": run_id,
            "status": "failed",
            "stdout": "",
            "stderr": "The isolated Python worker could not complete the execution.",
            "traceback": None,
            "duration_ms": int((time.time() - start_time) * 1000),
            "plots": [],
            "output_preview": None,
            "output_df": None,
            "error_type": "SandboxUnavailable",
        }
    elif res_data:
        output_df_loaded = None
        out_csv = os.path.join(sandbox_dir, "output_transformed.csv")
        if res_data.get("output_csv_path") and os.path.exists(out_csv):
            try:
                import pandas as pd
                output_df_loaded = pd.read_csv(out_csv)
            except Exception:
                pass

        final_result = {
            "run_id": run_id,
            "status": res_data.get("status", "completed"),
            "stdout": res_data.get("stdout", ""),
            "stderr": res_data.get("stderr", ""),
            "traceback": res_data.get("traceback"),
            "duration_ms": res_data.get("duration_ms", int((time.time() - start_time) * 1000)),
            "plots": res_data.get("plots", []),
            "output_preview": res_data.get("output_preview"),
            "output_df": output_df_loaded,
            "error_type": res_data.get("error_type", "ExecutionError" if res_data.get("status") == "failed" else None),
        }
    else:
        final_result = {
            "run_id": run_id,
            "status": "failed",
            "stdout": stdout_data[:10000],
            "stderr": stderr_data[:10000] or "Process terminated without output.",
            "traceback": stderr_data[:10000],
            "duration_ms": int((time.time() - start_time) * 1000),
            "plots": [],
            "output_preview": None,
            "output_df": None,
            "error_type": "Killed",
        }

    # Save execution run record in user's store
    _save_run_history(uid, run_id, code, final_result, store)

    # Cleanup temp sandbox directory
    shutil.rmtree(sandbox_dir, ignore_errors=True)

    return final_result


def stop_code_run(run_id: str, uid: str) -> bool:
    """Stops an active Docker worker only when the caller owns its run."""
    with _ACTIVE_LOCK:
        active_run = _ACTIVE_CODE_PROCESSES.get(run_id)
        if not active_run or active_run.owner_uid != uid:
            return False

    return _terminate_docker_worker(
        active_run.docker_bin,
        active_run.container_name,
        active_run.process,
    )


def _save_run_history(
    uid: str,
    run_id: str,
    code: str,
    result: Dict[str, Any],
    store: Optional[StoreBackend] = None,
):
    """Persists code execution metadata in user storage."""
    try:
        store = store or get_store()
        runs_dir = store.code_runs_path(uid)
        os.makedirs(runs_dir, exist_ok=True)
        rec = {
            "run_id": run_id,
            "code": code[:2000],
            "status": result.get("status"),
            "duration_ms": result.get("duration_ms"),
            "created_at": time.strftime("%Y-%m-%d %H:%M:%S"),
            "has_plots": len(result.get("plots", [])) > 0,
            "has_preview": result.get("output_preview") is not None,
        }
        with open(os.path.join(runs_dir, f"{run_id}.json"), "w", encoding="utf-8") as f:
            json.dump(rec, f, indent=2)
    except Exception:
        pass


def get_code_history(uid: str, store: Optional[StoreBackend] = None) -> List[Dict[str, Any]]:
    """Retrieves list of past Python code runs for user."""
    history = []
    try:
        store = store or get_store()
        runs_dir = store.code_runs_path(uid)
        if os.path.exists(runs_dir):
            for fname in sorted(os.listdir(runs_dir), reverse=True):
                if fname.endswith(".json"):
                    try:
                        with open(os.path.join(runs_dir, fname), "r", encoding="utf-8") as f:
                            history.append(json.load(f))
                    except Exception:
                        pass
    except Exception:
        pass
    return history
