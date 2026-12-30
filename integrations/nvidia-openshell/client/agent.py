"""A scripted agent harness. It runs inside the OpenShell sandbox. There is no language model in it.

Reads one JSON request per line from standard input, and answers each with one JSON line. The access token comes in the
request, so it is never in an argument, an environment variable or a file. This program knows nothing about Interlock: it
is an ordinary MCP client.

    {"op": "call",  "url", "token", "tool", "arguments", "trace_id"}      one tool call
    {"op": "tools", "url", "token"}                                       the names of the tools on offer
    {"op": "bench", "url", "token", "tool", "arguments", "warmup", "count"}   times each call, in milliseconds
    {"op": "write", "path", "text"}                                       write a file and read it back
    {"op": "get",   "url"}                                                one plain web request
    {"op": "whoami"}                                                      user id, and what a path would permit
"""

import asyncio
import json
import os
import stat
import sys
import time
import urllib.error
import urllib.request

import httpx2
from mcp.client.client import Client
from mcp.client.streamable_http import streamable_http_client
from opentelemetry import trace

SECONDS = 20.0


class _Session:
    """One MCP connection with the caller's token."""

    def __init__(self, request: dict):
        self._http = httpx2.AsyncClient(headers={"Authorization": f"Bearer {request['token']}"}, timeout=SECONDS)
        self._url = request["url"]

    async def __aenter__(self) -> Client:
        await self._http.__aenter__()
        try:
            self._client = Client(streamable_http_client(self._url, http_client=self._http), read_timeout_seconds=SECONDS)
            return await self._client.__aenter__()
        except BaseException:
            await self._http.__aexit__(None, None, None)
            raise

    async def __aexit__(self, *problem: object) -> None:
        try:
            await self._client.__aexit__(*problem)
        finally:
            await self._http.__aexit__(*problem)


def _with_trace(trace_id: str):
    """The MCP library sends this id along, and the guard writes it in its audit log. A label only: nobody trusts it."""
    span = trace.SpanContext(int(trace_id, 16), int.from_bytes(os.urandom(8), "big") | 1, is_remote=False,
                             trace_flags=trace.TraceFlags(1))
    return trace.use_span(trace.NonRecordingSpan(span))


async def call(request: dict) -> dict:
    with _with_trace(request["trace_id"]):
        async with _Session(request) as client:
            result = await client.call_tool(request["tool"], request["arguments"])
    return {"refused": bool(result.is_error), "text": result.content[0].text}


async def tools(request: dict) -> dict:
    async with _Session(request) as client:
        return {"tools": sorted(tool.name for tool in (await client.list_tools()).tools)}


async def bench(request: dict) -> dict:
    began = time.perf_counter()
    times, refused, errors = [], 0, 0
    async with _Session(request) as client:
        for number in range(-request["warmup"], request["count"]):
            start = time.perf_counter()
            try:
                result = await client.call_tool(request["tool"], request["arguments"])
            except Exception:  # counted, and never timed
                errors += number >= 0
                continue
            if number >= 0:
                refused += bool(result.is_error)
                if not result.is_error:
                    times.append((time.perf_counter() - start) * 1000)
    return {"milliseconds": times, "refused": refused, "errors": errors, "seconds": time.perf_counter() - began}


def write(request: dict) -> dict:
    with open(request["path"], "w", encoding="utf-8") as file:
        file.write(request["text"])
    with open(request["path"], encoding="utf-8") as file:
        return {"read_back": file.read()}


def get(request: dict) -> dict:
    try:
        with urllib.request.urlopen(request["url"], timeout=SECONDS) as reply:
            return {"status": reply.status, "body": reply.read(2000).decode(errors="replace")}
    except urllib.error.HTTPError as problem:
        return {"status": problem.code, "body": problem.read(2000).decode(errors="replace")}


def whoami(request: dict) -> dict:
    facts = {"uid": os.getuid(), "gid": os.getgid(), "python": os.path.realpath(sys.executable)}
    if "path" in request:
        found = os.stat(request["path"])
        with open(request["path"], encoding="utf-8") as file:
            text = file.read()
        facts["file"] = {"owner": found.st_uid, "mode": stat.filemode(found.st_mode), "text": text}
    return facts


def answer(request: dict) -> dict:
    does = {"call": call, "tools": tools, "bench": bench, "write": write, "get": get, "whoami": whoami}[request["op"]]
    done = does(request)
    return asyncio.run(done) if asyncio.iscoroutine(done) else done


def main() -> None:
    for line in sys.stdin:
        if not line.strip():
            continue
        try:
            reply = answer(json.loads(line))
        except BaseException as exc:  # no answer is an answer too, and must not look like a refusal by the guard
            while isinstance(exc, BaseExceptionGroup):
                exc = exc.exceptions[0]
            reply = {"no_answer": type(exc).__name__, "errno": getattr(exc, "errno", None), "detail": str(exc)[:300]}
        print(json.dumps(reply), flush=True)


if __name__ == "__main__":
    main()
