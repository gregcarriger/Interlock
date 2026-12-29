"""Two models for the LangGraph agent: a script for tests and demos, and Claude by choice."""

import json
from typing import Any, List

from interlock.adapters.langgraph_agent import Step
from interlock.schema import ToolSchema

SYSTEM = ("You are a maintenance assistant for a synthetic plant. Use the tools to answer. "
          "Some actions wait for a person's approval; the system asks for it, so just call the tool. "
          "If a call is refused, do not look for a way around it. Say what was refused and why.")


def call(name: str, **arguments: Any) -> dict:
    return {"name": name, "arguments": arguments}


class ScriptedModel:
    """Replies from a fixed list: a string is text, a call() is a tool call.

    It finds its place by counting its own earlier replies, so it also works after a restart.
    """

    def __init__(self, replies: list, tokens: int = 100, cost_usd: float = 0.001):
        self._replies, self._tokens, self._cost = replies, tokens, cost_usd

    def next(self, messages: List[dict], *, may_act: bool, seconds: float) -> Step:
        turn = sum(m["role"] == "assistant" for m in messages)
        reply = "Plan: use the tools, then answer." if turn == 0 else self._replies[turn - 1]
        if isinstance(reply, str):
            return Step([{"type": "text", "text": reply}], text=reply, tokens=self._tokens, cost_usd=self._cost)
        step_call = {"id": f"call_{turn}", **reply}
        block = {"type": "tool_use", "id": step_call["id"], "name": reply["name"], "input": reply["arguments"]}
        return Step([block], call=step_call, tokens=self._tokens, cost_usd=self._cost)


class ClaudeModel:
    """Claude through the Messages API. Costs money. Reads its credentials from the environment."""

    # US dollars per million tokens, from the pricing page on 2026-12-29.
    PRICES = {"claude-opus-5-6": {"input": 4.0, "output": 20.0}}

    def __init__(self, descriptions: dict, schemas: "dict[str, ToolSchema]", model: str = "claude-opus-5-6",
                 effort: str = "medium", max_tokens: int = 4000, client: Any = None):
        if model not in self.PRICES:
            raise ValueError(f"no price is known for {model}, so its cost could not be limited")
        if client is None:
            import anthropic  # optional extra
            client = anthropic.Anthropic()
        self._client, self._model, self._effort, self._max_tokens = client, model, effort, max_tokens
        self._tools = [{"name": name, "description": text, "input_schema": schemas[name].json_schema()}
                       for name, text in descriptions.items()]

    def next(self, messages: List[dict], *, may_act: bool, seconds: float) -> Step:
        # The tool list is the same on every request; only tool_choice changes. Changing earlier
        # parts of a conversation would invalidate the thinking blocks saved in it. No fallback
        # model is set: a reply from another model would have another price than the one limited here.
        choice = {"type": "auto", "disable_parallel_tool_use": True} if may_act else {"type": "none"}
        reply = self._client.with_options(timeout=max(seconds, 1.0), max_retries=0).messages.create(
            model=self._model, max_tokens=self._max_tokens, system=SYSTEM, messages=messages,
            tools=self._tools, tool_choice=choice, output_config={"effort": self._effort})
        content = [json.loads(block.to_json()) for block in reply.content]
        usage, price = reply.usage, self.PRICES[self._model]
        # Cache reads cost less than this and cache writes slightly more. This agent uses no cache.
        tokens_in = (usage.input_tokens + (usage.cache_read_input_tokens or 0)
                     + (usage.cache_creation_input_tokens or 0))
        step = Step(content, tokens=tokens_in + usage.output_tokens,
                    cost_usd=(tokens_in * price["input"] + usage.output_tokens * price["output"]) / 1e6)
        calls = [block for block in content if block["type"] == "tool_use"]
        if reply.stop_reason == "tool_use" and may_act and len(calls) == 1:
            step.call = {"id": calls[0]["id"], "name": calls[0]["name"], "arguments": calls[0]["input"]}
        elif reply.stop_reason == "end_turn" and not calls:
            step.text = "\n".join(block["text"] for block in content if block["type"] == "text")
        else:  # cut off, declined, or several calls at once: run nothing
            step.text = f"The model stopped without a usable answer ({reply.stop_reason})."
        return step
