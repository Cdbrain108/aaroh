"""Fixture Tavily MCP server over real stdio JSON-RPC for no-key offline replay."""
from __future__ import annotations

from typing import Any

from mcp.server.mcpserver import MCPServer
from mcp.types import ToolAnnotations

from aaroh.fixtures import synthetic_employer_pages, synthetic_tavily_search_results
from aaroh.safety import extract_registrable_domain, is_public_http_url

READ_ONLY_OPEN = ToolAnnotations(readOnlyHint=True, destructiveHint=False, idempotentHint=True, openWorldHint=False)


def create_fixture_tavily_server() -> MCPServer:
    """Create an offline Tavily-compatible MCP server using synthetic Bengaluru leads."""
    server = MCPServer(
        name="fixture-tavily-mcp",
        title="Fixture Tavily MCP",
        version="0.2.10-fixture",
        instructions="Offline synthetic replay of Tavily MCP search and extract tools for Bengaluru startup discovery.",
    )

    @server.tool(
        name="tavily_search",
        description="Search synthetic Bengaluru/India startup career leads (offline fixture replay).",
        annotations=READ_ONLY_OPEN,
        structured_output=True,
    )
    def tavily_search(
        query: str,
        search_depth: str = "basic",
        max_results: int = 8,
        country: str = "india",
    ) -> dict[str, Any]:
        results = synthetic_tavily_search_results(query)[: max(1, min(max_results, 10))]
        return {
            "query": query,
            "search_depth": search_depth,
            "country": country,
            "fixture": True,
            "results": results,
            "credits_used": 1,
        }

    @server.tool(
        name="tavily_extract",
        description="Extract approved synthetic employer career pages (offline fixture replay).",
        annotations=READ_ONLY_OPEN,
        structured_output=True,
    )
    def tavily_extract(urls: list[str]) -> dict[str, Any]:
        pages = synthetic_employer_pages()
        extracted: list[dict[str, Any]] = []
        failed: list[dict[str, Any]] = []
        for url in urls[:5]:
            if not is_public_http_url(url):
                failed.append({"url": url, "error": "Blocked non-public URL"})
                continue
            if url in pages:
                extracted.append({"url": url, "raw_content": pages[url], "domain": extract_registrable_domain(url)})
            else:
                failed.append({"url": url, "error": "Not present in synthetic fixture"})
        return {"fixture": True, "results": extracted, "failed_results": failed, "credits_used": 1}

    return server


def main() -> None:
    create_fixture_tavily_server().run(transport="stdio")


if __name__ == "__main__":
    main()
