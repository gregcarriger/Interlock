"""A local stand-in for the Claude API, so the real SDK and its CLI run offline and free.

It answers from a list and keeps every request, which shows exactly what a model would be offered.
"""

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


class FakeClaudeAPI:
    def __init__(self, replies):
        """replies: a string for text, or {"name", "arguments"} for a tool call."""
        self.replies, self.requests = list(replies), []
        api = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def _send(self, status, body=b"", kind="application/json"):
                self.send_response(status)
                self.send_header("content-type", kind)
                self.send_header("content-length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self):
                self._send(404)

            do_HEAD = do_GET

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers.get("content-length", 0))) or b"{}")
                if self.path.split("?")[0] != "/v1/messages":
                    return self._send(404)
                api.requests.append(body)
                events = api._events(body)
                if body.get("stream"):
                    lines = [f"event: {k}\ndata: {json.dumps({'type': k, **v})}\n\n" for k, v in events]
                    return self._send(200, "".join(lines).encode(), "text/event-stream")
                message, block = events[0][1]["message"], events[1][1]["content_block"]
                delta, end = events[2][1]["delta"], events[4][1]
                block.update({"text": delta["text"]} if "text" in delta
                             else {"input": json.loads(delta["partial_json"])})
                message.update(content=[block], stop_reason=end["delta"]["stop_reason"])
                message["usage"].update(end["usage"])
                self._send(200, json.dumps(message).encode())

        self._server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.env = {"ANTHROPIC_BASE_URL": f"http://127.0.0.1:{self._server.server_port}",
                    "ANTHROPIC_API_KEY": "not-a-real-key", "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1"}
        threading.Thread(target=self._server.serve_forever, daemon=True).start()

    def close(self):
        self._server.shutdown()
        self._server.server_close()

    def _events(self, body):
        reply, n = self.replies.pop(0) if self.replies else "done", len(self.requests)
        if isinstance(reply, str):
            block, stop = {"type": "text", "text": ""}, "end_turn"
            delta = {"type": "text_delta", "text": reply}
        else:
            block, stop = {"type": "tool_use", "id": f"toolu_{n}", "name": reply["name"], "input": {}}, "tool_use"
            delta = {"type": "input_json_delta", "partial_json": json.dumps(reply["arguments"])}
        message = {"id": f"msg_{n}", "type": "message", "role": "assistant", "model": body["model"], "content": [],
                   "stop_reason": None, "stop_sequence": None, "usage": {"input_tokens": 100, "output_tokens": 1}}
        return [("message_start", {"message": message}),
                ("content_block_start", {"index": 0, "content_block": block}),
                ("content_block_delta", {"index": 0, "delta": delta}),
                ("content_block_stop", {"index": 0}),
                ("message_delta", {"delta": {"stop_reason": stop, "stop_sequence": None},
                                   "usage": {"output_tokens": 20}}),
                ("message_stop", {})]
