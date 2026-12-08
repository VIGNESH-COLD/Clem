"""Reviewable natural-language desktop plans for a fixed set of local actions."""

import json
from dataclasses import dataclass


@dataclass(frozen=True)
class Step:
    tool: str
    args: dict[str, str]


def parse_plan(raw: str, apps: set[str]) -> list[Step]:
    """Reject unsupported operations and unexpected arguments before doing anything."""
    if len(raw) > 16000:
        raise ValueError('Plan is too large.')
    value = json.loads(raw)
    if not isinstance(value, list) or not 1 <= len(value) <= 6:
        raise ValueError('Expected one to six steps.')
    steps = []
    fields = {'open_app': {'name'}, 'focus_app': {'name'}, 'resize_app': {'name', 'action'},
              'append_notepad': {'text'}, 'open_notepad_menu': {'menu'}}
    for item in value:
        if not isinstance(item, dict) or set(item) != {'tool', 'args'}:
            raise ValueError('Invalid step.')
        tool, args = item['tool'], item['args']
        if not isinstance(tool, str) or tool not in fields or not isinstance(args, dict) or set(args) != fields[tool]:
            raise ValueError('Unsupported step.')
        if any(not isinstance(v, str) or not v.strip() for v in args.values()):
            raise ValueError('Invalid arguments.')
        if 'name' in args and args['name'] not in apps:
            raise ValueError('Application is not allowlisted.')
        if tool == 'resize_app' and args['action'] not in {'minimize', 'maximize', 'restore'}:
            raise ValueError('Unsupported window action.')
        if tool == 'open_notepad_menu' and args['menu'] not in {'File', 'Edit', 'View'}:
            raise ValueError('Unsupported menu.')
        if tool == 'append_notepad' and len(args['text']) > 4000:
            raise ValueError('Text is too long.')
        steps.append(Step(tool, args))
    return steps


def make_plan(llm, request: str, apps: set[str]) -> list[Step]:
    if not request.strip() or len(request) > 4000:
        raise ValueError('Provide a short desktop task.')
    instructions = (
        'Create a plan for the exact user request. Return only a JSON array of 1-6 objects, '
        'each with tool and args. No markdown. Only these operations are supported: '
        'open_app(name), focus_app(name), resize_app(name, action: minimize/maximize/restore), '
        'append_notepad(text: plain document content for a blank Notepad), '
        'open_notepad_menu(menu: File/Edit/View). Allowed application names: '
        + json.dumps(sorted(apps)) + '. Do not invent other operations. '
        'If the request cannot be completed with these operations, return []. '
        'Never add unrelated actions. Opening Notepad before inserting text is permitted.'
    )
    result = llm.chat([{'role': 'system', 'content': instructions},
                       {'role': 'user', 'content': request}], [])
    return parse_plan(result['message']['content'], apps)


def preview(steps: list[Step]) -> str:
    return '\n'.join(f'{i}. {step.tool}: {json.dumps(step.args, ensure_ascii=False)}'
                     for i, step in enumerate(steps, 1))


def visual_target(step: Step) -> tuple[str, str] | None:
    """Derive only fixed, read-only checks from already approved operations."""
    if step.tool == 'append_notepad':
        return 'notepad', 'Notepad is visible with text in its document area.'
    if step.tool == 'open_notepad_menu':
        return 'notepad', f"Notepad's {step.args['menu']} menu is visibly open."
    if step.tool == 'resize_app' and step.args['action'] == 'minimize':
        return None  # Minimized windows are verified by Windows state, not screenshots.
    name = step.args.get('name')
    if name in {'notepad', 'calculator'}:
        return name, f'{name.title()} is visibly open.'
    return None


def execute_plan(steps: list[Step], registry, cancelled, *, visual=False) -> str:
    results = []
    for i, step in enumerate(steps, 1):
        if cancelled():
            return 'Request cancelled.'
        result = registry.execute(step.tool, step.args)
        results.append(f'{i}. {result}')
        if result.startswith('Error:'):
            break
        if visual and (target := visual_target(step)):
            if cancelled():
                return 'Request cancelled.'
            name, expected = target
            verdict = registry.execute('visual_check', {'name': name, 'expected': expected})
            if cancelled():
                return 'Request cancelled.'
            if verdict == 'MATCH':
                results.append('   Visual check: matched.')
            else:
                results.append('   Visual check: could not verify progress. Stopped; check the window.')
                break
    return '\n'.join(results)
