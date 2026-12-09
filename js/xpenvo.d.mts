export declare const DEFAULT_BASE: string

export type Provider = 'openai' | 'anthropic' | 'gemini' | 'mistral' | 'openrouter' | 'azure' | 'bedrock'

export type Reason =
  | 'over_budget' | 'request_limit' | 'customer_limit' | 'run_limit' | 'hourly_limit'
  | 'billing_inactive' | 'kill_switch' | 'key_paused' | 'budget_paused'
  | 'policy_provider' | 'policy_model' | 'policy_time' | 'customer_required'
  | 'rate_limit' | 'loop_detected' | 'spend_spike' | 'duplicate_request'
  | 'approval_required' | 'approval_pending' | 'approval_denied' | 'approval_limit'

export type ApprovalState = 'pending' | 'approved' | 'denied' | 'expired' | 'used'

export interface XpenvoOptions {
  /** Your Xpenvo agent key (xpv_...). Keep it in an environment variable. */
  key: string
  /** Default https://agents.xpenvo.com */
  base?: string
  /** Run id: every request with the same id is one run in the Flight Recorder. */
  run?: string
  /** A label for the current step of the run. */
  step?: string
  /** Your own id for the end customer (never an email address). */
  customer?: string
  /**
   * An id for something that must only happen once, such as a Stripe event id. The first request
   * with it is sent; copies within 24 hours are stopped (409 duplicate_request) and not charged.
   */
  once?: string
  /** Wait for a person to approve a big request, then resend it. Default true. */
  waitForApproval?: boolean
  /** Give up waiting for approval after this long. Default 10 minutes. */
  approvalTimeoutMs?: number
  /** How often to check an approval. Default 5000, at least 1000. */
  pollMs?: number
  /** Cheaper model(s) to use when a money limit would block the request (up to three, in order). */
  fallbackModel?: string | string[]
  /** If Xpenvo cannot check the budget or cannot be reached, send straight to the provider, unmetered. Default false. */
  failOpen?: boolean
  /** Called whenever a request went out unmetered because of failOpen. */
  onUnmetered?: (info: { reason: string; url: string }) => void
  /** The fetch to use underneath. Default globalThis.fetch. */
  fetch?: typeof fetch
}

export type SpendInput =
  | { label: string; usd: number }
  | { label: string; maxUsd: number; ttlMinutes?: number }

export interface SpendResult {
  id: string
  state: 'settled' | 'held' | 'released'
  chargedUsd?: number
  heldUsd?: number
  expiresAt?: string
  overHold?: boolean
}

export interface KeyStatus {
  key: string
  canSpend: boolean
  paused: boolean
  killSwitch: boolean
  leftUsd: number
  budgets: { name: string; period: string; timeZone: string; limitUsd: number; leftUsd: number; paused: boolean }[]
}

export interface Xpenvo {
  baseURL(provider: 'azure', resource: string): string
  baseURL(provider: 'bedrock', region: string): string
  baseURL(provider: Exclude<Provider, 'azure' | 'bedrock'>): string
  headers(extra?: Record<string, string>): Record<string, string>
  with(change: Partial<XpenvoOptions>): Xpenvo
  approvalStatus(id: string): Promise<ApprovalState>
  waitForApproval(id: string, timeoutMs?: number): Promise<boolean>
  fetch(input: RequestInfo | URL, init?: RequestInit): Promise<Response>
  withApproval<T>(call: () => Promise<T>): Promise<T>
  spend(input: SpendInput): Promise<SpendResult>
  settle(id: string, usd: number): Promise<SpendResult>
  release(id: string): Promise<SpendResult>
  status(): Promise<KeyStatus>
}

export declare function xpenvo(options: XpenvoOptions): Xpenvo
export declare function reason(errOrResponse: unknown): Reason | string | null
export declare const REASONS: Record<Reason, string>
export declare function newRunId(prefix?: string): string
