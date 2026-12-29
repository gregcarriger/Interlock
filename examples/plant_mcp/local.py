"""The plant, the guard and the approval service on this computer, over real HTTP. For the demo and the tests."""

import asyncio
import contextlib
import json
import secrets
import shutil
import socket
import tempfile
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

import jwt
import uvicorn
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec
from mcp import types

from examples.plant_assistant.plant import DESCRIPTIONS, POLICY, Plant
from examples.plant_mcp.server import OneSecret, plant_server
from interlock.adapters.approvals import approval_app, claims_from
from interlock.adapters.mcp_guard import ApprovedTools, McpGuard
from interlock.adapters.serve import connect, protected
from interlock.adapters.tokens import JwtVerifier
from interlock.approval import ApprovalVerifier, SpentApprovals
from interlock.audit import AuditLog
from interlock.registry import Registry

HERE = Path(__file__).parent
ISSUER, PEOPLE = "https://login.site.example", "approval-page"


class Issuer:
    """Stands in for the site's authorization server. Interlock itself never makes access tokens."""

    def __init__(self):
        self._key = ec.generate_private_key(ec.SECP256R1())
        self.public = self._key.public_key().public_bytes(
            serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo).decode()

    def token(self, person: str, client: str, audience: str, seconds: int = 300, typ: str = "at+jwt", **claims) -> str:
        now = int(time.time())
        content = {"iss": ISSUER, "sub": person, "client_id": client, "aud": audience, "iat": now, "exp": now + seconds}
        return jwt.encode({**content, **claims}, self._key, "ES256", headers={"typ": typ})


class _Web:
    """One web app on a free port, in a thread of its own."""

    def __init__(self):
        self.socket = socket.create_server(("127.0.0.1", 0))
        self.url = f"http://127.0.0.1:{self.socket.getsockname()[1]}"

    def start(self, app) -> None:
        self._server = uvicorn.Server(uvicorn.Config(app, log_level="critical", access_log=False,
                                                   timeout_graceful_shutdown=1))
        self._thread = threading.Thread(target=self._server.run, kwargs={"sockets": [self.socket]}, daemon=True)
        self._thread.start()
        while not self._server.started and self._thread.is_alive():
            time.sleep(0.005)

    def stop(self, wait: bool = True) -> None:
        self._server.should_exit = True
        if wait:
            self._thread.join(5)
            self.socket.close()


class Site:
    def __init__(self, folder: str):
        self.folder = Path(folder)
        (self.folder / "stopped").mkdir()
        shutil.copy(HERE / "registry.json", self.folder)
        shutil.copy(HERE / "approved_tools.json", self.folder)
        self.plant, self.descriptions, self.issuer = Plant(), dict(DESCRIPTIONS), Issuer()
        self.key, self.audit_key = secrets.token_bytes(32), secrets.token_bytes(32)
        self.registry = Registry(str(self.folder / "registry.json"), str(self.folder / "stopped"))
        self.audit = AuditLog(str(self.folder / "audit.jsonl"), self.audit_key)
        self._webs = self._plant, self._guard, self.approvals = _Web(), _Web(), _Web()
        self.guard_url, self.plant_url = f"{self._guard.url}/mcp", f"{self._plant.url}/mcp"
        plant_secret, claim_secret = secrets.token_hex(32), secrets.token_hex(32)
        self.plant_door = OneSecret(plant_secret, self.plant_url)
        self._plant.start(protected(plant_server(self.plant, self.descriptions), self.plant_url, ISSUER, self.plant_door))
        self.approvals.start(approval_app(
            self.key, claim_secret, JwtVerifier(self.issuer.public, issuer=ISSUER, audience=self.approvals.url),
            POLICY, self.registry, PEOPLE))
        self.guard = McpGuard(
            connect(self.plant_url, plant_secret), POLICY, self.registry,
            ApprovedTools(str(self.folder / "approved_tools.json")), self.audit,
            ApprovalVerifier(self.key, SpentApprovals(str(self.folder / "spent.db"))),
            claims_from(self.approvals.url, claim_secret))
        self._guard.start(protected(self.guard.server, self.guard_url, ISSUER,
                                    JwtVerifier(self.issuer.public, issuer=ISSUER, audience=self.guard_url)))

    def close(self) -> None:
        for web in self._webs:  # all at once, so that they do not wait for each other
            web.stop(wait=False)
        for web in self._webs:
            web.stop()

    # --- the agent's side ---
    def agent_token(self, person: str = "olivia", agent: str = "maintenance-assistant", **changes) -> str:
        return self.issuer.token(person, agent, changes.pop("audience", self.guard_url), **changes)

    def call(self, tool: str, arguments: dict = {}, token: str = "") -> types.CallToolResult:
        """One tool call by an ordinary MCP client. Any client works: it only needs the address and a token."""
        async def go():
            async with connect(self.guard_url, token or self.agent_token())() as client:
                return await client.call_tool(tool, arguments)
        return asyncio.run(go())

    def tools(self, token: str = "") -> list:
        async def go():
            async with connect(self.guard_url, token or self.agent_token())() as client:
                return (await client.list_tools()).tools
        return asyncio.run(go())

    # --- the people's side ---
    def http(self, method: str, url: str, token: str = "", body=None) -> "tuple[int, object]":
        request = urllib.request.Request(url, None if body is None else json.dumps(body).encode(), method=method,
                                         headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json",
                                                  "Accept": "application/json, text/event-stream"})
        try:
            with urllib.request.urlopen(request, timeout=10) as reply:
                return reply.status, json.loads(reply.read())
        except urllib.error.HTTPError as problem:
            return problem.code, json.loads(problem.read() or b"null")

    def person_token(self, person: str, **changes) -> str:
        return self.issuer.token(person, changes.pop("client", PEOPLE), changes.pop("audience", self.approvals.url), **changes)

    def ask(self, tool: str, arguments: dict, person: str = "olivia") -> str:
        status, request = self.http("POST", f"{self.approvals.url}/requests", self.person_token(person),
                                    {"tool": tool, "arguments": arguments})
        assert status == 201, request
        return request["id"]

    def approve(self, number: str, person: str = "sam") -> int:
        return self.http("POST", f"{self.approvals.url}/requests/{number}/approve", self.person_token(person))[0]


@contextlib.contextmanager
def site():
    with tempfile.TemporaryDirectory() as folder:
        running = Site(folder)
        try:
            yield running
        finally:
            running.close()
