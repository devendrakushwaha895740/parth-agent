from typing import Any


def _tool(name: str, description: str, properties: dict[str, Any], required: list[str]) -> dict[str, Any]:
    return {
        "type": "function",
        "function": {
            "name": name,
            "description": description,
            "parameters": {
                "type": "object",
                "properties": properties,
                "required": required,
                "additionalProperties": False,
            },
        },
    }


UI_TOOLS = [
    _tool("read_page", "Read a compact snapshot of the current page.", {}, []),
    _tool("click", "Click an interactive element by its temporary ref.", {"ref": {"type": "string"}}, ["ref"]),
    _tool("type", "Type non-sensitive text into an element by ref.", {"ref": {"type": "string"}, "text": {"type": "string"}}, ["ref", "text"]),
    _tool("select", "Select an option in a control by ref.", {"ref": {"type": "string"}, "option": {"type": "string"}}, ["ref", "option"]),
    _tool("press_key", "Press a keyboard key.", {"key": {"type": "string"}}, ["key"]),
    _tool("scroll", "Scroll the current page.", {"direction": {"type": "string", "enum": ["up", "down"]}}, ["direction"]),
    _tool("navigate", "Navigate to a URL or go back.", {"url_or_back": {"type": "string"}}, ["url_or_back"]),
    _tool("wait_for", "Wait for a page condition.", {"condition": {"type": "string"}, "timeout": {"type": "integer", "minimum": 1, "maximum": 30}}, ["condition"]),
    _tool("ask_user", "Ask the user for information needed to proceed.", {"question": {"type": "string"}}, ["question"]),
    _tool("run_playbook", "Run an approved reusable playbook.", {"playbook_id": {"type": "string"}, "parameters": {"type": "object"}}, ["playbook_id"]),
]

TOOLS_BY_NAME = {tool["function"]["name"]: tool for tool in UI_TOOLS}
