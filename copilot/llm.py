"""The two "brains" the agent loop can talk to.

AnthropicLLM calls Claude with tool use. ScriptedLLM replays a fixed script, which
is how the tests exercise the whole agent loop with no network and no API key.
Both return the same small `Turn` object, so agent.py does not care which it has.
"""
from __future__ import annotations

import itertools
import json
import os
import time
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

class GeminiLLM:
    """Same job as AnthropicLLM, but talks to Gemini through its OpenAI-compatible API.

    agent.py stores messages in Anthropic's format. This class translates them to the
    OpenAI format on the way out, and translates the reply back into a Turn on the way in.
    """

    BASE_URL = "https://generativelanguage.googleapis.com/v1beta/openai/"

    def __init__(self, model: str, client: Any = None, max_tokens: int = 4096,
                 reasoning_effort: Optional[str] = None):
        if client is None:
            try:
                from openai import OpenAI  # imported here so rules mode works without it
            except ImportError as exc:  # pragma: no cover
                raise RuntimeError("pip install openai (see requirements-llm.txt)") from exc
            key = os.getenv("GEMINI_API_KEY")
            if not key:
                raise RuntimeError("GEMINI_API_KEY is not set")
            client = OpenAI(api_key=key, base_url=self.BASE_URL,
                            max_retries=2, timeout=120.0)
        self.client = client
        self.model = model
        # Thinking tokens count against this limit, so it must be generous.
        self.max_tokens = max_tokens
        self.reasoning_effort = reasoning_effort or os.getenv("COPILOT_REASONING", "low")
        # Gemini attaches a "thought signature" to each tool call and wants it sent back.
        # agent.py would drop it, so we remember it here, keyed by tool call id.
        self._extra: Dict[str, Any] = {}
        self._last_call = 0.0
        self.min_interval = float(os.getenv("COPILOT_MIN_INTERVAL", "13"))

    @staticmethod
    def _convert_tools(tools: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        # Anthropic: {name, description, input_schema}  ->  OpenAI: {type, function:{...}}
        return [{
            "type": "function",
            "function": {
                "name": t["name"],
                "description": t.get("description", ""),
                "parameters": t.get("input_schema") or {"type": "object", "properties": {}},
            },
        } for t in tools]

    @staticmethod
    def _result_text(content: Any) -> str:
        if content is None:
            return ""
        if isinstance(content, str):
            return content
        if isinstance(content, list):
            return "\n".join(b.get("text", "") for b in content
                             if isinstance(b, dict) and b.get("type") == "text")
        return json.dumps(content)

    def _convert_messages(self, system: str, messages: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        out: List[Dict[str, Any]] = [{"role": "system", "content": system}]
        for m in messages:
            role, content = m["role"], m["content"]
            if isinstance(content, str):
                out.append({"role": role, "content": content})
            elif role == "assistant":
                texts = [b["text"] for b in content if b.get("type") == "text"]
                msg: Dict[str, Any] = {"role": "assistant", "content": "\n".join(texts) or None}
                calls = []
                for b in content:
                    if b.get("type") == "tool_use":
                        call = {"id": b["id"], "type": "function",
                                "function": {"name": b["name"],
                                             "arguments": json.dumps(b.get("input", {}))}}
                        if b["id"] in self._extra:
                            call["extra_content"] = self._extra[b["id"]]
                        calls.append(call)
                if calls:
                    msg["tool_calls"] = calls
                out.append(msg)
            else:  # a user message that may carry tool results
                texts = []
                for b in content:
                    if b.get("type") == "tool_result":
                        text = self._result_text(b.get("content"))
                        if b.get("is_error"):
                            text = "ERROR: " + text
                        out.append({"role": "tool", "tool_call_id": b["tool_use_id"],
                                    "content": text})
                    elif b.get("type") == "text":
                        texts.append(b["text"])
                if texts:
                    out.append({"role": "user", "content": "\n".join(texts)})
        return out

    def step(self, system: str, messages: List[Dict[str, Any]], tools: List[Dict[str, Any]]) -> Turn:
        # Pace the calls so we stay under the free tier's requests-per-minute limit.
        wait = self.min_interval - (time.time() - self._last_call)
        if wait > 0:
            time.sleep(wait)
        self._last_call = time.time()

        response = self.client.chat.completions.create(
            model=self.model,
            messages=self._convert_messages(system, messages),
            tools=self._convert_tools(tools),
            tool_choice="required",  # same idea as Anthropic's tool_choice="any"
            max_tokens=self.max_tokens,
            reasoning_effort=self.reasoning_effort,
        )
        choice = response.choices[0]
        msg = choice.message
        content: List[Dict[str, Any]] = []
        calls: List[ToolCall] = []
        if msg.content:
            content.append({"type": "text", "text": msg.content})
        for tc in msg.tool_calls or []:
            try:
                args = json.loads(tc.function.arguments or "{}")
            except json.JSONDecodeError:
                args = {}
            extra = getattr(tc, "extra_content", None) or (getattr(tc, "model_extra", None) or {}).get("extra_content")
            if extra:
                self._extra[tc.id] = extra
            content.append({"type": "tool_use", "id": tc.id, "name": tc.function.name, "input": args})
            calls.append(ToolCall(tc.id, tc.function.name, args))
        if not calls and choice.finish_reason == "length":
            raise RuntimeError("Gemini ran out of tokens before answering; raise max_tokens")
        usage = getattr(response, "usage", None)
        prompt = getattr(usage, "prompt_tokens", 0) or 0
        total = getattr(usage, "total_tokens", 0) or 0
        return Turn(content, calls, prompt, max(total - prompt, 0))  # output includes thinking
    
def make_llm(model: str):
    """Pick the right brain for the configured provider (see config.llm_provider)."""
    from .config import get_copilot_settings
    if get_copilot_settings().llm_provider == "gemini":
        return GeminiLLM(model)
    return AnthropicLLM(model)