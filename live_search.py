"""Read-only smoke test and command-line client for the plugin's remote server."""
import argparse
import asyncio
import json
from pathlib import Path

from jsonschema import validate
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client


async def search(*, query=None, destination=None, category=None,
                 knownDeadlineOnly=None, limit=5):
    filters = {k: v for k, v in locals().items() if v is not None}
    config = json.loads(Path(__file__).with_name(".mcp.json").read_text())
    url = config["mcpServers"]["youthopps"]["url"]
    async with asyncio.timeout(30), streamable_http_client(url) as (read, write, _):
        async with ClientSession(read, write) as session:
            await session.initialize()
            tools = (await session.list_tools()).tools
            tool = next(t for t in tools if t.name == "search_opportunities")
            validate(filters, tool.inputSchema)
            result = await session.call_tool(tool.name, filters)
            data = result.structuredContent
            if result.isError or not data or not data.get("generated") or not isinstance(data.get("results"), list):
                raise ValueError("Invalid live search response")
            return {"generated": data["generated"], "results": data["results"]}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--query")
    parser.add_argument("--destination", type=str.upper)
    parser.add_argument("--category")
    parser.add_argument("--known-deadline-only", dest="knownDeadlineOnly",
                        action="store_true", default=None)
    parser.add_argument("--limit", type=int, default=5)
    args = parser.parse_args()
    try:
        print(json.dumps(asyncio.run(search(**vars(args))), ensure_ascii=False, indent=2))
    except Exception as exc:
        parser.exit(1, f"Live search failed. Check filters and MCP connection. {exc}\n")
