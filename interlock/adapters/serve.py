"""python -m interlock.adapters.serve guard | approvals | approve-tools

Runs the MCP guard or the approval service. All settings come from the environment, so that secrets are never on a
command line. A missing setting stops the start.
"""

from __future__ import annotations

import asyncio
import os
import sys
from functools import partial
from pathlib import Path
from urllib.parse import urlsplit

import httpx2
import uvicorn
from mcp.client.client import Client
from mcp.client.streamable_http import streamable_http_client
from mcp.server.auth.settings import AuthSettings
from mcp.server.transport_security import TransportSecuritySettings
from starlette.responses import JSONResponse
from starlette.routing import Route

from interlock.adapters.approvals import approval_app, claims_from
from interlock.adapters.mcp_guard import ApprovedTools, McpGuard, all_tools
from interlock.adapters.tokens import JwtVerifier
from interlock.approval import ApprovalVerifier, SpentApprovals
from interlock.audit import AuditError, AuditLog
from interlock.boundary import Policy
from interlock.registry import Registry


def setting(name: str) -> str:
    value = os.environ.get(f"INTERLOCK_{name}", "")
    if not value:
        raise SystemExit(f"error: set INTERLOCK_{name}")
    return value


class _Connection:
    """One connection to the server behind the guard, with the guard's own token and nothing from the caller."""

    def __init__(self, url: str, token: str, seconds: float):
        self._url, self._headers, self._seconds = url, {"Authorization": f"Bearer {token}"}, seconds

    async def __aenter__(self) -> Client:
        self._http = httpx2.AsyncClient(headers=self._headers, timeout=self._seconds)
        await self._http.__aenter__()
        try:
            self._client = Client(streamable_http_client(self._url, http_client=self._http),
                                  read_timeout_seconds=self._seconds)
            return await self._client.__aenter__()
        except BaseException:
            await self._http.__aexit__(None, None, None)
            raise

    async def __aexit__(self, *problem: object) -> None:
        try:
            await self._client.__aexit__(*problem)
        finally:
            await self._http.__aexit__(*problem)


def connect(url: str, token: str, seconds: float = 10.0) -> partial:
    return partial(_Connection, url, token, seconds)


def protected(server, url: str, issuer: str, verifier):
    """The web app for an MCP server at this address, open only to tokens that were issued for it."""
    host = urlsplit(url).netloc

    async def health(_):
        return JSONResponse({"ok": True})

    return server.streamable_http_app(
        streamable_http_path=urlsplit(url).path, stateless_http=True, json_response=True, token_verifier=verifier,
        auth=AuthSettings(issuer_url=issuer, resource_server_url=url, validate_token_resource=True),
        transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=True, allowed_hosts=[host],
                                                     allowed_origins=[]),
        custom_starlette_routes=[Route("/healthz", health)])


def _shared() -> tuple:
    issuer = setting("ISSUER")
    key = Path(setting("ISSUER_KEY_FILE")).read_text(encoding="utf-8")
    return (Policy.load(setting("POLICY")), Registry(setting("REGISTRY"), setting("STOPPED")),
            partial(JwtVerifier, key, issuer=issuer), issuer)


def open_state(folder: Path, audit_key: bytes) -> "tuple[AuditLog, SpentApprovals]":
    """The audit log and the list of used approvals. They are made together, so if only one is there, the other was lost."""
    spent = folder / "spent.db"
    log = AuditLog(str(folder / "audit.jsonl"), audit_key, create=not spent.exists())
    if not log.head().startswith("0 ") and not spent.exists():
        raise AuditError(f"the audit log has entries, but {spent} is missing. Without it, an approval could be used twice")
    return log, SpentApprovals(str(spent))


def guard_app():
    policy, registry, verifier, issuer = _shared()
    state, url = Path(setting("STATE")), setting("URL")
    log, spent = open_state(state, setting("AUDIT_KEY").encode())
    guard = McpGuard(
        connect(setting("SERVER_URL"), setting("SERVER_TOKEN")), policy, registry,
        ApprovedTools(setting("APPROVED_TOOLS")), log,
        ApprovalVerifier(setting("APPROVAL_KEY").encode(), spent),
        claims_from(setting("APPROVALS_URL"), setting("CLAIM_SECRET")))
    return protected(guard.server, url, issuer, verifier(audience=url))


def approvals_app():
    policy, registry, verifier, _ = _shared()
    return approval_app(setting("APPROVAL_KEY").encode(), setting("CLAIM_SECRET"),
                        verifier(audience=setting("APPROVALS_URL")), policy, registry, setting("PEOPLE_CLIENT"))


async def _approve_tools() -> None:
    async with connect(setting("SERVER_URL"), setting("SERVER_TOKEN"))() as client:
        tools = await all_tools(client)
    ApprovedTools.write(setting("APPROVED_TOOLS"), tools)
    print(f"wrote {len(tools)} tool definitions to {setting('APPROVED_TOOLS')}. Read them before you use the file.")


def main() -> int:
    what = sys.argv[1] if len(sys.argv) == 2 else ""
    if what == "approve-tools":
        asyncio.run(_approve_tools())
        return 0
    apps = {"guard": guard_app, "approvals": approvals_app}
    if what not in apps:
        print(__doc__, file=sys.stderr)
        return 2
    if os.environ.get("OTEL_EXPORTER_OTLP_ENDPOINT"):
        from interlock.adapters.telemetry import start
        start(f"interlock-{what}")
    uvicorn.run(apps[what](), host=os.environ.get("INTERLOCK_LISTEN", "127.0.0.1"),
                port=int(setting("PORT")), access_log=False)
    return 0


if __name__ == "__main__":
    sys.exit(main())
