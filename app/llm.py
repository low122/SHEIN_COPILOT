import inspect
import json
import logging
import queue
import threading
from dataclasses import dataclass, field
from typing import Annotated, Callable, Iterator, Protocol, TypeVar

import httpx
import openai
from fastapi import Depends, Request
from google import genai
from google.genai import types
from openai import OpenAI
from openai.types.chat import ChatCompletionMessage
from pydantic import BaseModel, ValidationError

T = TypeVar("T", bound=BaseModel)

MAX_AGENT_STEPS = 5
MAX_PAGES = 3  # per search; page text is most of the cost
MIN_RELEVANCE = 1.5  # 0–3; DeepSeek calls 1.5 and above high quality
MAX_OUTPUT_TOKENS = 2500  # caps the cost of one DeepSeek reply
LLM_SILENCE_SECONDS = 30  # stop if the LLM sends nothing real for this long
SEARCH_SECONDS = 180  # all web searches for one question together

SLOW = (TimeoutError, openai.APITimeoutError, httpx.TimeoutException)

logger = logging.getLogger(__name__)


class LLMError(Exception):
    """No answer from the LLM. `str(error)` is the simple message for 运营;
    the technical reason goes to the server log."""

    def __init__(self, slow: bool = False):
        super().__init__(
            "The network is slow. Please try again." if slow
            else "选品助手 is busy or unavailable. Please try again later."
        )


def in_background(work: Callable[[], None]) -> None:
    # Daemon: a call we gave up on must not stop the server from shutting down.
    threading.Thread(target=work, daemon=True).start()


def within(seconds: float, call: Callable[[], T]) -> T:
    """Run `call`, but stop waiting for it after `seconds`."""
    done = queue.Queue()

    def work():
        try:
            done.put((call(), None))
        except Exception as e:
            done.put((None, e))

    in_background(work)
    try:
        value, error = done.get(timeout=max(seconds, 0))
    except queue.Empty:
        raise TimeoutError(f"no result after {seconds:.0f} s") from None
    if error:
        raise error
    return value


def try_twice(what: str, call: Callable[[], T]) -> T:
    """Try again after a quick failure. A slow call is not repeated: that would throw away
    work that may be half done, and could be charged twice."""
    for attempt in (1, 2):
        try:
            return call()
        except Exception as e:
            logger.warning("%s failed (try %d of 2): %r", what, attempt, e)
            if attempt == 2 or isinstance(e, SLOW):
                raise


@dataclass
class Tool:
    name: str
    description: str
    run: Callable[..., dict]
    parameters: dict | None = None  # JSON schema of the arguments, None = no arguments
    final: bool = False  # calling this tool ends the conversation


@dataclass
class AgentResult:
    answer: str
    tool_calls: list[str] = field(default_factory=list)
    failed_tools: list[str] = field(default_factory=list)


@dataclass
class SearchResult:
    text: str
    sources: list[dict]  # [{"title", "uri", "published_at", "text", "authority"}]


def run_tool(tool: Tool | None, raw_args: str, result: AgentResult) -> dict:
    """A broken tool must not lose the whole answer: the LLM gets an error note instead."""
    if tool is None:
        return {"error": "没有这个工具"}
    try:
        args = json.loads(raw_args or "{}")
        inspect.signature(tool.run).bind(**args)
    except (ValueError, TypeError) as e:
        return {"error": f"参数不对，请重新调用：{e}"}
    try:
        return tool.run(**args)
    except Exception:
        logger.exception("Tool %s failed", tool.name)
        if not tool.final:
            result.failed_tools.append(tool.name)
        return {"error": "这个工具出错了，不要再调用。请用已有的数据回答，并说明缺少这部分信息"}


class LLMClient(Protocol):
    """任何模型供应商只要实现这些方法，就能接进来。"""

    model: str

    def generate_json(self, prompt: str, schema: type[T]) -> T: ...

    def run_agent(
        self, system: str, question: str, tools: list[Tool], history: list[dict] | None = None
    ) -> AgentResult: ...

    def web_search(self, query: str) -> SearchResult: ...


class GeminiClient:
    def __init__(self, api_key: str, model: str):
        self.client = genai.Client(api_key=api_key)
        self.model = model

    def generate_json(self, prompt: str, schema: type[T]) -> T:
        response = self.client.models.generate_content(
            model=self.model,
            contents=prompt,
            config=types.GenerateContentConfig(
                response_mime_type="application/json",
                response_schema=schema,
                temperature=0.2,
            ),
        )
        return schema.model_validate_json(response.text)

    def run_agent(
        self, system: str, question: str, tools: list[Tool], history: list[dict] | None = None
    ) -> AgentResult:
        by_name = {t.name: t for t in tools}
        config = types.GenerateContentConfig(
            system_instruction=system,
            temperature=0.2,
            tools=[types.Tool(function_declarations=[
                types.FunctionDeclaration(
                    name=t.name, description=t.description, parameters_json_schema=t.parameters
                )
                for t in tools
            ])],
            automatic_function_calling=types.AutomaticFunctionCallingConfig(disable=True),
        )
        contents = [
            types.Content(
                role="model" if m["role"] == "assistant" else "user",
                parts=[types.Part.from_text(text=m["content"])],
            )
            for m in (history or [])
        ]
        contents.append(types.Content(role="user", parts=[types.Part.from_text(text=question)]))
        result = AgentResult(answer="")

        for _ in range(MAX_AGENT_STEPS):
            response = self.client.models.generate_content(
                model=self.model, contents=contents, config=config
            )
            calls = response.function_calls or []
            if not calls:
                result.answer = response.text or ""
                return result

            contents.append(response.candidates[0].content)
            parts = []
            for call in calls:
                tool = by_name.get(call.name)
                output = tool.run(**(call.args or {})) if tool else {"error": f"unknown tool {call.name}"}
                if tool and tool.final and "error" not in output:
                    return result
                result.tool_calls.append(call.name)
                parts.append(types.Part.from_function_response(name=call.name, response=output))
            contents.append(types.Content(role="user", parts=parts))

        result.answer = "（查询步骤过多，已停止。请换个更具体的问题。）"
        return result

    def web_search(self, query: str) -> SearchResult:
        response = self.client.models.generate_content(
            model=self.model,
            contents=query,
            config=types.GenerateContentConfig(
                tools=[types.Tool(google_search=types.GoogleSearch())],
                temperature=0.2,
            ),
        )
        meta = response.candidates[0].grounding_metadata
        chunks = (meta.grounding_chunks if meta else None) or []
        # Grounding gives no page text or date, so quotes from Gemini can't be checked.
        sources = [
            {"title": c.web.title, "uri": c.web.uri, "published_at": None, "text": "", "authority": None}
            for c in chunks if c.web
        ]
        return SearchResult(text=response.text or "", sources=sources)


class DeepSeekClient:
    BASE_URL = "https://api.deepseek.com"

    def __init__(self, api_key: str, model: str):
        self.client = OpenAI(
            api_key=api_key, base_url=self.BASE_URL, timeout=LLM_SILENCE_SECONDS, max_retries=0  # see try_twice
        )
        self.model = model

    def _stream(self, **request) -> Iterator:
        """Yield the reply piece by piece. While DeepSeek is busy it sends keep-alive lines, which
        the SDK skips, so a normal read timeout never fires. Only real pieces reset this timer."""
        pieces, opened = queue.Queue(), []

        def read():
            try:
                opened.append(self.client.chat.completions.create(stream=True, **request))
                for piece in opened[0]:
                    pieces.put(piece)
                pieces.put(None)
            except Exception as e:
                pieces.put(e)

        in_background(read)
        while True:
            try:
                piece = pieces.get(timeout=LLM_SILENCE_SECONDS)
            except queue.Empty:
                if opened:
                    in_background(opened[0].close)  # hang up, so DeepSeek can stop too
                raise TimeoutError(f"nothing real for {LLM_SILENCE_SECONDS} s") from None
            if piece is None:
                return
            if isinstance(piece, Exception):
                raise piece
            yield piece

    def _chat(self, messages: list, **options) -> ChatCompletionMessage:
        def ask() -> ChatCompletionMessage:
            text, calls, usage = "", {}, None
            for piece in self._stream(
                model=self.model,
                messages=messages,
                max_tokens=MAX_OUTPUT_TOKENS,
                temperature=0.2,
                stream_options={"include_usage": True},
                extra_body={"thinking": {"type": "disabled"}},  # on by default: slower and costs more
                **options,
            ):
                if getattr(piece, "usage", None):
                    usage = piece.usage
                if not piece.choices:
                    continue
                delta = piece.choices[0].delta
                text += delta.content or ""
                for part in delta.tool_calls or []:
                    call = calls.setdefault(part.index, {"id": "", "name": "", "arguments": ""})
                    call["id"] = part.id or call["id"]
                    call["name"] += part.function.name or ""
                    call["arguments"] += part.function.arguments or ""
            if usage:
                hit = getattr(usage, "prompt_cache_hit_tokens", None)
                miss = getattr(usage, "prompt_cache_miss_tokens", None)
                logger.info(
                    "DeepSeek usage: prompt=%s (cache_hit=%s, cache_miss=%s), completion=%s",
                    usage.prompt_tokens, hit, miss, usage.completion_tokens,
                )
            return ChatCompletionMessage(role="assistant", content=text or None, tool_calls=[
                {"id": c["id"], "type": "function",
                 "function": {"name": c["name"], "arguments": c["arguments"]}}
                for c in calls.values()
            ] or None)

        try:
            return try_twice("DeepSeek call", ask)
        except Exception as e:
            raise LLMError(slow=isinstance(e, SLOW)) from e

    def generate_json(self, prompt: str, schema: type[T]) -> T:
        # DeepSeek only promises valid JSON, not our schema, so the schema goes in the prompt.
        system = "Reply with one JSON object that follows this JSON schema:\n" + json.dumps(
            schema.model_json_schema(), ensure_ascii=False
        )
        for attempt in (1, 2):
            message = self._chat(
                [{"role": "system", "content": system}, {"role": "user", "content": prompt}],
                response_format={"type": "json_object"},
            )
            try:
                return schema.model_validate_json(message.content or "")
            except ValidationError as e:
                logger.warning("Broken JSON from DeepSeek (try %d of 2): %s", attempt, e)
        raise LLMError()

    def run_agent(
        self, system: str, question: str, tools: list[Tool], history: list[dict] | None = None
    ) -> AgentResult:
        by_name = {t.name: t for t in tools}
        menu = [
            {"type": "function", "function": {
                "name": t.name,
                "description": t.description,
                "parameters": t.parameters or {"type": "object", "properties": {}},
            }}
            for t in tools
        ]
        messages = [
            {"role": "system", "content": system},
            *(history or []),
            {"role": "user", "content": question},
        ]
        result = AgentResult(answer="")
        final = next((t.name for t in tools if t.final), None)

        for step in range(MAX_AGENT_STEPS + 1):  # + 1: a second try if the answer was broken
            choice = "auto"
            if final:  # must keep calling tools, and can only answer on the last step
                last = step >= MAX_AGENT_STEPS - 1
                # Keep `menu` unchanged on the final step so DeepSeek's prefix KV cache stays valid;
                # `tool_choice` alone forces the model to call `final`.
                choice = {"type": "function", "function": {"name": final}} if last else "required"
            message = self._chat(messages, tools=menu, tool_choice=choice)
            if not message.tool_calls:
                if not message.content:
                    continue
                result.answer = message.content
                return result

            messages.append(message)
            for call in message.tool_calls:
                name = call.function.name
                tool = by_name.get(name)
                if tool and tool.final and len(message.tool_calls) > 1:
                    output = {"error": "先看完其他工具的结果，再单独提交回答"}
                else:
                    output = run_tool(tool, call.function.arguments, result)
                if tool and tool.final:
                    if "error" not in output:
                        return result
                else:
                    result.tool_calls.append(name)
                messages.append({
                    "role": "tool",
                    "tool_call_id": call.id,
                    "content": json.dumps(output, ensure_ascii=False),
                })

        logger.warning("No usable answer after %d steps", MAX_AGENT_STEPS + 1)
        raise LLMError()

    def web_search(self, query: str) -> SearchResult:
        def search() -> list[dict]:
            response = httpx.post(
                f"{self.BASE_URL}/v1/tools/search",
                headers={"Authorization": f"Bearer {self.client.api_key}"},
                json={"query": query, "count": 10},
                timeout=SEARCH_SECONDS,
            )
            response.raise_for_status()
            return response.json()["results"]

        good = [p for p in try_twice("Web search", search) if p["rerank_score"] >= MIN_RELEVANCE]
        # The same page can come back with different #fragments.
        pages = list({p["url"].split("#")[0]: p for p in reversed(good)}.values())[::-1][:MAX_PAGES]
        return SearchResult(
            text="\n\n".join(f"{p['title']}\n{p['summary']}" for p in pages),
            sources=[
                {"title": p["title"], "uri": p["url"], "published_at": p["date"],
                 "text": p["summary"], "authority": p["authority"]}
                for p in pages
            ],
        )


def get_llm(request: Request) -> LLMClient:
    return request.app.state.llm


LLMDep = Annotated[LLMClient, Depends(get_llm)]
