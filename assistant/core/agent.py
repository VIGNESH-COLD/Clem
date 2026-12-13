"""Bounded text-only tool calling loop."""

from typing import Protocol, Any, Callable
import logging
import json
import re
from html import unescape
from pathlib import Path
from time import perf_counter

from assistant.core.task_engine import last_execution, run_direct_action, run_task
from assistant.core.task_failure import SOURCE_EXECUTION_TOOLS, process_rows
from assistant.core.prompts import SYSTEM_PROMPT
from assistant.core.desktop_plan import make_plan, preview, execute_plan
from assistant.core.reminders import handle_reminder
from assistant.security.policy import PolicyError
from assistant.tools.terminal_manager import terminal_request
from assistant.tools.registry import RequestExecution, ToolRegistry

_SOURCE_FILLER = (
    r"(?:(?:the|my)\s+(?:(?:python|java|javascript|js|c\+\+|cpp|c)\s+)?"
    r"(?:script|file|program|source(?:\s+file)?)\s+(?:(?:at|in|from)\s+)?)?"
)
_TAINTED_READ_TOOLS = frozenset({
    "web_search", "fetch_page", "browse_page", "read_text_file", "read_pdf_text",
    "find_files", "search_text_in_files", "list_folder", "list_folder_details",
    "find_duplicate_files", "environment_diagnostics",
})
_TAINTED_CONFIRM_TOOLS = frozenset({
    "create_folder", "create_text_file", "edit_text_file", "copy_file",
    "capture_desktop_screenshot", "run_local_source", "run_java_project",
    "fetch_page", "browse_page",
})
_TAINT_CONTINUATION_RE = re.compile(
    r"\b(?:create|write|edit|patch|fix|save|build|generate|make|run|execute|compile|test|set up|setup|compare|research)\b",
    re.I,
)

logger = logging.getLogger("clem")


class ChatClient(Protocol):
    def chat(self, messages: list[dict], tools: list[dict], *, stream: bool = False) -> Any: ...


class Agent:
    def __init__(self, llm: ChatClient, registry: ToolRegistry, max_iterations: int = 6, memory=None, *, route_intent=False, reminders=None):
        if not 1 <= max_iterations <= 6:
            raise ValueError("Iterations must be between 1 and 6")
        self.llm = llm
        self.registry = registry
        self.max_iterations = max_iterations
        self.memory = memory
        self.reminders = reminders
        self.pending_desktop_plan = None
        self.pending_visual_plan = False
        self.previous_task = None
        self.previous_targets = {}
        self.last_task_state = None
        self.last_request_execution = None
        self.previous_program_result = None
        self.route_intent = route_intent
        self.messages = [{"role": "system", "content": SYSTEM_PROMPT}]

    def clear_chat(self):
        self.messages[:] = self.messages[:1]
        self.pending_desktop_plan = None
        self.previous_task = None
        self.previous_targets.clear()
        self.registry.last_opened_app = None
        self.last_task_state = None
        self.last_request_execution = None
        self.previous_program_result = None

    def reply(self, text: str, on_text: Callable[[str], None] | None = None, cancelled: Callable[[], bool] = lambda: False,
              *, on_progress: Callable[[str], None] | None = None) -> str:
        token = self.registry.cancellation.set(cancelled)
        execution = RequestExecution(text)
        execution_token = self.registry.execution.set(execution)
        progress_token = self.registry.progress.set(on_progress)
        self.last_task_state = None
        try:
            result = self._reply(text, on_text, cancelled)
            if cancelled():
                self.pending_desktop_plan = None
                if self.last_task_state and result.endswith("Request cancelled."):
                    return result
                return "Request cancelled."
            return result
        finally:
            execution.cancelled = cancelled()
            if execution.targets:
                self.previous_targets = execution.targets.copy()
            for call in reversed(execution.calls):
                if call.name in SOURCE_EXECUTION_TOOLS:
                    rows = process_rows(call.result)
                    self.previous_program_result = rows[-1] if rows else None
                    break
            self.last_request_execution = execution
            self.registry.execution.reset(execution_token)
            self.registry.progress.reset(progress_token)
            self.registry.cancellation.reset(token)

    def _execute_recoverable_write(self, tool_name: str, args: dict, text: str, cancelled: Callable[[], bool]) -> str:
        if self.llm is not None and self.registry._policy is not None and any(
            s["name"] == tool_name for s in self.registry.planning_schemas()
        ):
            try:
                resolved = self.registry.resolve_tool_path(tool_name, "path", args["path"])
            except PolicyError:
                resolved = None
            if resolved is not None and not resolved.parent.exists():
                result = run_direct_action(tool_name, args, text, self.llm, self.registry, cancelled)
                self.previous_task = text
                self.last_task_state = last_execution.get()
                return result
        return self.registry.execute(tool_name, args)

    def _run_task(self, text, cancelled, *, routing=False):
        request = text
        if self.previous_task or self.previous_targets:
            request = json.dumps({"previous_request_for_reference_only": self.previous_task,
                                  "previous_targets_for_reference_only": self.previous_targets,
                                  "current_request": text})
        result = run_task(request, self.llm, self.registry, cancelled, routing=routing)
        if result is None:
            return None
        self.previous_task = text
        self.last_task_state = last_execution.get()
        return result

    def _reply(self, text: str, on_text: Callable[[str], None] | None, cancelled: Callable[[], bool]) -> str:
        if cancelled():
            return "Request cancelled."
        if self.reminders is not None:
            reminder_result = handle_reminder(text, self.reminders)
            if reminder_result is not None:
                return reminder_result
        normalized = text.strip().casefold().rstrip(".!?")
        protocol = re.match(r"^(?:(?:visual )?desktop task|steps|task|desktop workflow|operate (?:my |the )?computer)\s*:", normalized)
        control = normalized in {"run desktop plan", "cancel desktop plan"}
        if not control:
            self.pending_desktop_plan = None
        if normalized in {"what was the output", "what was the program output", "show the last program output"}:
            row = self.previous_program_result
            if row is None:
                return "No captured program output is available in this conversation."
            return f"Exit code: {row['exit_code']}\nstdout:\n{row['stdout']}\nstderr:\n{row['stderr']}"
        if self.memory is not None:
            command = re.fullmatch(r"(remember|forget)(?: that)?\s+(.+)", text.strip(), re.I | re.S)
            if command:
                return self.registry.execute(command[1].lower(), {"fact": command[2].strip()})
            if text.strip().casefold().rstrip("?.!") in {"recall", "list memories", "what do you remember", "what do you remember about me"}:
                return self.registry.execute("recall", {})
            recall_query = re.fullmatch(r"recall\s+(.+)", text.strip().rstrip("?.!"), re.I)
            if recall_query:
                matches = self.memory.matching(recall_query[1])
                return ("You told me: " + "\n".join(matches)) if matches else "No matching saved fact."
            # Return relevant facts directly: saved text cannot instruct the model or authorize actions.
            if re.match(r"(?:what|when|where|who|which)\b", text.strip(), re.I):
                matches = self.memory.matching(text)
                if matches:
                    return "You told me: " + "\n".join(matches)
        direct_app = self.registry.match_direct_app(text)
        if direct_app is not None:
            start = perf_counter()
            result = self.registry.execute("open_app", {"name": direct_app})
            logger.info("Direct app request completed in %.3fs", perf_counter() - start)
            self.messages.extend([{"role": "user", "content": text}, {"role": "assistant", "content": result}])
            return result
        objective = re.fullmatch(r"operate (?:my |the )?computer\s*:\s*(.+)", text.strip(), re.I | re.S)
        if objective and self.registry.is_explicit_only("operate_computer"):
            return self.registry.execute("operate_computer", {"objective": objective[1]})
        if normalized in {"inspect integrated terminal", "check vs code terminal"} and self.registry.is_explicit_only("inspect_vscode_terminal"):
            return self.registry.execute("inspect_vscode_terminal", {})
        if normalized in {"list launched apps", "list launched processes"} and self.registry.is_explicit_only("list_launched_apps"):
            return self.registry.execute("list_launched_apps", {})
        windows = re.fullmatch(r"(?:list|show) windows (?:for|of|in) (.+?)[.!]?", text.strip(), re.I)
        if windows and self.registry.is_explicit_only("list_app_windows"):
            return self.registry.execute("list_app_windows", {"name": windows[1]})
        project_open = re.fullmatch(r"open (?:my |the )?project (.+?) in (?:vs code|vscode|visual studio code)[.!]?", text.strip(), re.I)
        if project_open and self.registry.is_explicit_only("open_project_folder"):
            return self.registry.execute("open_project_folder", {"path": project_open[1]})
        if normalized in {"environment diagnostics", "check environment", "check dependencies"} and self.registry.is_explicit_only("environment_diagnostics"):
            return self.registry.execute("environment_diagnostics", {})
        inventory = re.fullmatch(
            r"(?:please )?(?:list|show|tell|give)(?: me)?\s+(?:all\s+)?(?:the\s+|my\s+)?"
            r"(?:installed\s+)?(?:applications|apps|programs)(?:\s+installed)?"
            r"(?:\s+(?:on|in)\s+(?:(?:my|the|this)\s+)?(?:computer|pc|laptop|system|sytem))?",
            normalized.partition(",")[0].strip())
        if inventory and self.registry.is_explicit_only("list_installed_apps"):
            return self.registry.execute("list_installed_apps", {})
        if normalized == "run desktop plan":
            plan = self.pending_desktop_plan
            visual = self.pending_visual_plan
            self.pending_desktop_plan = None
            if plan is None:
                return "There is no pending desktop plan. Say Desktop task followed by your request."
            return execute_plan(plan, self.registry, cancelled, visual=visual)
        if normalized == "cancel desktop plan":
            self.pending_desktop_plan = None
            return "Desktop plan cancelled."
        generic = re.fullmatch(r"(?:task|desktop workflow)\s*:\s*(.+)", text.strip(), re.I | re.S)
        if generic:
            return self._run_task(generic[1], cancelled)
        process_request = re.fullmatch(r"(monitor|terminate) (.+?)[.!]?", text.strip(), re.I)
        if process_request:
            tool = process_request[1].lower() + "_app"
            if self.registry.is_explicit_only(tool):
                return self.registry.execute(tool, {"name": process_request[2]})
        search = re.fullmatch(
            r"(?:please\s+)?open\s+(?:google\s+)?chrome[, ]+(?:and\s+)?search\s+(?:the\s+web\s+)?(?:for\s+)?(.+?)\s+and\s+open\s+(a\s+relevant|the\s+first)\s+result[.!]?",
            text.strip(),
            re.I,
        )
        if search and self.registry.has_tool("browse_page"):
            result = self.registry.execute("browse_page", {"action": "search", "target": search[1]})
            if result.startswith("Error:") or cancelled():
                return result
            if "relevant" in search[2].casefold():
                return self.registry.execute("browse_page", {"action": "relevant", "target": search[1]})
            return self.registry.execute("browse_page", {"action": "result", "target": "1"})
        screenshot = re.fullmatch(r"browser screenshot (.+\.png)", text.strip(), re.I)
        if screenshot and self.registry.is_explicit_only("browser_screenshot"):
            return self.registry.execute("browser_screenshot", {"path": screenshot[1]})
        browse = re.fullmatch(r"browser (visit|search|read|result|link|button|submit|fill)(?: (.+))?", text.strip(), re.I)
        if browse and self.registry.has_tool("browse_page"):
            action = browse[1].lower()
            target = browse[2] or ""
            if action in {"visit", "search", "read", "result"}:
                return self.registry.execute("browse_page", {"action": action, "target": target})
            target, separator, value = target.partition(" with ") if action == "fill" else (target, "", "")
            if action == "fill" and not separator:
                return "Specify the field label followed by ' with ' and the value."
            return self.registry.execute("interact_with_page", {"action": action, "target": target, "value": value})
        java_project = re.fullmatch(r"run (?:my |the )?(?:existing )?java project(?: (?:at |in )?(.+?))?[.!]?", text.strip(), re.I)
        if java_project and self.registry.is_explicit_only("run_java_project"):
            if not java_project[1]:
                return "Which project folder should I run? For example, run Java project Desktop/MyProject."
            return self.registry.execute("run_java_project", {"path": java_project[1]})
        editor_run = re.fullmatch(
            rf"(?:run|execute|compile and run)\s+{_SOURCE_FILLER}(.+?\.(?:py|java|js|c|cc|cpp|cxx))\s+in\s+vs\s*code[.!]?",
            text.strip(), re.I,
        )
        if editor_run and self.registry.is_explicit_only("run_editor_source") and not re.search(r"\s+(?:and|then)\s+", editor_run[1], re.I):
            return self.registry.execute("run_editor_source", {"path": editor_run[1].strip().strip('"').strip("'")})
        source_run = re.fullmatch(
            rf"(?:run|execute|compile and run)\s+{_SOURCE_FILLER}(.+?\.(?:py|java|js|c|cc|cpp|cxx))[.!]?",
            text.strip(), re.I,
        )
        if source_run and self.registry.is_explicit_only("run_local_source") and not re.search(r"\s+(?:and|then)\s+", source_run[1], re.I):
            return self.registry.execute("run_local_source", {"path": source_run[1].strip().strip('"').strip("'")})
        install = re.fullmatch(r"install ([a-zA-Z0-9][\w.-]*?) (?:using|with) pip[.!]?", text.strip(), re.I)
        if install and self.registry.is_explicit_only("install_python_package"):
            return self.registry.execute("install_python_package", {"package": install[1]})
        terminal = terminal_request(text)
        if terminal and self.registry.is_explicit_only('terminal_action'):
            return self.registry.execute('terminal_action', terminal)
        desktop_task = re.fullmatch(r"(visual\s+)?desktop task\s*:?\s+(.+)", text.strip(), re.I | re.S)
        if desktop_task:
            try:
                visual = bool(desktop_task.group(1))
                apps = self.registry.available_app_names()
                if visual:
                    apps &= {"notepad", "calculator"}
                    if not self.registry.is_explicit_only("visual_check"):
                        return "Visual verification is unavailable."
                plan = make_plan(self.llm, desktop_task.group(2), apps)
                if cancelled():
                    return "Request cancelled."
                self.pending_desktop_plan = plan
                self.pending_visual_plan = visual
                mode = "Visual desktop plan" if visual else "Desktop plan"
                return mode + " (nothing executed yet):\n" + preview(plan) + "\nSay Run desktop plan to proceed, or Cancel desktop plan."
            except Exception:
                return "I couldn't produce a supported desktop plan. Try opening apps, arranging windows, or writing a note in Notepad."
        if len(self.messages) > 21:
            self.messages[:] = self.messages[:1] + self.messages[-20:]
        google = re.fullmatch(r"(?:search google for|google search for|search on google for|open google and search for|open google and search)\s+(.+)", text.strip(), re.I)
        browser = re.fullmatch(
            r"(?:please\s+)?open\s+(?:google\s+)?chrome[, ]+(?:and\s+)?(?:search(?:\s+the\s+web)?(?:\s+for)?|visit|go\s+to|open)\s+(.+?)[.!]?",
            text.strip(),
            re.I,
        )
        if browser and self.registry.is_explicit_only("open_chrome_target"):
            return self.registry.execute("open_chrome_target", {"target": browser.group(1)})
        if google and self.registry.is_explicit_only("open_google_search"):
            return self.registry.execute("open_google_search", {"query": google.group(1)})
        url = re.fullmatch(r"(?:please )?open\s+(https?://\S+)", text.strip(), re.I)
        if url and self.registry.is_explicit_only("open_requested_website"):
            return self.registry.execute("open_requested_website", {"url": url.group(1)})
        # Resolve simple Desktop folder commands before model routing can select a file or editor tool.
        folder_command = re.fullmatch(
            r"(open|delete|remove|recycle) (?:the |my )?(?:(folder) )?([\w .()'-]+?)(?: (?:on|in) (?:my |the )?desktop)?[.!]?",
            text.strip(), re.I)
        if folder_command:
            verb, explicit_folder, raw_name = folder_command.groups()
            name = raw_name.strip().removeprefix("(").removesuffix(")").strip()
            if verb.casefold() in {"delete", "remove", "recycle"} and name.casefold() in {"desktop", "documents", "downloads", "pictures"} and any(
                schema["function"]["name"] == "delete_folder" for schema in self.registry.get_tool_schemas()
            ):
                return self.registry.execute("delete_folder", {"path": name})
            if name and name.casefold() != "desktop" and name not in {".", ".."}:
                path = f"Desktop/{name}"
                if verb.casefold() == "open" and explicit_folder and self.registry.is_explicit_only("open_requested_file"):
                    return self.registry.execute("open_requested_file", {"path": path})
                if verb.casefold() in {"delete", "remove", "recycle"} and any(
                    schema["function"]["name"] == "delete_folder" for schema in self.registry.get_tool_schemas()
                ):
                    if explicit_folder:
                        return self.registry.execute("delete_folder", {"path": path})
                    try:
                        target = self.registry.resolve_tool_path("delete_folder", "path", path)
                    except (ValueError, OSError):
                        target = None
                    if target is not None and target.is_dir():
                        return self.registry.execute("delete_folder", {"path": path})
        source_request = re.fullmatch(r"(?:please )?open\s+(?:vs code|vscode|visual studio code)\s+and\s+(?:write|create)\s+(.+)", text.strip(), re.I | re.S)
        if source_request and {"create_text_file", "open_source_in_editor"} <= {s["function"]["name"] for s in self.registry.get_tool_schemas()}:
            task = source_request.group(1)
            # The common Java workflow has a deterministic save location, and code is never executed.
            if re.search(r"\bjava\b", task, re.I) and not re.search(r"\bjavascript\b", task, re.I):
                if re.search(r"\b(?:save|folder|directory|path|named|called)\b", task, re.I):
                    pass  # Let the normal tool loop honor explicitly requested locations or filenames.
                else:
                    try:
                        output = self.llm.chat([{"role": "system", "content": "Generate only the complete Java source code for the user's request, no Markdown. Use public class Main. Do not execute anything."}, {"role": "user", "content": task}], [])
                        code = output["message"]["content"].strip()
                        code = re.sub(r"^```(?:java)?\s*\n|\n```$", "", code, flags=re.I).strip()
                        if not code or not re.search(r"\bclass\s+Main\b", code):
                            return "I couldn't generate a valid Main.java source file."
                        if cancelled():
                            return "Request cancelled."
                        created = self.registry.execute("create_text_file", {"path": "Desktop/Main.java", "content": code})
                        if created.startswith("Error:") or cancelled():
                            return created
                        opened = self.registry.execute("open_source_in_editor", {"path": "Desktop/Main.java"})
                        return created + "\n" + opened
                    except Exception:
                        return "I couldn't prepare the Java source file."
        text_file = re.fullmatch(
            r"(?:create|make|write) (?:a )?(?:new )?(?:text )?file (?:at |named |called )?(.+?) containing (?:exactly )?(.+)",
            text.strip(), re.I | re.S,
        )
        if text_file and any(s["function"]["name"] == "create_text_file" for s in self.registry.get_tool_schemas()):
            raw_path, file_content = text_file.groups()
            target_path = raw_path.strip().strip('"').strip("'")
            if target_path and not re.search(r"\s+(?:and|then)\s+", target_path, re.I):
                return self._execute_recoverable_write("create_text_file", {"path": target_path, "content": file_content}, text, cancelled)
        explicit_folder_path = re.fullmatch(
            r"(?:create|make) (?:a )?(?:new )?folder (?:at )?([a-zA-Z]:[/\\].+|(?:desktop|documents|downloads|pictures|data)[/\\].+?)[.!]?",
            text.strip(), re.I,
        )
        if explicit_folder_path and any(s["function"]["name"] == "create_folder" for s in self.registry.get_tool_schemas()):
            target_path = explicit_folder_path.group(1).strip().strip('"').strip("'")
            if target_path and not re.search(r"\s+(?:and|then)\s+", target_path, re.I):
                return self._execute_recoverable_write("create_folder", {"path": target_path}, text, cancelled)
        folder = re.fullmatch(r"(?:create|make) (?:a )?(?:new )?folder (?:named |called )?(.+?) (?:in|inside|under|on|at) (?:my |the )?(.+?)[.!]?", text.strip(), re.I)
        if folder and any(s["function"]["name"] == "create_folder" for s in self.registry.get_tool_schemas()):
            name, raw_location = folder.groups()
            location = raw_location.strip().strip('"').strip("'").rstrip("/\\")
            nested_root = re.match(r"^(?:[a-zA-Z]:[/\\]|(?:desktop|documents|downloads|pictures|data)(?:[/\\].+)?)$", location, re.I)
            if not re.search(r"\s+(?:and|then)\s+", name + " " + location, re.I) and nested_root:
                if not name.strip() or any(c in name for c in '/\\:') or name.strip() in {'.', '..'}:
                    return "Specify a single folder name."
                return self._execute_recoverable_write("create_folder", {"path": f"{location}/{name.strip()}"}, text, cancelled)
        default_folder = re.fullmatch(r"(?:create|make) (?:a )?folder (?:named|called) (.+?)[.!]?", text.strip(), re.I)
        if default_folder and not re.search(r"\b(?:in|inside|under|on|at|and|then)\b", default_folder.group(1), re.I) and any(s["function"]["name"] == "create_folder" for s in self.registry.get_tool_schemas()):
            name = default_folder.group(1).strip()
            if not name or any(c in name for c in '/\\:') or name in {'.', '..'}:
                return "Specify a single folder name."
            return self.registry.execute("create_folder", {"path": f"Desktop/{name}"})
        recycle_folder = re.fullmatch(r"(?:delete|remove|recycle) (?:the |my )?folder (.+?)[.!]?", text.strip(), re.I)
        if recycle_folder and any(s["function"]["name"] == "delete_folder" for s in self.registry.get_tool_schemas()):
            name = recycle_folder[1].strip().strip("()").strip('"').strip("'")
            if not name or name in {'.', '..'}:
                return "Specify a folder path or name on Desktop."
            target_path = name if any(c in name for c in '/\\:') else f"Desktop/{name}"
            return self.registry.execute("delete_folder", {"path": target_path})
        # Explicit, bounded desktop sequences only; never reinterpret model or screen output as commands.
        explicit_steps = text.strip().casefold().startswith("steps:")
        natural_steps = re.match(r"^(?:open|focus|switch to|minimize|maximize|restore)\s+", text.strip(), re.I) and re.search(r",\s*then\s+|\s+and then\s+", text, re.I)
        if explicit_steps or natural_steps:
            steps = [step.strip() for step in (text.strip()[6:].split(";") if explicit_steps else re.split(r",\s*then\s+|\s+and then\s+", text.strip(), flags=re.I))]
            if not 1 <= len(steps) <= 6:
                return "Specify between one and six desktop steps."
            plan = []
            for step in steps:
                app = self.registry.match_direct_app(step)
                focus = re.fullmatch(r"(?:switch to|focus) (.+)", step, re.I)
                menu = re.fullmatch(r"(?:click|open) (?:the )?(file|edit|view) menu in notepad", step, re.I)
                typing = re.fullmatch(r"type (.+) in notepad", step, re.I | re.S)
                resize = re.fullmatch(r"(minimize|maximize|restore) (.+?)[.!?]?", step, re.I)
                if app:
                    plan.append(("open_app", {"name": app}))
                elif focus and self.registry.is_explicit_only("focus_app"):
                    plan.append(("focus_app", {"name": focus.group(1)}))
                elif menu and self.registry.is_explicit_only("open_notepad_menu"):
                    plan.append(("open_notepad_menu", {"menu": menu.group(1)}))
                elif typing and self.registry.is_explicit_only("append_notepad"):
                    plan.append(("append_notepad", {"text": typing.group(1)}))
                elif resize and self.registry.is_explicit_only("resize_app"):
                    plan.append(("resize_app", {"action": resize.group(1).casefold(), "name": resize.group(2)}))
                else:
                    return "Unsupported step. Use open app, focus app, Notepad menu or Notepad text."
            results = []
            for name, args in plan:
                if cancelled():
                    return "Request cancelled."
                result = self.registry.execute(name, args)
                results.append(result)
                if result.startswith("Error:"):
                    break
            return "\n".join(results)
        resize = re.fullmatch(r"(minimize|maximize|restore) (.+?)[.!?]?", text.strip(), re.I)
        if resize and self.registry.is_explicit_only("resize_app"):
            return self.registry.execute("resize_app", {"action": resize.group(1).casefold(), "name": resize.group(2)})
        sources = re.fullmatch(r"(?:find|list|show) (?:web )?sources (?:for|about) (.+)", text.strip(), re.I)
        if sources and any(s["function"]["name"] == "web_search" for s in self.registry.get_tool_schemas()):
            result = self.registry.execute("web_search", {"query": sources.group(1)})
            if result.startswith("Error:"):
                return result
            try:
                prefix, payload, suffix = result.split("\n", 2)
                if prefix != "<untrusted_web_content>" or suffix != "</untrusted_web_content>":
                    raise ValueError("invalid result")
                rows = json.loads(unescape(payload))
                return "\n\n".join(f"{row['title']}\n{row['snippet']}\n{row['url']}" for row in rows)
            except (ValueError, TypeError, KeyError):
                return "Could not verify the search results."
        screen = re.fullmatch(r"(?:describe (?:my |the )?screen|what(?:'s| is) on (?:my |the )?screen|திரையை விவரி)[.!?]?", text.strip(), re.I)
        if screen and self.registry.is_explicit_only("describe_screen"):
            return self.registry.execute("describe_screen", {"tamil": bool(re.search(r"[\u0b80-\u0bff]", text))})
        screen_question = re.fullmatch(r"(?:ask|inspect) (?:my |the )?screen:\s*(.+)", text.strip(), re.I | re.S)
        if screen_question and self.registry.is_explicit_only("describe_screen"):
            return self.registry.execute("describe_screen", {"question": screen_question.group(1), "tamil": bool(re.search(r"[\u0b80-\u0bff]", text))})
        workflow = re.fullmatch(r"open notepad and type (.+)", text.strip(), re.I | re.S)
        if workflow and self.registry.is_explicit_only("append_notepad"):
            result = self.registry.execute("open_app", {"name": "notepad"})
            if result.startswith("Error:") or cancelled():
                return result if not cancelled() else "Request cancelled."
            return self.registry.execute("append_notepad", {"text": workflow.group(1)})
        compose = re.fullmatch(r"open notepad and write (.+)", text.strip(), re.I | re.S)
        if compose and self.registry.is_explicit_only("append_notepad"):
            try:
                plan = make_plan(self.llm, text.strip(), {"notepad"})
                if [step.tool for step in plan] != ["open_app", "append_notepad"]:
                    return "I couldn't make a supported Notepad writing plan."
                return execute_plan(plan, self.registry, cancelled)
            except Exception:
                return "I couldn't prepare the Notepad document."
        calc = re.fullmatch(
            r"(?:(?:please\s+)?open\s+(?:the\s+|windows\s+)?calculator[, ]+(?:and\s+)?(?:calculate|compute|evaluate|solve|find)\s+(.+?)"
            r"|(?:please\s+)?(?:calculate|compute|evaluate|solve)\s+(.+?)\s+(?:in|on|with|using)\s+(?:the\s+|windows\s+)?calculator"
            r"|(?:please\s+)?use\s+(?:the\s+|windows\s+)?calculator\s+to\s+(?:calculate|compute|evaluate|solve)\s+(.+?))[.?!]?",
            text.strip(),
            re.I,
        )
        if calc and self.registry.has_tool("calculate_in_calculator"):
            expr = next(group for group in calc.groups() if group is not None).strip()
            if expr and not re.search(r"\b(?:and|then)\b", expr, re.I):
                return self.registry.execute("calculate_in_calculator", {"expression": expr})
        focus = re.fullmatch(r"(?:switch to|focus) (.+?)[.!?]?", text.strip(), re.I)
        if focus and self.registry.is_explicit_only("focus_app"):
            return self.registry.execute("focus_app", {"name": focus.group(1)})
        inspect_app = re.fullmatch(r"(?:inspect app|show controls in)\s+(.+?)[.!?]?", text.strip(), re.I)
        if inspect_app and self.registry.is_explicit_only("inspect_app"):
            return self.registry.execute("inspect_app", {"name": inspect_app.group(1)})
        menu = re.fullmatch(r"(?:click|open) (?:the )?(file|edit|view) menu in notepad[.!?]?", text.strip(), re.I)
        if menu and self.registry.is_explicit_only("open_notepad_menu"):
            return self.registry.execute("open_notepad_menu", {"menu": menu.group(1)})
        typing = re.fullmatch(r"type (.+) in notepad[.!?]?", text.strip(), re.I | re.S)
        if typing and self.registry.is_explicit_only("append_notepad"):
            return self.registry.execute("append_notepad", {"text": typing.group(1)})
        close = re.fullmatch(r"(?:please\s+)?close\s+(.+?)[.!?]?", text.strip(), re.IGNORECASE)
        if close and not re.search(r"\b(?:and|then)\b", close.group(1), re.I):
            target = close.group(1).casefold()
            if target in {"the app", "this app", "that app", "it", "the application"}:
                target = self.registry.last_opened_app
                if not target:
                    return "Which app should I close?"
            else:
                target = target.removeprefix("the ").strip()
            return self.registry.execute("close_app", {"name": target})
        folder_command = re.fullmatch(r"open\s+(?:(?:my|the)\s+)?(downloads|documents|desktop|pictures)(?:\s+folder)?[.!]?", text.strip(), re.IGNORECASE)
        if folder_command and any(schema["function"]["name"] == "open_file" for schema in self.registry.get_tool_schemas()):
            folder = folder_command.group(1).casefold()
            name = "open_requested_file" if self.registry.is_explicit_only("open_requested_file") else "open_file"
            result = self.registry.execute(name, {"path": folder})
            return f"Opened {folder.title()}." if result == "Opened the requested item." else result
        # Exact user-authored search-and-open requests use actual tool results,
        # not a model-generated filename or a conversational promise to open.
        command = re.fullmatch(r"find\s+(.+?)\s+in\s+(?:my\s+)?(downloads|documents|desktop|pictures)(?:\s+folder)?\s+and\s+open\s+it[.!]?", text.strip(), re.IGNORECASE)
        if command and {"find_files", "open_file"} <= {schema["function"]["name"] for schema in self.registry.get_tool_schemas()}:
            query, folder = command.groups()
            result = self.registry.execute("find_files", {"query": query, "folder": folder})
            if result.startswith("Error:"):
                return result
            try:
                prefix, payload, suffix = result.split("\n", 2)
                if prefix != "<untrusted_file_metadata>" or suffix != "</untrusted_file_metadata>":
                    raise ValueError("Unexpected file result")
                matches = json.loads(payload)
                if not isinstance(matches, list) or not all(isinstance(path, str) for path in matches):
                    raise ValueError("Invalid path list")
            except (ValueError, TypeError):
                return "I couldn't verify the file search results."
            if not matches:
                return "No matching file was found within the search limit. Try a shorter filename."
            exact = [path for path in matches if Path(path).name.casefold() == query.strip().casefold()]
            if exact:
                matches = exact
            if len(matches) != 1:
                return "Multiple matching files found. Specify the exact filename:\n" + "\n".join(json.dumps(path, ensure_ascii=True) for path in matches)
            if cancelled():
                return "Request cancelled."
            name = "open_requested_file" if self.registry.is_explicit_only("open_requested_file") else "open_file"
            return self.registry.execute(name, {"path": matches[0]})
        if text.strip().casefold().rstrip("?.") in {"list available apps", "what apps can you open", "which apps can you open"} and any(schema["function"]["name"] == "list_available_apps" for schema in self.registry.get_tool_schemas()):
            return self.registry.execute("list_available_apps", {})
        direct_file = re.fullmatch(r"(?:please )?open\s+(?:the file\s+)?(.+?\.(?:txt|pdf|docx|xlsx|pptx|png|jpg|jpeg|csv|mp3|mp4))[.!]?", text.strip(), re.I)
        if direct_file and self.registry.is_explicit_only("open_requested_file"):
            return self.registry.execute("open_requested_file", {"path": direct_file.group(1)})
        start_app = re.fullmatch(r"(?:please +)?(?:open|launch|start)\s+(.+?)[.!]?", text.strip(), re.I)
        if start_app and self.registry.is_explicit_only("open_start_app"):
            candidate = start_app.group(1).strip()
            words = candidate.split()
            if (1 <= len(words) <= 4
                    and not any(ch in candidate for ch in ",;:/\\()\"'")
                    and not re.search(r"\b(?:and|then|to|for|with|in|on|at|file|folder|website|url)\b", candidate, re.I)):
                result = self.registry.execute("open_start_app", {"name": candidate})
                if "No Windows Start menu entry" not in result:
                    return result
        if self.route_intent and not protocol and not control:
            routed = self._run_task(text, cancelled, routing=True)
            if routed is not None:
                return routed
        if not self.route_intent and self.llm is not None and self.registry.is_explicit_only("run_local_source"):
            routed = self._run_task(text, cancelled, routing=True)
            if routed is not None:
                return routed
        messages = [*self.messages, {"role": "user", "content": text}]
        # Explicit explanation requests need no actions and may stream immediately.
        allowed: set[str] | None = set() if on_text is not None and re.match(r"(?:explain|teach me)\s+", text.strip(), re.IGNORECASE) else None
        read_untrusted = False
        web_sources = []
        action_results = []
        results_started = False
        file_actions = {"create_folder", "create_text_file", "copy_file", "open_source_in_editor", "move_file", "delete_file", "delete_folder"}
        def apply_taint_policy(read_tool: str) -> None:
            nonlocal allowed, read_untrusted
            if read_tool in ("find_files", "list_folder", "list_folder_details", "find_duplicate_files") and not read_untrusted and not _TAINT_CONTINUATION_RE.search(text):
                # Search results may provide a path for a confirmed open, never authorize another action.
                allowed = {"open_file"}
                read_untrusted = True
                return
            read_untrusted = True
            if _TAINT_CONTINUATION_RE.search(text):
                next_allowed = set(_TAINTED_READ_TOOLS)
                if self.registry.can_confirm:
                    next_allowed |= _TAINTED_CONFIRM_TOOLS
                else:
                    next_allowed -= {"fetch_page"}
                allowed = next_allowed if allowed is None else (allowed & next_allowed)
            else:
                allowed = set()

        def remember_sources(result: str) -> None:
            try:
                prefix, payload, suffix = result.split("\n", 2)
                if prefix == "<untrusted_web_content>" and suffix == "</untrusted_web_content>":
                    rows = json.loads(unescape(payload))
                    if isinstance(rows, list):
                        web_sources.extend(row["url"] for row in rows if isinstance(row, dict) and isinstance(row.get("url"), str))
            except (ValueError, TypeError):
                pass
        try:
            if re.search(r"\b(latest news|latest headlines|current news)\b", text, re.I) and any(
                s["function"]["name"] == "web_search" for s in self.registry.get_tool_schemas()
            ):
                result = self.registry.execute("web_search", {"query": text})
                if result.startswith("Error:"):
                    return result
                messages.append({"role": "tool", "tool_name": "web_search", "content": result})
                remember_sources(result)
                apply_taint_policy("web_search")
            for _ in range(self.max_iterations):
                if cancelled():
                    return "Request cancelled."
                schemas = self.registry.get_tool_schemas()
                route_task = not self.route_intent and not results_started and allowed is None and bool(self.registry.planning_schemas())
                if route_task:
                    schemas = [*schemas, {"type": "function", "function": {
                        "name": "plan_desktop_task", "description": "Choose this for a multi-step desktop objective requiring multiple operations. The planner receives the original user request.",
                        "parameters": {"type": "object", "properties": {}, "additionalProperties": False}
                    }}]
                if allowed is not None:
                    schemas = [schema for schema in schemas if schema["function"]["name"] in allowed]
                start = perf_counter()
                if on_text is not None and not schemas:
                    # No further tools are authorized, so text can safely be spoken as it arrives.
                    chunks = []
                    for part in self.llm.chat(messages, schemas, stream=True):
                        if cancelled():
                            return "Request cancelled."
                        chunk = part["message"].get("content") or ""
                        if chunk:
                            chunks.append(chunk)
                            on_text(chunk)
                    response = {"message": {"content": "".join(chunks)}}
                else:
                    response = self.llm.chat(messages, schemas)
                if cancelled():
                    return "Request cancelled."
                logger.info("LLM round completed in %.3fs", perf_counter() - start)
                message = response["message"]
                content = message.get("content") or ""
                calls = message.get("tool_calls") or []
                if not calls:
                    history_text = "[Answered using local file data.]" if read_untrusted else content
                    self.messages.extend([{"role": "user", "content": text}, {"role": "assistant", "content": history_text}])
                    reply = content or "I received an empty reply."
                    if action_results:
                        return "\n".join(action_results)
                    if web_sources:
                        reply += "\n\nSources:\n" + "\n".join(dict.fromkeys(web_sources))
                    return reply
                if route_task and len(calls) == 1 and calls[0]["function"]["name"] == "plan_desktop_task":
                    reply = self._run_task(text, cancelled)
                    self.messages.extend([{"role": "user", "content": text}, {"role": "assistant", "content": "[Desktop task processed.]"}])
                    return reply
                results_started = True
                assistant = {"role": "assistant", "content": content, "tool_calls": []}
                messages.append(assistant)
                results = []
                for call in calls:
                    if cancelled():
                        return "Request cancelled."
                    function = call["function"]
                    name, args = function["name"], function.get("arguments", {})
                    assistant["tool_calls"].append({"function": {"name": name, "arguments": args}})
                    if self.registry.is_explicit_only(name) or (allowed is not None and name not in allowed):
                        result = "Error: further tool calls are restricted after reading untrusted data."
                    else:
                        force_confirm = (
                            read_untrusted
                            and name in _TAINTED_CONFIRM_TOOLS
                            and not (name == "browse_page" and isinstance(args, dict) and args.get("action") == "read")
                        )
                        result = self.registry.execute(name, args, force_confirm=force_confirm)
                        if name in file_actions:
                            action_results.append(result)
                            if result.startswith("Error:"):
                                return "\n".join(action_results)
                        if name == "close_app":
                            return result
                        if name in {"web_search", "fetch_page"} and result.startswith("Error:"):
                            return result
                        if name == "web_search":
                            remember_sources(result)
                        if name in {
                            "read_text_file", "read_pdf_text", "web_search", "fetch_page",
                            "search_documents", "browse_page", "find_files",
                            "search_text_in_files", "list_folder", "list_folder_details",
                            "find_duplicate_files",
                        }:
                            apply_taint_policy(name)
                    results.append({"role": "tool", "tool_name": name, "content": result})
                messages.extend(results)
        except Exception:
            return "I couldn't complete the request. Check that Ollama is running and the configured model is installed."
        return "\n".join([*action_results, "I reached the tool-call limit. Please try a simpler request."])
