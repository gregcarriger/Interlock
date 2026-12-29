"""The synthetic plant as an ordinary MCP server. It knows nothing about Interlock and checks no action.

python -m examples.plant_mcp.server      settings: INTERLOCK_SERVER_URL, INTERLOCK_SERVER_TOKEN, INTERLOCK_PORT
"""

import hmac
import json
import os

import uvicorn
from mcp import types
from mcp.server.auth.provider import AccessToken, TokenVerifier
from mcp.server.lowlevel.server import Server

from examples.plant_assistant.plant import DESCRIPTIONS, POLICY, Plant
from interlock.adapters.serve import protected, setting


class OneSecret(TokenVerifier):
    """Lets in only the guard. A real server would use its own authorization server here."""

    def __init__(self, secret: str, url: str):
        self._secret, self._url, self.seen = secret, url, []

    async def verify_token(self, token):
        self.seen.append(token)
        if not hmac.compare_digest(token.encode(), self._secret.encode()):
            return None
        return AccessToken(token="", client_id="guard", scopes=[], resource=self._url)


def plant_server(plant: Plant, descriptions: dict = DESCRIPTIONS) -> Server:
    """descriptions is read for every request, so a test can change a tool while it is in use."""

    async def list_tools(_context, _params):
        return types.ListToolsResult(tools=[
            types.Tool(name=name, description=text, input_schema=POLICY.schemas[name].json_schema())
            for name, text in descriptions.items()])

    async def call_tool(_context, params):
        try:
            output, failed = plant.tools()[params.name](**(params.arguments or {})), False
        except (KeyError, TypeError) as exc:
            output, failed = f"{type(exc).__name__}", True
        text = "done" if output is None else output if isinstance(output, str) else json.dumps(output)
        return types.CallToolResult(content=[types.TextContent(type="text", text=text)], is_error=failed)

    return Server("synthetic-plant", on_list_tools=list_tools, on_call_tool=call_tool)


def plant_app(plant: Plant, url: str, secret: str, descriptions: dict = DESCRIPTIONS):
    return protected(plant_server(plant, descriptions), url, "https://not-used.example", OneSecret(secret, url))


if __name__ == "__main__":
    address = setting("SERVER_URL")
    uvicorn.run(plant_app(Plant(), address, setting("SERVER_TOKEN")),
                host=os.environ.get("INTERLOCK_LISTEN", "127.0.0.1"), port=int(setting("PORT")), access_log=False)
