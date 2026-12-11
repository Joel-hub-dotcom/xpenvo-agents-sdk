# xpenvo

Hard spending limits for AI agents. This is the small helper library for
[Xpenvo Agents](https://agents.xpenvo.com): it points your existing provider SDK at Xpenvo, adds your
Xpenvo key, waits for approvals and tells you why a request was stopped.

You keep using your provider's own SDK (OpenAI, Anthropic, Gemini, Mistral, OpenRouter, Azure OpenAI,
Amazon Bedrock). No dependencies. Node 18+, Deno, Bun and Cloudflare Workers.

```sh
npm install xpenvo
```

```js
import OpenAI from 'openai'
import { xpenvo, newRunId } from 'xpenvo'

const x = xpenvo({ key: process.env.XPENVO_KEY, run: newRunId(), customer: 'customer-42' })
const client = new OpenAI({ apiKey: process.env.OPENAI_API_KEY, baseURL: x.baseURL('openai'), fetch: x.fetch })
```

What it does:

1. gives the Xpenvo address for each provider (`x.baseURL('anthropic')`, `x.baseURL('azure', 'my-resource')` ...),
2. adds your Xpenvo key and the optional run, step and end-customer labels,
3. waits for a person to approve a big request, then sends it again,
4. tells you, in plain words, why Xpenvo stopped a request (`reason(err)`, `REASONS`),
5. names cheaper fallback models and chooses fail-open or fail-closed,
6. checks and records spending that is not a model call, such as tools and search APIs (`x.spend`),
7. tells you how much the key can still spend (`x.status()`).

**Send only once.** For work that must happen once, such as handling a Stripe webhook, use
`x.with({ once: event.id })`. The first request with that id is sent; copies within 24 hours are
stopped before the provider with `duplicate_request` and not charged.

Your prompts and answers go only to Xpenvo and your provider, exactly as before. Never put an email
address or other personal data in run, step or customer labels; use your own ids.

Setup guide: https://agents.xpenvo.com/docs · Security: https://agents.xpenvo.com/security

Xpenvo Agents is free to start: https://agents.xpenvo.com
