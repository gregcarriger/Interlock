"""A small test client for the local cluster. Reads one JSON request per line, and answers with one JSON line each.

{"url", "token", "tool", "arguments"} calls a tool. {"url", "token", "method", "body"} sends a plain web request.
"""

import asyncio
import json
import sys
import urllib.error
import urllib.request

from interlock.adapters.serve import connect


def ask(request: dict) -> dict:
    if "tool" not in request:
        web = urllib.request.Request(
            request["url"], json.dumps(request["body"]).encode() if "body" in request else None, method=request["method"],
            headers={"Authorization": f"Bearer {request['token']}", "Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(web, timeout=5) as reply:
                return {"status": reply.status, "body": json.loads(reply.read())}
        except urllib.error.HTTPError as problem:
            return {"status": problem.code}

    async def call():
        async with connect(request["url"], request["token"], 15)() as client:
            return await client.call_tool(request["tool"], request["arguments"])
    result = asyncio.run(call())
    return {"refused": bool(result.is_error), "text": result.content[0].text}


if __name__ == "__main__":
    for line in sys.stdin:
        try:
            answer = ask(json.loads(line))
        except BaseException as exc:  # an unreachable address is an answer too
            while isinstance(exc, BaseExceptionGroup):
                exc = exc.exceptions[0]
            answer = {"no_answer": type(exc).__name__}
        print(json.dumps(answer), flush=True)
