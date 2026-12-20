# Kronos Agent OS workspace assets for Sigma

These assets are a starting point for connecting Sigma to Kronos Agent OS. The MCP server is implemented in Sigma at `app.mcp.sigma_mcp_server`; tool discovery is generated from `app.kronos.tools` (currently 201 tools).

1. Set the same private `SIGMA_KRONOS_TOKEN` in Sigma and Kronos' MCP process environment.
2. Configure a static stdio MCP server in Kronos using `mcp-server.example.yaml` (adapt field names to your installed Kronos release).
3. Install/copy `skill-packs/sigma-operator` into the Kronos workspace skill-pack directory.
4. Keep the operator profile paper-only and require explicit human confirmation for destructive actions.
5. Start with read-only tools and review the audit log before enabling write tools.

Do not commit a real token. Do not enable live trading through this integration.
