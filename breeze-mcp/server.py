from mcp.server.mcpserver import MCPServer
from mcp.types import ToolAnnotations

server = MCPServer("ICICI Direct Breeze")
read = server.tool(annotations=ToolAnnotations(readOnlyHint=True, destructiveHint=False))
from breezex import api

for tool in (api.quote, api.history, api.option_chain, api.holdings, api.portfolio,
             api.positions, api.orders, api.funds, api.margins):
    read(tool)


if __name__ == "__main__":
    import credentials
    credentials.load()
    server.run(transport="stdio")
