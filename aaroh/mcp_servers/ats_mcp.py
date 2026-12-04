"""Project-owned read-only Aaroh ATS MCP server (Greenhouse, Lever, Ashby)."""
from __future__ import annotations

import os
import sys
from typing import Any

from mcp.server.mcpserver import MCPServer
from mcp.types import ToolAnnotations

from aaroh.ats_adapters import fetch_ats_board, parse_board

READ_ONLY_ANNOTATIONS = ToolAnnotations(
    readOnlyHint=True,
    destructiveHint=False,
    idempotentHint=True,
    openWorldHint=True,
)


def create_ats_mcp_server(*, fixture_mode: bool = False) -> MCPServer:
    """Create the Aaroh ATS MCP server exposing typed read-only board tools."""
    server = MCPServer(
        name="aaroh-ats",
        title="Aaroh ATS MCP",
        version="1.0.0",
        instructions=(
            "Read-only ATS verification server for Greenhouse, Lever, Lever EU, and Ashby. "
            "Pass configured board_id values like greenhouse:slug, lever:slug, or ashby:slug."
        ),
    )

    @server.tool(
        name="list_public_postings",
        description="List normalized public job postings from an approved Greenhouse, Lever, or Ashby board.",
        annotations=READ_ONLY_ANNOTATIONS,
        structured_output=True,
    )
    async def list_public_postings(
        board_id: str,
        cursor: str | None = None,
        etag: str | None = None,
    ) -> dict[str, Any]:
        use_fixture = fixture_mode or os.getenv("AAROH_ATS_FIXTURE", "0") == "1"
        return await fetch_ats_board(board_id, cursor=cursor, etag=etag, fixture_mode=use_fixture)

    @server.tool(
        name="get_public_posting",
        description="Fetch normalized evidence for one official posting ID from an approved ATS board.",
        annotations=READ_ONLY_ANNOTATIONS,
        structured_output=True,
    )
    async def get_public_posting(board_id: str, posting_id: str) -> dict[str, Any]:
        use_fixture = fixture_mode or os.getenv("AAROH_ATS_FIXTURE", "0") == "1"
        board = parse_board(board_id)
        result = await fetch_ats_board(board["key"], fixture_mode=use_fixture, page_limit=500)
        if not result.get("ok"):
            return {"ok": False, "board_id": board["key"], "posting_id": posting_id, "error": result.get("error")}
        for item in result.get("postings", []):
            if item.get("requisition_id") == posting_id or item.get("job_id") == f"{board['key']}:{posting_id}":
                return {"ok": True, "board_id": board["key"], "posting": item}
        return {"ok": False, "board_id": board["key"], "posting_id": posting_id, "error": "Posting not found"}

    return server


def main() -> None:
    fixture = "--fixture" in sys.argv or os.getenv("AAROH_ATS_FIXTURE", "0") == "1"
    server = create_ats_mcp_server(fixture_mode=fixture)
    server.run(transport="stdio")


if __name__ == "__main__":
    main()
