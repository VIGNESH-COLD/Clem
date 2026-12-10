"""Compile and run a user-selected local source file after confirmation."""
import json
import os
from concurrent.futures import CancelledError
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
from assistant.tools.execution_manager import run_bounded
from assistant.tools.registry import ToolErrorResult


def _downloaded(path):
    try:
        zone = Path(str(path) + ":Zone.Identifier").read_text(errors="replace")
    except FileNotFoundError:
        return False
    return bool(re.search(r"^ZoneId=[34]\s*$", zone, re.M | re.I))


def run_source(source, *, check_project_input=None, cancelled=None):
    source = Path(source).resolve(strict=True)
    inputs = [source]
    if check_project_input is not None:
        inputs.extend(sorted(path for path in source.parent.glob("*.java") if path != source))
    for path in inputs:
        if check_project_input is not None:
            check_project_input(path)
        if path.resolve(strict=True) != path:
            return ToolErrorResult("Error: Project source resolves outside its declared location.", "security")
        if os.name == "nt" and _downloaded(path):
            return ToolErrorResult("Error: Windows marked this source as downloaded from an untrusted zone.", "security")
    suffix = source.suffix.lower()
    with tempfile.TemporaryDirectory() as tmp:
        binary = str(Path(tmp) / "program.exe")
        commands = []
        if suffix == ".java":
            content = source.read_text(encoding="utf-8-sig")
            package = re.search(r"^\s*package\s+([\w.]+)\s*;", content, re.M)
            main_method = re.search(r"\bstatic\s+(?:public\s+)?void\s+main\s*\(", content)
            classes = list(re.finditer(r"\b(?:class|record|enum)\s+([A-Za-z_$][\w$]*)", content[:main_method.start()] if main_method else ""))
            main_name = classes[-1][1] if classes else source.stem
            main = (package[1] + "." if package else "") + main_name
            compiler = ["javac", "-proc:none", "-d", tmp]
            if check_project_input is not None:
                compiler += ["-classpath", tmp, "-sourcepath", tmp]
            commands = [[*compiler, *map(str, inputs)], ["java", "-cp", tmp, main]]
        elif suffix in {".cpp", ".cc", ".cxx", ".c"}:
            commands = [["gcc" if suffix == ".c" else "g++", str(source), "-o", binary], [binary]]
        elif suffix in {".py", ".js"}:
            commands = [[sys.executable, "-I", str(source)] if suffix == ".py" else ["node", str(source)]]
        else:
            return ToolErrorResult("Error: Unsupported source extension.", "validation")
        results = []
        env = {k: v for k, v in os.environ.items() if k.upper() in {"SYSTEMROOT","WINDIR","PATH","TEMP","TMP","COMSPEC"}}
        for argv in commands:
            executable = argv[0] if os.path.isabs(argv[0]) else shutil.which(argv[0] + ".exe", path=os.environ.get("PATH", ""))
            if argv[0] in {"javac", "java"} and executable and "javapath" in Path(executable).parts:
                root = Path(os.environ["ProgramFiles"]) / "Java"
                candidates = sorted(root.glob("jdk-*/bin/" + argv[0] + ".exe"), reverse=True)
                if candidates:
                    executable = str(candidates[0])
            if not executable:
                return ToolErrorResult("Error: Missing runtime or compiler: " + argv[0], "missing_resource")
            try:
                result = run_bounded([executable, *argv[1:]], cwd=source.parent, env=env, timeout=30, cancelled=cancelled)
            except CancelledError as error:
                return ToolErrorResult("Error: Source execution cancelled.", "cancellation", error)
            except subprocess.TimeoutExpired as error:
                return ToolErrorResult("Error: Process timed out.", "timeout", error)
            except Exception as error:
                return ToolErrorResult(
                    "Error: Process isolation or launch failed: " + type(error).__name__, "uncertain", error)
            results.append(dict(phase="compile" if len(commands) > 1 and not results else "run",
                                command=argv, working_directory=str(source.parent), success=result.returncode == 0,
                                exit_code=result.returncode, stdout=result.stdout, stderr=result.stderr))
            if result.returncode:
                return "Error: " + json.dumps(results)
        return json.dumps(results)


def java_entry(root):
    root = Path(root).resolve(strict=True)
    candidates = [p for p in (root / "Main.java", root / "src" / "Main.java") if p.is_file()]
    if len(candidates) != 1:
        return None
    entry = candidates[0].resolve(strict=True)
    return entry if entry.is_relative_to(root) else None


def register_code_tools(registry):
    @registry.tool(explicit_only=True, risk="confirm", path_args=("path",), desktop_args=("path",))
    def run_local_source(path: str) -> str:
        """Compile and run the selected file with the user's Windows permissions."""
        return run_source(path, cancelled=registry.cancellation.get())

    @registry.tool(explicit_only=True, risk="confirm", path_args=("path",), desktop_args=("path",))
    def run_java_project(path: str) -> str:
        """Run a plain Java project with an unambiguous Main.java entry point."""
        root = Path(path)
        entry = java_entry(root)
        if entry is None:
            return ToolErrorResult("Error: Specify a contained, unambiguous entry file such as Desktop/MyProject/src/Main.java.", "validation")
        def check_input(source):
            registry.resolve_tool_path("run_java_project", "path", str(source))

        return run_source(entry, check_project_input=check_input, cancelled=registry.cancellation.get())
