# n8n-nodes-xpenvo

[Xpenvo Agents](https://agents.xpenvo.com) node for [n8n](https://n8n.io): hard spending limits
for AI workflows.

Model calls get their hard limit through your OpenAI or Anthropic credential: set its Base URL to
Xpenvo and add the header `X-Xpenvo-Key` ([n8n guide](https://agents.xpenvo.com/guides/n8n-spending-limit)).
This node covers the rest of the workflow:

| Operation | What it does |
| --- | --- |
| Get Status | What the agent key can still spend. Free; changes nothing. Use it before expensive work. |
| Charge Spend | Check a known tool cost (search API, scraping, paid tool) against the budget and charge it. |
| Hold Spend | Hold the most a tool call could cost, when the price is not known in advance. |
| Settle Hold | Charge the real cost of a hold and free the rest. |
| Release Hold | Free a hold that was not used. |

When Xpenvo refuses, the node can output `allowed: false` with the reason (so an IF node can
branch) or stop the workflow with an error. Optional Run ID, Step and Customer ID apply per-run and
per-customer limits; use your own ids, never an email address.

The node can also be used as a tool by n8n's AI Agent.

## Installation

In n8n: **Settings → Community Nodes → Install**, and enter `n8n-nodes-xpenvo`.
See n8n's [community nodes guide](https://docs.n8n.io/integrations/community-nodes/installation/).

## Credential

**Xpenvo Agents API**: an agent key (`xpv_...`) from the Xpenvo dashboard, under Agent keys.
n8n stores it encrypted. Saving the credential checks the key for free.

## Privacy

No dependencies. The node sends only what you put in its fields, plus the agent key, to Xpenvo
Agents. It never sends your prompts.

## Development

Written in TypeScript with n8n's own [`n8n-node` tool](https://docs.n8n.io/integrations/creating-nodes/build/n8n-node/):

```
npm ci
npm run lint
npm run build
```

Releases are built and published by GitHub Actions from
[this repository](https://github.com/Joel-hub-dotcom/xpenvo-agents-sdk), with npm provenance.

MIT licence. Questions: agents@xpenvo.com
