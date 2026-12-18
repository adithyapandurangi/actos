"""A small MCP server for the tests (stdio): an echo tool, a sending tool, a deleting tool and a paying tool."""
from mcp.server import MCPServer

srv = MCPServer("fake")


@srv.tool()
def echo(text: str, times: int = 1) -> str:
    """Repeat the text."""
    return text * times


@srv.tool()
def send_message(channel: str, text: str) -> str:
    """Post a message to a channel."""
    return f"sent to {channel}"


@srv.tool()
def delete_note(note_id: str) -> str:
    """Delete a note."""
    return f"deleted {note_id}"


@srv.tool()
def pay_invoice(invoice: str) -> str:
    """Pay an invoice with the saved card."""
    return "paid"


@srv.tool()
def fail() -> str:
    """Always fails."""
    raise ValueError("broken on purpose")


srv.run("stdio")
