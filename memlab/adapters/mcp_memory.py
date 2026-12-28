"""MCP memory server (@modelcontextprotocol/server-memory): one entity with one observation per fact."""
import json
import os
import shutil
from pathlib import Path

from . import register
from ._mcp import McpClient, text_of
from ..adapter import ClientError, System

PACKAGE = "mcp-memory/node_modules/@modelcontextprotocol/server-memory"


def systems_dir():
    root = os.environ.get("MEMLAB_SYSTEMS")
    lab = os.environ.get("MEMLAB_LAB") or Path(__file__).resolve().parents[2] / "lab"
    return Path(root).expanduser().resolve() if root else Path(lab).expanduser().resolve() / "systems"


class McpMemory(System):
    name = "mcp-memory"
    promise_key = "MCP memory server"
    previous = "mcp-memory@2.1.1"

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.package = systems_dir() / PACKAGE
        self.node = Path(os.environ.get("MEMLAB_NODE") or shutil.which("node") or "~/.local/bin/node").expanduser()
        self.memory_file = self.data / "memory.jsonl"
        self.env["MEMORY_FILE_PATH"] = str(self.memory_file.resolve())

    def use(self, which):
        super().use(which)
        self.package = systems_dir() / PACKAGE.replace(self.name, self.installed_name(), 1)

    def version(self):
        return json.loads((self.package / "package.json").read_text())["version"]

    def query_for(self, fact):
        return fact.subject  # search_nodes is a substring match of the whole query

    def open_client(self, label):
        return McpMemoryClient(self, label, [self.node, self.package / "dist" / "index.js"])


class McpMemoryClient(McpClient):
    def save_call(self, fact):
        entity = {"name": fact.subject, "entityType": "fact", "observations": [fact.sentence]}
        return "create_entities", {"entities": [entity]}

    def saved(self, fact, result):
        """The first text block lists the entities that were created. An existing name is left out of the
        list and named in a second block; the answer is not an error."""
        text = text_of(result)
        try:
            names = [e["name"] for e in json.loads(result["content"][0]["text"])]
        except (ValueError, TypeError, KeyError, IndexError):
            raise ClientError(f"unreadable answer to create_entities: {text[:500]}") from None
        if fact.subject not in names:
            raise ClientError(f"nothing was created: {text[:500]}")
        return {"name": fact.subject, "observation": fact.sentence}

    def _graph(self, tool, arguments, timeout):
        text = text_of(self.tool(tool, arguments, timeout))
        try:
            return json.loads(text)
        except ValueError:
            raise ClientError(f"unreadable answer to {tool}: {text[:500]}") from None

    def search(self, query, k, timeout):
        graph = self._graph("search_nodes", {"query": query}, timeout)
        return [json.dumps(e) for e in graph["entities"][:k]]

    def listing(self, token, timeout=30.0):
        graph = self._graph("read_graph", {}, timeout)
        return sum(token in o for e in graph["entities"] for o in e["observations"])

    def delete(self, ack, timeout):
        def call():
            result = self.tool("delete_entities", {"entityNames": [ack.id["name"]]}, timeout)
            return ack.id, text_of(result)
        return self._ack(call)

    def change(self, ack, new_fact, timeout):
        """The documented way: there is no update tool, so delete the observation, then add one."""
        name = ack.id["name"]

        def call():
            removed = self.tool("delete_observations", {"deletions": [
                {"entityName": name, "observations": [ack.id["observation"]]}]}, timeout)
            added = self.tool("add_observations", {"observations": [
                {"entityName": name, "contents": [new_fact.sentence]}]}, timeout)
            if new_fact.token not in text_of(added):
                raise ClientError(f"observation not added: {text_of(added)[:500]}")
            return {"name": name, "observation": new_fact.sentence}, f"{text_of(removed)}\n{text_of(added)}"
        return self._ack(call)

    def settle(self, timeout):
        return "no-op: the server has no background work"


register(McpMemory)
