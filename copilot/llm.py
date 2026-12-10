"""The two "brains" the agent loop can talk to.

AnthropicLLM calls Claude with tool use. ScriptedLLM replays a fixed script, which
is how the tests exercise the whole agent loop with no network and no API key.
Both return the same small `Turn` object, so agent.py does not care which it has.
"""
from __future__ import annotations

import itertools
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple, Union


@dataclass
class ToolCall:
    id: str
    name: str
    input: Dict[str, Any]


@dataclass
class Turn:
    content: List[Dict[str, Any]]            # blocks to store as the assistant message
    tool_calls: List[ToolCall] = field(default_factory=list)
    input_tokens: int = 0
    output_tokens: int = 0


class AnthropicLLM:
    """One model call per step. tool_choice="any" forces a tool call every turn, so the
    model can only either look something up or submit its structured report."""

    def __init__(self, model: str, client: Any = None, max_tokens: int = 1024):
        if client is None:
            try:
                import anthropic  # imported here so rules mode works without the package
            except ImportError as exc:  # pragma: no cover
                raise RuntimeError("pip install anthropic (see requirements-llm.txt)") from exc
            client = anthropic.Anthropic()  # reads ANTHROPIC_API_KEY from the environment
        self.client = client
        self.model = model
        self.max_tokens = max_tokens

    def step(self, system: str, messages: List[Dict[str, Any]], tools: List[Dict[str, Any]]) -> Turn:
        response = self.client.messages.create(
            model=self.model, max_tokens=self.max_tokens, system=system,
            tools=tools, tool_choice={"type": "any"}, messages=messages,
        )
        content: List[Dict[str, Any]] = []
        calls: List[ToolCall] = []
        for block in response.content:
            if block.type == "text":
                content.append({"type": "text", "text": block.text})
            elif block.type == "tool_use":
                content.append({"type": "tool_use", "id": block.id, "name": block.name,
                                "input": dict(block.input)})
                calls.append(ToolCall(block.id, block.name, dict(block.input)))
        usage = getattr(response, "usage", None)
        return Turn(content, calls,
                    getattr(usage, "input_tokens", 0) or 0, getattr(usage, "output_tokens", 0) or 0)


ScriptItem = Union[List[Tuple[str, Dict[str, Any]]], Callable[[List[Dict[str, Any]]], List[Tuple[str, Dict[str, Any]]]]]


class ScriptedLLM:
    """Plays back a list of turns. Each turn is a list of (tool_name, input) pairs, or a
    function of the message history returning such a list (to react to tool results)."""

    def __init__(self, script: Sequence[ScriptItem]):
        self.script = list(script)
        self._ids = itertools.count(1)
        self.calls = 0

    def step(self, system: str, messages: List[Dict[str, Any]], tools: List[Dict[str, Any]]) -> Turn:
        if self.calls >= len(self.script):
            return Turn(content=[{"type": "text", "text": "(script ended)"}])
        item = self.script[self.calls]
        self.calls += 1
        pairs = item(messages) if callable(item) else item
        calls = [ToolCall(f"toolu_{next(self._ids)}", name, dict(args)) for name, args in pairs]
        content = [{"type": "tool_use", "id": c.id, "name": c.name, "input": c.input} for c in calls]
        return Turn(content, calls, input_tokens=100, output_tokens=20)
