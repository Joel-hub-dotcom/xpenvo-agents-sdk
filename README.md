# Xpenvo Agents: SDKs and plugins

Open-source (MIT) clients for [Xpenvo Agents](https://agents.xpenvo.com), hard spending limits for AI agents:
budgets per agent, run and end customer that are checked before each request is sent, loop detection,
approvals and a kill switch. The service itself runs at agents.xpenvo.com; this repository holds only the
small pieces that run on your side, so you can read exactly what they send.

| Folder | What it is | Install |
| --- | --- | --- |
| [`js/`](js) | JavaScript and TypeScript SDK | `npm install xpenvo` |
| [`python/`](python) | Python SDK | `pip install xpenvo` |
| [n8n-nodes-xpenvo](https://github.com/Joel-hub-dotcom/n8n-nodes-xpenvo) (own repository) | n8n community node | `n8n-nodes-xpenvo` (Settings, Community Nodes) |
| [`mcp/`](mcp) | MCP server for Claude Code, Cursor and other MCP clients | `npx -y xpenvo-mcp` |
| [`langchain/`](langchain) | LangChain and LangGraph: agent middleware, model helpers, tool-cost charging, typed budget errors | `pip install langchain-xpenvo` |

Docs: https://agents.xpenvo.com/docs. Free to start: https://agents.xpenvo.com

## The SDKs

Small helpers for agents that send their AI requests through Xpenvo Agents. You keep using your
provider's own SDK (OpenAI, Anthropic and others); these helpers only:

1. give the Xpenvo address for each provider,
2. add your agent key and the optional run, step and end-customer labels,
3. wait for a person to approve a big request, then send it again,
4. tell you, in plain words, why Xpenvo stopped a request,
5. name cheaper fallback models and choose fail-open or fail-closed,
6. check and record spending that is not a model call (tools, search APIs),
7. tell you how much the key can still spend.

No dependencies. Your prompts and answers go only to Xpenvo and your provider, exactly as before.
Never put an email address or other personal data in run, step or customer labels; use your own ids.

Each SDK is also one file: you can download it from `https://agents.xpenvo.com/sdk/...` and save it
next to your agent's code instead of installing the package.

| Folder | Language | SDK file | Sample agents |
| --- | --- | --- | --- |
| [`js/`](js) | JavaScript and TypeScript (Node 18+, Deno, Bun, Workers) | `xpenvo.mjs` (types: `xpenvo.d.mts`) | `openai-agent.mjs`, `anthropic-agent.mjs` |
| [`python/`](python) | Python 3.9+ | `xpenvo.py` | `openai_agent.py`, `anthropic_agent.py` |

### Provider addresses

| Provider | JavaScript | Python |
| --- | --- | --- |
| OpenAI | `x.baseURL('openai')` | `x.base_url("openai")` |
| Anthropic | `x.baseURL('anthropic')` | `x.base_url("anthropic")` |
| Google Gemini (OpenAI-compatible) | `x.baseURL('gemini')` | `x.base_url("gemini")` |
| Mistral | `x.baseURL('mistral')` | `x.base_url("mistral")` |
| OpenRouter | `x.baseURL('openrouter')` | `x.base_url("openrouter")` |
| Azure OpenAI | `x.baseURL('azure', 'my-resource')` | `x.base_url("azure", "my-resource")` |
| Amazon Bedrock (Converse, with a Bedrock API key) | `x.baseURL('bedrock', 'us-east-1')` | `x.base_url("bedrock", "us-east-1")` |

Azure deployments must be added under Developers in the dashboard first, so Xpenvo knows which
model each deployment runs and can price it.

### JavaScript

```js
import OpenAI from 'openai'
import { xpenvo, newRunId, reason, REASONS } from './xpenvo.mjs'

const x = xpenvo({ key: process.env.XPENVO_KEY, run: newRunId(), customer: 'customer-42' })
const client = new OpenAI({ apiKey: process.env.OPENAI_API_KEY, baseURL: x.baseURL('openai'), fetch: x.fetch })
```

`x.fetch` adds the headers and, when a request needs approval, waits (polling every 5 seconds, up to
10 minutes) and then sends the same request again. If your SDK has no `fetch` option, pass
`defaultHeaders: x.headers()` and wrap calls in `x.withApproval(() => ...)`.

### Python

```python
import os
from openai import OpenAI
from xpenvo import Xpenvo, new_run_id, reason, REASONS

x = Xpenvo(key=os.environ["XPENVO_KEY"], run=new_run_id(), customer="customer-42")
client = OpenAI(base_url=x.base_url("openai"), default_headers=x.headers())
reply = x.with_approval(lambda: client.chat.completions.create(...))
```

### Cheaper fallback models, fail-open, tool spending and status

```js
const x = xpenvo({
  key: process.env.XPENVO_KEY,
  fallbackModel: ['gpt-5-mini', 'gpt-5-nano'], // used when a money limit would block the request
  failOpen: true,                               // if Xpenvo is down, go straight to the provider
  onUnmetered: info => console.warn('sent without a budget check', info.reason),
})

await x.spend({ label: 'serpapi', usd: 0.005 })           // check and charge a known price
const h = await x.spend({ label: 'browser', maxUsd: 0.5 }) // hold the most it could cost
await x.settle(h.id, 0.12)                                 // or x.release(h.id)
const { canSpend, leftUsd } = await x.status()
```

```python
x = Xpenvo(key=os.environ["XPENVO_KEY"], fallback_model=["gpt-5-mini"], fail_open=True)
x.spend("serpapi", usd=0.005)
h = x.spend("browser", max_usd=0.5); x.settle(h["id"], 0.12)
print(x.status()["leftUsd"])
```

`fallbackModel` / `fallback_model` sends the `X-Xpenvo-Fallback-Model` header; the reply carries
`x-xpenvo-fallback` when a cheaper model was used. Rules, safety stops and approvals are never
bypassed. `failOpen` / `fail_open` sends `X-Xpenvo-Fail-Open: true`: only when Xpenvo cannot check
the budget is the request sent unmetered (marked `x-xpenvo-unmetered`). In JavaScript, `x.fetch`
also sends the request straight to the provider when Xpenvo cannot be reached at all. A refused
spend throws an error with `.code` (JavaScript) or raises `SpendRefused` (Python).

### When Xpenvo stops a request

| Status | Meaning |
| --- | --- |
| 402 | Money: a budget, per-request, customer, run or hourly limit, or approval needed (header `x-xpenvo-approval`) |
| 403 | A rule or safety stop: kill switch, paused key or budget, provider/model/time rules, loop or spend spike |
| 429 | Too many requests a minute; wait for `retry-after` |

The short code is always in the `x-xpenvo-error` header; `reason(err)` reads it and `REASONS` explains it.

## Security

Please report security problems privately as described at https://agents.xpenvo.com/.well-known/security.txt,
not in public issues.

## License

MIT. See each folder's LICENSE file.
