# Xpenvo Agents MCP server

Lets an AI agent see what its budget has left, and check and record tool spending (search APIs,
scraping, paid tools) against hard limits set in [Xpenvo Agents](https://agents.xpenvo.com).

Model calls get their limit by pointing the agent's provider base URL at Xpenvo
([setup guide](https://agents.xpenvo.com/docs)). This server covers the rest.

## Tools

| Tool | What it does |
| --- | --- |
| `xpenvo_status` | What the agent can still spend. Free; changes nothing. |
| `xpenvo_charge` | Check a known tool cost against the budget and charge it. If refused, skip the paid call. |
| `xpenvo_hold` | Hold the most a tool call could cost when the price is not known in advance. |
| `xpenvo_settle` | Charge the real cost of a hold and free the rest. |
| `xpenvo_release` | Free a hold that was not used. |

The same budgets, per-run and per-customer limits, approvals and kill switch apply as for model calls.

`xpenvo_charge` and `xpenvo_hold` take an optional `once` id (for example a job id): a second charge or hold with the same id within 24 hours is refused and not charged.

## Setup

Create a key under **Xpenvo keys** at [agents.xpenvo.com/app](https://agents.xpenvo.com/app) (free to start), then add the server to your client.

Claude Code:

```sh
claude mcp add xpenvo --env XPENVO_KEY=xpv_... -- npx -y xpenvo-mcp
```

Cursor, Claude Desktop and other clients (`mcpServers` JSON):

```json
{
  "mcpServers": {
    "xpenvo": {
      "command": "npx",
      "args": ["-y", "xpenvo-mcp"],
      "env": { "XPENVO_KEY": "xpv_..." }
    }
  }
}
```

Optional settings: `XPENVO_RUN` and `XPENVO_CUSTOMER` (default run and end-customer ids: your own
ids, never an email address) and `XPENVO_BASE_URL`.

## Privacy

No dependencies. The server sends only the tool arguments and your Xpenvo key to Xpenvo Agents,
and never your prompts. It never prints your key.

MIT licence. Questions: agents@xpenvo.com
