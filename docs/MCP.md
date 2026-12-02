# MCP server

Open-P25 includes a [Model Context Protocol](https://modelcontextprotocol.io) server, so external AI clients you already use
(Claude Desktop, Claude Code, other MCP clients) can search and organize traffic. Open-P25 itself has no chatbot or agent.

* Endpoint: `https://<host>/mcp` (Streamable HTTP, stateless)
* Auth: `Authorization: Bearer <token>`
* Enable it under **Admin → MCP** and create a token there. The token is shown **once**.

## Scopes

| Scope | Tools |
|---|---|
| `search` | search/get transmissions (transcripts, audio links), list talkgroups/radios/categories, paging events, traffic groups, summary data |
| `groups` | create/update traffic groups, add/remove transmissions |
| `export` | create PDF/XLSX/audio exports, check status, download results |
| `directory` | rename talkgroups, set talkgroup categories, set radio aliases |
| `admin` | protect/unprotect recordings, correct transcripts, delete traffic groups, requeue transcription, system status, audit log |

New tokens get `search`, `groups`, `export` and `directory`. **`admin` is never granted by default**, so select it explicitly.
Tokens are system-level credentials and are not limited to a profile's talkgroups, so issue them only to clients you trust with
all traffic. Every tool call is written to the audit log as `mcp:<token-name>#<id>`. Tokens can be rotated or revoked at any time under
**Admin → MCP**.

Audio and export downloads referenced in tool results (`/api/token/audio/{id}`, `/api/token/exports/{id}/download`) accept
the same bearer token.

## Client configuration

**Claude Code:**

```bash
claude mcp add --transport http open-p25 https://scanner.example.com/mcp --header "Authorization: Bearer op25_xxx"
```

**Clients that use a JSON config (`mcpServers`):**

```json
{
  "mcpServers": {
    "open-p25": {
      "type": "http",
      "url": "https://scanner.example.com/mcp",
      "headers": { "Authorization": "Bearer op25_xxx" }
    }
  }
}
```

For clients that only support stdio, use a bridge such as `npx mcp-remote https://scanner.example.com/mcp --header "Authorization: Bearer op25_xxx"`.

If the site is behind Cloudflare Access, add a bypass or service-token policy for `/mcp` and `/api/token/*`.
