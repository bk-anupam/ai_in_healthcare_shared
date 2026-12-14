"""A scripted fake chat model for offline graph tests."""

import itertools
from typing import Any, List

from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage
from langchain_core.outputs import ChatGeneration, ChatResult

_ids = itertools.count(1)


def call(name, **args):
    return {"name": name, "args": args, "id": f"call_{next(_ids)}", "type": "tool_call"}


def ai(*calls, text=""):
    return AIMessage(content=text, tool_calls=list(calls))


class ScriptedChatModel(BaseChatModel):
    """Returns the scripted AIMessages in order. With loop=True it repeats the last one forever."""
    script: List[Any]
    loop: bool = False
    calls: int = 0

    @property
    def _llm_type(self):
        return "scripted-fake"

    def bind_tools(self, tools, **kwargs):
        return self

    def _generate(self, messages, stop=None, run_manager=None, **kwargs):
        if self.calls < len(self.script):
            msg = self.script[self.calls]
        elif self.loop:
            last = self.script[-1]
            msg = AIMessage(content="", tool_calls=[{**c, "id": f"call_{next(_ids)}"} for c in last.tool_calls])
        else:
            msg = AIMessage(content="done")
        self.calls += 1
        return ChatResult(generations=[ChatGeneration(message=msg)])


class ExplodingChatModel(ScriptedChatModel):
    """Fails the test if the graph ever calls the model."""
    script: List[Any] = []

    def _generate(self, messages, stop=None, run_manager=None, **kwargs):
        raise AssertionError("the model must not be called")
