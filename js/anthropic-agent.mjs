// A small agent that asks Claude a question, with spending limits from Xpenvo.
// 1. Save this file and xpenvo.mjs (https://agents.xpenvo.com/sdk/xpenvo.mjs) in the same folder.
// 2. npm install @anthropic-ai/sdk
// 3. Set XPENVO_KEY and ANTHROPIC_API_KEY (your own Anthropic key), then: node anthropic-agent.mjs
import Anthropic from '@anthropic-ai/sdk'
import { xpenvo, newRunId, reason, REASONS } from './xpenvo.mjs'

const x = xpenvo({ key: process.env.XPENVO_KEY, run: newRunId('demo'), step: 'summary' })

const client = new Anthropic({
  apiKey: process.env.ANTHROPIC_API_KEY,
  baseURL: x.baseURL('anthropic'),
  defaultHeaders: x.headers(),
})

try {
  // withApproval waits for a person when a request needs approval, then tries again.
  const msg = await x.withApproval(() => client.messages.create({
    model: 'claude-haiku-5-5',
    max_tokens: 300,
    messages: [{ role: 'user', content: 'In two sentences, why do AI agents need spending limits?' }],
  }))
  console.log(msg.content.map(b => (b.type === 'text' ? b.text : '')).join(''))
} catch (e) {
  const why = reason(e)
  if (!why) throw e
  console.log(`Xpenvo stopped this request: ${REASONS[why] ?? why}`)
}
