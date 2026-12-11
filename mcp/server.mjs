/**
 * Xpenvo Agents MCP server (stdio). No dependencies; Node 18+.
 *
 * Gives an AI agent five tools that use its own Xpenvo key:
 *   xpenvo_status   what the key can still spend (free, changes nothing)
 *   xpenvo_charge   check a known tool cost against the budget and charge it
 *   xpenvo_hold     hold the most a tool call could cost
 *   xpenvo_settle   charge the real cost of a hold and free the rest
 *   xpenvo_release  free a hold that was not used
 *
 * Model calls get their hard limit by pointing the agent's provider base URL at Xpenvo; these
 * tools cover the rest: knowing what is left, and spending that is not a model call (search
 * APIs, scraping, paid tools), under the same budgets, run and customer limits and kill switch.
 *
 * Settings (environment): XPENVO_KEY (required), XPENVO_BASE_URL (optional),
 * XPENVO_RUN and XPENVO_CUSTOMER (optional default run and end-customer ids).
 *
 * Privacy: sends only the tool arguments and the key to Xpenvo. Never logs to stdout (that is the
 * protocol channel); never prints the key. Run and customer ids must be your own ids, never an email.
 */

const VERSION = '0.1.3'
const PROTOCOLS = ['2025-11-25', '2025-06-18', '2025-03-26', '2024-11-05']
const BASE = (process.env.XPENVO_BASE_URL || 'https://agents.xpenvo.com').replace(/\/+$/, '')
const TAG = /^[A-Za-z0-9_.:-]{1,64}$/
const LABEL = /^[A-Za-z0-9_.:/-]{1,64}$/
const HOLD_ID = /^req_[0-9a-f]{24}$/

const REASONS = {
  over_budget: 'A budget would go over its limit.',
  request_limit: 'This could cost more than the per-request limit.',
  customer_limit: 'This end customer reached their limit.',
  run_limit: 'This run reached its spending limit.',
  hourly_limit: 'This key reached its hourly limit.',
  billing_inactive: 'The organisation has no active plan.',
  kill_switch: 'The kill switch is on: every agent is stopped.',
  key_paused: 'This key is paused.',
  budget_paused: 'The budget is paused.',
  customer_required: 'The budget needs an end customer id.',
  rate_limit: 'Too many requests a minute. Retry shortly.',
  rate_limited: 'Too many requests with this key. Retry shortly.',
  loop_detected: 'The key repeated the same request, so it was paused.',
  spend_spike: 'The key spent far faster than usual, so it was paused.',
  approval_required: 'A person must approve this first (Approvals in the Xpenvo dashboard).',
  approval_pending: 'Still waiting for a person to approve this.',
  approval_denied: 'A person denied this.',
  approval_limit: 'Too many approvals are waiting.',
  duplicate_request: 'This once id was already used, so this copy was stopped and not charged.',
  invalid_xpenvo_key: 'The Xpenvo key is missing, wrong or switched off. Check it under Xpenvo keys at https://agents.xpenvo.com/app',
}

const ids = {
  run: { type: 'string', description: 'Your own id for this agent run, to apply per-run limits. Never personal data.' },
  customer: { type: 'string', description: 'Your own id for the end customer, to apply per-customer limits. Never an email address.' },
}
const onceProp = { once: { type: 'string', description: 'Optional: your own id for something that must only be paid for once, such as a Stripe event id or a job id. A second charge or hold with the same id within 24 hours is refused and not charged.' } }
const ONCE = /^[A-Za-z0-9_.:/-]{1,128}$/
function once(v) {
  if (v === undefined || v === null || v === '') return null
  const s = String(v).trim()
  if (!ONCE.test(s)) throw new InputError('once must be 1-128 letters, digits or _ . : / - (for example a Stripe event id)')
  return s
}

const TOOLS = [
  {
    name: 'xpenvo_status',
    title: 'Budget left',
    description: 'How much this agent can still spend: whether it may spend now, dollars left on each budget, and for a run what it has spent. Free; changes nothing. Check it before starting expensive work.',
    inputSchema: { type: 'object', properties: { run: ids.run }, additionalProperties: false },
    annotations: { readOnlyHint: true, openWorldHint: false },
  },
  {
    name: 'xpenvo_charge',
    title: 'Charge tool spending',
    description: 'Before paying for something that is not a model call (a search API, scraping, a paid tool), check its known cost against the budget and charge it. If refused, do not make the paid call.',
    inputSchema: {
      type: 'object',
      properties: {
        label: { type: 'string', description: 'Short name of the tool or service, e.g. "serpapi". Letters, digits and _ . : / - only.' },
        usd: { type: 'number', minimum: 0, maximum: 10000, description: 'The cost in US dollars' },
        ...ids,
        ...onceProp,
      },
      required: ['label', 'usd'],
      additionalProperties: false,
    },
    annotations: { readOnlyHint: false, destructiveHint: false, idempotentHint: false, openWorldHint: false },
  },
  {
    name: 'xpenvo_hold',
    title: 'Hold tool spending',
    description: 'When the cost is not known in advance, hold the most it could cost before the paid call. Afterwards call xpenvo_settle with the real cost, or xpenvo_release if it did not happen. A hold never closed is charged in full when it expires.',
    inputSchema: {
      type: 'object',
      properties: {
        label: { type: 'string', description: 'Short name of the tool or service' },
        maxUsd: { type: 'number', minimum: 0, maximum: 10000, description: 'The most it could cost, in US dollars' },
        ttlMinutes: { type: 'integer', minimum: 1, maximum: 1440, description: 'How long to hold it (default 15)' },
        ...ids,
        ...onceProp,
      },
      required: ['label', 'maxUsd'],
      additionalProperties: false,
    },
    annotations: { readOnlyHint: false, destructiveHint: false, idempotentHint: false, openWorldHint: false },
  },
  {
    name: 'xpenvo_settle',
    title: 'Settle a hold',
    description: 'Charge the real cost of a hold made with xpenvo_hold and free the rest.',
    inputSchema: {
      type: 'object',
      properties: { id: { type: 'string', description: 'The hold id (req_...)' }, usd: { type: 'number', minimum: 0, maximum: 10000, description: 'The real cost in US dollars' } },
      required: ['id', 'usd'],
      additionalProperties: false,
    },
    annotations: { readOnlyHint: false, destructiveHint: false, idempotentHint: true, openWorldHint: false },
  },
  {
    name: 'xpenvo_release',
    title: 'Release a hold',
    description: 'Free a hold made with xpenvo_hold when the paid call did not happen.',
    inputSchema: { type: 'object', properties: { id: { type: 'string', description: 'The hold id (req_...)' } }, required: ['id'], additionalProperties: false },
    annotations: { readOnlyHint: false, destructiveHint: false, idempotentHint: true, openWorldHint: false },
  },
]

class InputError extends Error {}

function tag(name, v, fallback) {
  const s = v === undefined || v === null || v === '' ? fallback : String(v).trim()
  if (!s) return null
  if (!TAG.test(s) || s.includes('@')) throw new InputError(`${name} must be your own id: 1-64 letters, digits or _ . : - (never an email address)`)
  return s
}
function money(name, v) {
  if (typeof v !== 'number' || !Number.isFinite(v) || v < 0 || v > 10000) throw new InputError(`${name} must be a number of US dollars from 0 to 10000`)
  return v
}

async function xpenvo(method, path, body, headers, fetchImpl) {
  const key = process.env.XPENVO_KEY
  if (!key) throw new InputError('XPENVO_KEY is not set. Create a key under Xpenvo keys at https://agents.xpenvo.com/app (free to start), then set it as XPENVO_KEY in this MCP server\'s settings.')
  const r = await fetchImpl(BASE + path, {
    method,
    headers: { 'X-Xpenvo-Key': key, 'User-Agent': `xpenvo-mcp/${VERSION}`, ...(body ? { 'content-type': 'application/json' } : {}), ...headers },
    body: body ? JSON.stringify(body) : undefined,
    signal: AbortSignal.timeout(15_000),
  })
  const json = await r.json().catch(() => ({}))
  return { ok: r.ok, status: r.status, json, code: r.headers.get('x-xpenvo-error'), approval: r.headers.get('x-xpenvo-approval') }
}

/** Run one tool. Exported for tests. */
export async function callTool(name, args = {}, fetchImpl = fetch) {
  const a = args && typeof args === 'object' ? args : {}
  let res
  try {
    const headers = {}
    const run = tag('run', a.run, process.env.XPENVO_RUN)
    const customer = tag('customer', a.customer, process.env.XPENVO_CUSTOMER)
    if (run) headers['X-Xpenvo-Run'] = run
    if (customer) headers['X-Xpenvo-Customer'] = customer
    const onceId = name === 'xpenvo_charge' || name === 'xpenvo_hold' ? once(a.once) : null
    if (onceId) headers['X-Xpenvo-Once'] = onceId
    const label = () => {
      const l = String(a.label ?? '').trim()
      if (!LABEL.test(l)) throw new InputError('label: 1-64 letters, digits or _ . : / -')
      return l
    }
    const holdId = () => {
      const id = String(a.id ?? '').trim()
      if (!HOLD_ID.test(id)) throw new InputError('id must be the hold id returned by xpenvo_hold (req_...)')
      return id
    }
    switch (name) {
      case 'xpenvo_status': res = await xpenvo('GET', '/v1/xpenvo/status', undefined, headers, fetchImpl); break
      case 'xpenvo_charge': res = await xpenvo('POST', '/v1/xpenvo/spend', { label: label(), usd: money('usd', a.usd) }, headers, fetchImpl); break
      case 'xpenvo_hold': {
        const body = { label: label(), maxUsd: money('maxUsd', a.maxUsd) }
        if (a.ttlMinutes !== undefined) body.ttlMinutes = Math.min(1440, Math.max(1, Math.round(Number(a.ttlMinutes) || 15)))
        res = await xpenvo('POST', '/v1/xpenvo/spend', body, headers, fetchImpl)
        break
      }
      case 'xpenvo_settle': res = await xpenvo('POST', `/v1/xpenvo/spend/${holdId()}`, { usd: money('usd', a.usd) }, {}, fetchImpl); break
      case 'xpenvo_release': res = await xpenvo('DELETE', `/v1/xpenvo/spend/${holdId()}`, undefined, {}, fetchImpl); break
      default: return { content: [{ type: 'text', text: `Unknown tool: ${name}` }], isError: true }
    }
  } catch (e) {
    const text = e instanceof InputError ? e.message : `Could not reach Xpenvo Agents (${e?.name === 'TimeoutError' ? 'timed out' : 'network error'}). Treat this as not allowed and try again later.`
    return { content: [{ type: 'text', text }], isError: true }
  }
  if (res.ok) {
    const data = name === 'xpenvo_status' ? res.json : { allowed: true, ...res.json }
    return { content: [{ type: 'text', text: JSON.stringify(data) }], structuredContent: data }
  }
  const data = { allowed: false, status: res.status, reason: res.code, message: (res.code === 'invalid_xpenvo_key' && REASONS[res.code]) || res.json?.error?.message || REASONS[res.code] || `Xpenvo answered ${res.status}` }
  if (res.approval) data.approvalId = res.approval
  return { content: [{ type: 'text', text: `Not allowed: ${data.message}${data.reason ? ` (${data.reason})` : ''}` }], structuredContent: data, isError: true }
}

/** Answer one JSON-RPC message; null for notifications. Exported for tests. */
export async function handle(msg, fetchImpl = fetch) {
  if (!msg || typeof msg !== 'object' || msg.jsonrpc !== '2.0' || typeof msg.method !== 'string') {
    return { jsonrpc: '2.0', id: msg?.id ?? null, error: { code: -32600, message: 'Invalid request' } }
  }
  const { id, method, params } = msg
  if (id === undefined || id === null) return null // a notification (e.g. notifications/initialized)
  const reply = result => ({ jsonrpc: '2.0', id, result })
  switch (method) {
    case 'initialize': {
      const asked = params?.protocolVersion
      return reply({
        protocolVersion: PROTOCOLS.includes(asked) ? asked : PROTOCOLS[0],
        capabilities: { tools: { listChanged: false } },
        serverInfo: { name: 'xpenvo-mcp', title: 'Xpenvo Agents', version: VERSION },
        instructions: 'Xpenvo Agents enforces hard spending limits. Call xpenvo_status before expensive work. Before paying for any tool or API that is not a model call, call xpenvo_charge (known cost) or xpenvo_hold (unknown cost); if it is not allowed, do not make the paid call.',
      })
    }
    case 'ping': return reply({})
    case 'tools/list': return reply({ tools: TOOLS })
    case 'tools/call': return reply(await callTool(params?.name, params?.arguments, fetchImpl))
    default: return { jsonrpc: '2.0', id, error: { code: -32601, message: `Method not found: ${method}` } }
  }
}

