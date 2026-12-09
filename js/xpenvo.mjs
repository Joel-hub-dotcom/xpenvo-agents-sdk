/**
 * Xpenvo Agents for JavaScript and TypeScript. No dependencies; works in Node 18+, Deno, Bun,
 * Cloudflare Workers and browsers' server-side runtimes.
 *
 * It does a few small things for an agent that already uses a provider's own SDK:
 *   1. gives the Xpenvo address for each provider (baseURL),
 *   2. adds your agent key and the optional run, step and end-customer labels (headers),
 *   3. waits for a person to approve a big request, then sends it again (fetch / withApproval),
 *   4. tells you why Xpenvo stopped a request (reason),
 *   5. names cheaper models to fall back to when money runs short (fallbackModel),
 *   6. optionally keeps your agent running if Xpenvo itself is down (failOpen),
 *   7. checks and records spending that is not a model call: tools, search APIs (spend),
 *   8. tells you how much this key can still spend (status).
 *
 * Privacy: it never reads, logs or sends your prompts anywhere except to Xpenvo, exactly as your
 * agent would without it. Run, step and customer labels must be your own ids, never an email.
 */

export const DEFAULT_BASE = 'https://agents.xpenvo.com'
const TAG = /^[A-Za-z0-9_.:-]{1,64}$/

/** Why Xpenvo stopped a request, as a short code (see REASONS), or null if it was not Xpenvo. */
export function reason(errOrResponse) {
  const h = errOrResponse?.headers
  if (!h) return null
  const v = typeof h.get === 'function' ? h.get('x-xpenvo-error') : h['x-xpenvo-error']
  return typeof v === 'string' && v ? v : null
}

/** Plain-language meaning of each reason code. */
export const REASONS = {
  over_budget: 'A budget would go over its limit.',
  request_limit: 'One request could cost more than the per-request limit.',
  customer_limit: 'This end customer reached their limit.',
  run_limit: 'This run reached its spending limit.',
  hourly_limit: 'This key reached its hourly limit.',
  billing_inactive: 'The organisation has no active plan.',
  kill_switch: 'The kill switch is on.',
  key_paused: 'This key is paused.',
  budget_paused: 'The budget is paused.',
  policy_provider: 'The budget does not allow this provider.',
  policy_model: 'The budget does not allow this model.',
  policy_time: 'The budget may not be used at this time.',
  customer_required: 'The budget needs an end customer id on every request.',
  rate_limit: 'Too many requests a minute. Retry shortly.',
  loop_detected: 'The key sent the same request again and again, so it was paused.',
  spend_spike: 'The key spent far faster than usual, so it was paused.',
  approval_required: 'A person must approve this request first.',
  approval_pending: 'Still waiting for approval.',
  approval_denied: 'A person denied this request.',
  approval_limit: 'Too many approvals are waiting.',
  duplicate_request: 'A request with this once id was already sent, so this copy was stopped and not charged.',
}

/** A random run id, for the Flight Recorder. */
export function newRunId(prefix = 'run') {
  const b = crypto.getRandomValues(new Uint8Array(8))
  return `${prefix}_${[...b].map(x => x.toString(16).padStart(2, '0')).join('')}`
}

function checkTag(name, v) {
  if (v === undefined || v === null || v === '') return undefined
  if (typeof v !== 'string' || !TAG.test(v) || v.includes('@')) {
    throw new TypeError(`xpenvo: ${name} must be 1-64 letters, digits, _ . : or - (and never an email address)`)
  }
  return v
}

const ONCE = /^[A-Za-z0-9_.:/-]{1,128}$/
function checkOnce(v) {
  if (v === undefined || v === null || v === '') return undefined
  if (typeof v !== 'string' || !ONCE.test(v)) throw new TypeError('xpenvo: once must be 1-128 letters, digits, _ . : / or - (for example a Stripe event id)')
  return v
}

const sleep = ms => new Promise(r => setTimeout(r, ms))
const MODEL = /^[A-Za-z0-9_.:/-]{1,128}$/

function checkModels(v) {
  if (v === undefined || v === null || v === '') return []
  const list = (Array.isArray(v) ? v : String(v).split(',')).map(m => String(m).trim()).filter(Boolean)
  if (list.length > 3 || list.some(m => !MODEL.test(m))) throw new TypeError('xpenvo: fallbackModel takes up to three model names')
  return list
}

/**
 * The provider's own address for a request that was meant for Xpenvo, used only by failOpen when
 * Xpenvo cannot be reached. The Xpenvo headers are removed; your provider key goes as usual.
 */
function directRequest(req, base) {
  const u = new URL(req.url)
  if (!req.url.startsWith(base)) return null
  const p = u.pathname
  let to = null
  const fixed = {
    '/v1/chat/completions': 'https://api.openai.com/v1/chat/completions',
    '/v1/responses': 'https://api.openai.com/v1/responses',
    '/v1/messages': 'https://api.anthropic.com/v1/messages',
    '/v1/messages/count_tokens': 'https://api.anthropic.com/v1/messages/count_tokens',
    '/v1/gemini/chat/completions': 'https://generativelanguage.googleapis.com/v1beta/openai/chat/completions',
    '/v1/mistral/chat/completions': 'https://api.mistral.ai/v1/chat/completions',
    '/v1/openrouter/chat/completions': 'https://openrouter.ai/api/v1/chat/completions',
  }
  if (Object.hasOwn(fixed, p)) to = fixed[p]
  let m = /^\/v1\/azure\/([a-z0-9][a-z0-9-]{1,62})\/(chat\/completions|responses)$/.exec(p)
  if (m) to = `https://${m[1]}.openai.azure.com/openai/v1/${m[2]}`
  m = /^\/v1\/bedrock\/([a-z]{2}(?:-gov)?-[a-z]+-\d)\/model\/([^/]{1,200})\/converse$/.exec(p)
  if (m) to = `https://bedrock-runtime.${m[1]}.amazonaws.com/model/${m[2]}/converse`
  if (!to) return null
  const headers = new Headers(req.headers)
  for (const k of [...headers.keys()]) if (k.toLowerCase().startsWith('x-xpenvo-')) headers.delete(k)
  return new Request(to + u.search, { method: req.method, headers, body: req.body, duplex: 'half' })
}

/**
 * @param {object} o
 * @param {string} o.key            your Xpenvo agent key (xpv_...). Keep it in an environment variable.
 * @param {string} [o.base]         Xpenvo address, default https://agents.xpenvo.com
 * @param {string} [o.run]          a run id: every request with the same id is one run in the Flight Recorder
 * @param {string} [o.step]         a label for the current step of the run
 * @param {string} [o.customer]     your own id for the end customer this request is for
 * @param {string} [o.once]         an id for something that must only happen once (for example a Stripe
 *                                  event id): the first request with it is sent, copies within 24 hours
 *                                  are stopped (409 duplicate_request) and not charged. Use x.with({ once })
 * @param {boolean} [o.waitForApproval] wait for a person to approve a big request (default true)
 * @param {number} [o.approvalTimeoutMs] give up waiting after this long (default 10 minutes)
 * @param {number} [o.pollMs]       how often to check an approval (default 5 seconds)
 * @param {string|string[]} [o.fallbackModel] cheaper model(s) to use when a budget, run, customer or
 *                                  hourly limit would block the request (up to three, tried in order)
 * @param {boolean} [o.failOpen]    if Xpenvo cannot check the budget (or cannot be reached at all,
 *                                  when you use x.fetch), send the request straight to the provider,
 *                                  unmetered, instead of failing. Default false (fail closed).
 * @param {(info: {reason: string, url: string}) => void} [o.onUnmetered] called whenever a request
 *                                  went out unmetered because of failOpen
 * @param {typeof fetch} [o.fetch]  the fetch to use underneath (default globalThis.fetch)
 */
export function xpenvo(o) {
  if (!o || typeof o.key !== 'string' || !o.key) throw new TypeError('xpenvo: key is required')
  const base = (o.base ?? DEFAULT_BASE).replace(/\/+$/, '')
  if (!/^https:\/\//.test(base) && !/^http:\/\/(localhost|127\.0\.0\.1)(:\d+)?$/.test(base)) throw new TypeError('xpenvo: base must be an https address')
  const opts = {
    key: o.key, base,
    run: checkTag('run', o.run), step: checkTag('step', o.step), customer: checkTag('customer', o.customer),
    once: checkOnce(o.once),
    waitForApproval: o.waitForApproval !== false,
    approvalTimeoutMs: o.approvalTimeoutMs ?? 10 * 60_000,
    pollMs: Math.max(1000, o.pollMs ?? 5000),
    fetch: o.fetch ?? globalThis.fetch.bind(globalThis),
    fallback: checkModels(o.fallbackModel),
    failOpen: o.failOpen === true,
    onUnmetered: typeof o.onUnmetered === 'function' ? o.onUnmetered : null,
  }

  /** POST or DELETE to an Xpenvo endpoint; throws an Error with .code and .status when refused. */
  async function xcall(method, path, body) {
    const headers = api.headers({ 'content-type': 'application/json' })
    delete headers['X-Xpenvo-Fallback-Model']
    delete headers['X-Xpenvo-Fail-Open']
    const r = await opts.fetch(`${base}${path}`, { method, headers, body: body === undefined ? undefined : JSON.stringify(body) })
    const text = await r.text()
    let json = null
    try { json = JSON.parse(text) } catch {}
    if (!r.ok) {
      const e = new Error(json?.error?.message ?? `Xpenvo answered ${r.status}`)
      e.status = r.status
      e.code = r.headers.get('x-xpenvo-error') ?? json?.error?.code ?? null
      e.approvalId = r.headers.get('x-xpenvo-approval')
      e.headers = r.headers
      throw e
    }
    return json
  }

  const api = {
    /** The base URL to give your provider's SDK. For Azure pass the resource name, for Bedrock the region. */
    baseURL(provider, where) {
      switch (provider) {
        case 'openai': return `${base}/v1`
        case 'anthropic': return base
        case 'gemini': return `${base}/v1/gemini`
        case 'mistral': return `${base}/v1/mistral`
        case 'openrouter': return `${base}/v1/openrouter`
        case 'azure':
          if (!/^[a-z0-9][a-z0-9-]{1,62}$/.test(where ?? '')) throw new TypeError('xpenvo: give the Azure resource name, e.g. baseURL("azure", "my-resource")')
          return `${base}/v1/azure/${where}`
        case 'bedrock':
          if (!/^[a-z]{2}(-gov)?-[a-z]+-\d$/.test(where ?? '')) throw new TypeError('xpenvo: give the AWS region, e.g. baseURL("bedrock", "us-east-1")')
          return `${base}/v1/bedrock/${where}`
        default: throw new TypeError(`xpenvo: unknown provider "${provider}"`)
      }
    },

    /** Headers to add to every request (defaultHeaders in the OpenAI and Anthropic SDKs). */
    headers(extra = {}) {
      const h = { 'X-Xpenvo-Key': opts.key, ...extra }
      if (opts.run) h['X-Xpenvo-Run'] = opts.run
      if (opts.step) h['X-Xpenvo-Step'] = opts.step
      if (opts.customer) h['X-Xpenvo-Customer'] = opts.customer
      if (opts.once) h['X-Xpenvo-Once'] = opts.once
      if (opts.fallback.length) h['X-Xpenvo-Fallback-Model'] = opts.fallback.join(',')
      if (opts.failOpen) h['X-Xpenvo-Fail-Open'] = 'true'
      return h
    },

    /** The same settings with a different run, step, customer or once id. */
    with(change) {
      return xpenvo({ ...o, ...change })
    },

    /** Is approval `id` approved yet? Returns 'pending', 'approved', 'denied', 'expired' or 'used'. */
    async approvalStatus(id) {
      if (!/^apr_[0-9a-f]{16}$/.test(id)) throw new TypeError('xpenvo: not an approval id')
      const r = await opts.fetch(`${base}/v1/xpenvo/approvals/${id}`, { headers: { 'X-Xpenvo-Key': opts.key } })
      if (!r.ok) {
        await r.body?.cancel?.()
        return r.status === 404 ? 'expired' : 'pending'
      }
      return (await r.json()).state
    },

    /** Wait until approval `id` is decided. True when approved. */
    async waitForApproval(id, timeoutMs = opts.approvalTimeoutMs) {
      const until = Date.now() + timeoutMs
      while (Date.now() < until) {
        const s = await api.approvalStatus(id)
        if (s === 'approved') return true
        if (s !== 'pending') return false
        await sleep(opts.pollMs)
      }
      return false
    },

    /**
     * A fetch that adds the headers and, when Xpenvo asks for approval, waits for a person and then
     * sends the exact same request again. Give it to the SDK: new OpenAI({ fetch: x.fetch, ... }).
     */
    async fetch(input, init) {
      const req = new Request(input, init)
      for (const [k, v] of Object.entries(api.headers())) if (!req.headers.has(k)) req.headers.set(k, v)
      let first
      try {
        first = await opts.fetch(req.clone())
      } catch (e) {
        // Xpenvo could not be reached at all.
        const direct = opts.failOpen ? directRequest(req, base) : null
        if (!direct) throw e
        opts.onUnmetered?.({ reason: 'xpenvo_unreachable', url: direct.url })
        return opts.fetch(direct)
      }
      // A gateway error that did not come from Xpenvo's own code (no request id): Xpenvo is down.
      if (opts.failOpen && first.status >= 500 && !first.headers.get('x-xpenvo-request-id')) {
        const direct = directRequest(req, base)
        if (direct) {
          await first.body?.cancel?.()
          opts.onUnmetered?.({ reason: 'xpenvo_unavailable', url: direct.url })
          return opts.fetch(direct)
        }
      }
      const unmetered = first.headers.get('x-xpenvo-unmetered')
      if (unmetered) opts.onUnmetered?.({ reason: unmetered, url: req.url })
      const id = first.status === 402 ? first.headers.get('x-xpenvo-approval') : null
      const code = first.headers.get('x-xpenvo-error')
      if (!opts.waitForApproval || !id || (code !== 'approval_required' && code !== 'approval_pending')) return first
      if (!(await api.waitForApproval(id))) return first
      await first.body?.cancel?.()
      return opts.fetch(req)
    },

    /**
     * Check and record spending that is not a model call (a search API, a browser session, a paid
     * tool). The same budgets, run and customer limits, approvals and kill switch apply.
     *   await x.spend({ label: 'serpapi', usd: 0.005 })                 charge a known price now
     *   const h = await x.spend({ label: 'browser', maxUsd: 0.5 })      hold the most it could cost
     *   await x.settle(h.id, 0.12)   or   await x.release(h.id)
     * Throws an Error with .code (e.g. 'over_budget', 'run_limit') when the spending is refused.
     */
    spend(o) {
      return xcall('POST', '/v1/xpenvo/spend', o)
    },
    /** Charge the real cost of a held spend and free the rest. */
    settle(id, usd) {
      return xcall('POST', `/v1/xpenvo/spend/${encodeURIComponent(id)}`, { usd })
    },
    /** The held spend did not happen: free it all. */
    release(id) {
      return xcall('DELETE', `/v1/xpenvo/spend/${encodeURIComponent(id)}`)
    },
    /** How much this key can still spend: { canSpend, leftUsd, paused, budgets: [...] }. */
    async status() {
      const r = await opts.fetch(`${base}/v1/xpenvo/status`, { headers: { 'X-Xpenvo-Key': opts.key } })
      const json = await r.json().catch(() => null)
      if (!r.ok) {
        const e = new Error(json?.error?.message ?? `Xpenvo answered ${r.status}`)
        e.status = r.status
        e.code = r.headers.get('x-xpenvo-error')
        throw e
      }
      return json
    },

    /**
     * Run `call` (any SDK call); if Xpenvo asks for approval, wait for a person and run it again.
     * Use this when you cannot pass a custom fetch to your SDK.
     */
    async withApproval(call) {
      try {
        return await call()
      } catch (e) {
        const h = e?.headers
        const id = h ? (typeof h.get === 'function' ? h.get('x-xpenvo-approval') : h['x-xpenvo-approval']) : null
        const code = reason(e)
        if (!opts.waitForApproval || !id || (code !== 'approval_required' && code !== 'approval_pending')) throw e
        if (!(await api.waitForApproval(id))) throw e
        return call()
      }
    },
  }
  return api
}
