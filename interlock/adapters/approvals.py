"""The approval service: a person asks for one exact change, and a second person says yes.

    POST /requests                 {"tool", "arguments"}   by the person who wants the change
    GET  /requests                                         by an approver: what is waiting
    POST /requests/{id}/approve                            by an approver, never the same person
    POST /claims                   {"person", "tool", "arguments"}   by the guard only

People come with a token for this service. An agent's token is for the guard, so it does not work here. That is the
point: the agent cannot start an approval, however it was talked into trying.

Requests are kept in memory. After a restart they are gone, and people ask again.
"""

from __future__ import annotations

import hmac
import json
import secrets
import threading
import time
import urllib.request
from datetime import timedelta
from typing import Any, Callable, Dict, List, Optional

from mcp.server.auth.provider import TokenVerifier
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route

from interlock import strictjson
from interlock.approval import issue_approval
from interlock.boundary import Policy
from interlock.registry import Registry
from interlock.schema import SchemaError

VALID_FOR = timedelta(minutes=15)
WAITS_FOR = 3600.0  # seconds. After that, nobody is asked about it any more
MOST_WAITING = 1000
MOST_PER_PERSON = 20
LONGEST_BODY = 100_000  # bytes


class TooLong(ValueError):
    pass


def approval_app(key: bytes, claim_secret: str, verifier: TokenVerifier, policy: Policy, registry: Registry,
                 people_client: str) -> Starlette:
    """people_client: the client_id of the program people sign in with. Every other client is refused."""
    if len(claim_secret) < 32:
        raise ValueError("the claim secret must have at least 32 characters")
    waiting: Dict[str, dict] = {}
    asked_at: Dict[str, float] = {}
    approved: List[dict] = []
    lock = threading.Lock()

    def forget_old() -> None:
        for number in [n for n, asked in asked_at.items() if time.monotonic() - asked > WAITS_FOR]:
            del waiting[number], asked_at[number]

    def bearer(request: Request) -> str:
        kind, _, value = request.headers.get("authorization", "").partition(" ")
        return value if kind.lower() == "bearer" else ""

    async def person(request: Request) -> Optional[str]:
        token = await verifier.verify_token(bearer(request))
        return token.subject if token and token.client_id == people_client else None

    def no(status: int, why: str) -> JSONResponse:
        return JSONResponse({"error": why}, status_code=status)

    async def body(request: Request, *fields: str) -> dict:
        raw = b""
        async for part in request.stream():
            raw += part
            if len(raw) > LONGEST_BODY:
                raise TooLong(f"send at most {LONGEST_BODY} bytes")
        data = strictjson.loads(raw)
        if not isinstance(data, dict) or set(data) != set(fields):
            raise ValueError(f"send exactly: {', '.join(fields)}")
        schema = policy.schemas.get(data["tool"]) if type(data["tool"]) is str else None
        if schema is None:
            raise ValueError("no such tool")
        data["arguments"] = schema.validate(data["arguments"])
        return data

    async def ask(request: Request) -> JSONResponse:
        who = await person(request)
        if not who:
            return no(401, "sign in first")
        if not registry.is_active(who):  # a valid sign-in is not enough to take one of the waiting places
            return no(403, "this person is not known, or has been stopped")
        try:
            wanted = await body(request, "tool", "arguments")
        except TooLong as exc:
            return no(413, str(exc))
        except (ValueError, SchemaError) as exc:
            return no(400, str(exc))
        with lock:
            forget_old()
            if len(waiting) >= MOST_WAITING:
                return no(503, "too many requests are waiting")
            if sum(one["person"] == who for one in waiting.values()) >= MOST_PER_PERSON:
                return no(429, "you have too many requests waiting")
            number = secrets.token_hex(8)
            waiting[number] = {"id": number, "person": who, **wanted}
            asked_at[number] = time.monotonic()
            answer = dict(waiting[number])
        return JSONResponse(answer, status_code=201)

    async def show(request: Request) -> JSONResponse:
        if not registry.may_approve(await person(request)):
            return no(403, "only an approver may see this")
        with lock:
            forget_old()
            return JSONResponse(list(waiting.values()))

    async def approve(request: Request) -> JSONResponse:
        who = await person(request)
        if not registry.may_approve(who):
            return no(403, "only an approver may do this")
        with lock:
            forget_old()
            wanted = waiting.get(request.path_params["id"])
            if wanted is None:
                return no(404, "no such request")
            if wanted["person"] == who:
                return no(403, "a person cannot approve their own request")
            del waiting[wanted["id"]], asked_at[wanted["id"]]
            # covers_untrusted: the person typed the change here, so what the agent has read did not choose it.
            token = issue_approval(key, tool=wanted["tool"], arguments=wanted["arguments"], person=wanted["person"],
                                   approver=who, valid_for=VALID_FOR, covers_untrusted=True)
            approved.append({**wanted, "approver": who, "token": token, "until": time.time() + VALID_FOR.total_seconds()})
        return JSONResponse({"approved": wanted["id"], "minutes": VALID_FOR.total_seconds() / 60})

    async def claim(request: Request) -> JSONResponse:
        if not hmac.compare_digest(bearer(request).encode(), claim_secret.encode()):
            return no(401, "only the guard may do this")
        try:
            wanted = await body(request, "person", "tool", "arguments")
        except (ValueError, SchemaError) as exc:
            return no(400, str(exc))
        with lock:
            approved[:] = [a for a in approved if a["until"] > time.time()]
            # Kept until it expires. The guard remembers which ones were used. An approval counts only while
            # the person who gave it may still approve.
            found = [a["token"] for a in approved if all(a[k] == wanted[k] for k in wanted)
                     and registry.may_approve(a["approver"])]
        return JSONResponse({"approvals": found})

    async def health(_: Request) -> JSONResponse:
        return JSONResponse({"ok": True})

    return Starlette(routes=[
        Route("/requests", ask, methods=["POST"]), Route("/requests", show, methods=["GET"]),
        Route("/requests/{id}/approve", approve, methods=["POST"]), Route("/claims", claim, methods=["POST"]),
        Route("/healthz", health)])


def claims_from(url: str, claim_secret: str, seconds: float = 3.0) -> Callable[[str, str, dict], List[str]]:
    """find_approvals for the guard. Any problem is an exception, and the guard then refuses the write."""

    def find(person: str, tool: str, arguments: dict) -> List[str]:
        data = json.dumps({"person": person, "tool": tool, "arguments": arguments}).encode()
        request = urllib.request.Request(f"{url.rstrip('/')}/claims", data, method="POST", headers={
            "Authorization": f"Bearer {claim_secret}", "Content-Type": "application/json"})
        with urllib.request.urlopen(request, timeout=seconds) as reply:
            found: Any = strictjson.loads(reply.read(1_000_000))["approvals"]
        if not isinstance(found, list) or not all(type(token) is str for token in found):
            raise ValueError("not an answer from the approval service")
        return found
    return find
