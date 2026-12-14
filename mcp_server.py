"""Serve Loop Engineering instructions and legacy footer parsing over MCP."""

from mcp.server.mcpserver import MCPServer

from loop_plugin import PROTOCOL_TEXT, get_system_prompt, verify_response_tag

mcp = MCPServer(
    "Loop Engineering",
    version="2.5.0",
    instructions="Use the protocol when the user asks to solve a task iteratively.",
)


@mcp.prompt()
def loop_engineering_system_prompt(mode: str = "AUTO") -> str:
    """Work through a task with focused checks and brief updates."""
    return get_system_prompt(mode)


@mcp.tool()
def get_loop_protocol(mode: str = "AUTO") -> str:
    """Get the work-and-check instructions for this task."""
    return get_system_prompt(mode)


@mcp.tool()
def verify_loop_status(response_text: str) -> dict:
    """Read the claim in a legacy status footer."""
    return verify_response_tag(response_text)


@mcp.resource("loop://protocol")
def protocol_resource() -> str:
    """Read the protocol text."""
    return PROTOCOL_TEXT


def main() -> None:
    mcp.run(transport="stdio")


if __name__ == "__main__":
    main()
