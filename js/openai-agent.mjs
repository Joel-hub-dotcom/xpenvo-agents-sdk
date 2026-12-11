// A small agent that answers three questions as one run, with spending limits from Xpenvo.
// 1. Save this file and xpenvo.mjs (https://agents.xpenvo.com/sdk/xpenvo.mjs) in the same folder.
// 2. npm install openai
// 3. Set XPENVO_KEY (your Xpenvo key) and OPENAI_API_KEY (your own OpenAI key), then: node openai-agent.mjs
import OpenAI from 'openai'
import { xpenvo, newRunId, reason, REASONS } from './xpenvo.mjs'

const x = xpenvo({ key: process.env.XPENVO_KEY, run: newRunId('demo'), customer: 'example-customer-1' })

const client = new OpenAI({
  apiKey: process.env.OPENAI_API_KEY,
  baseURL: x.baseURL('openai'),
  fetch: x.fetch, // adds the Xpenvo headers and waits for approvals
})

const questions = ['What is a budget?', 'Name three colours.', 'Say hello in French.']
for (const [i, q] of questions.entries()) {
  try {
    const r = await client.chat.completions.create({
      model: 'gpt-5-mini',
      max_completion_tokens: 2000, // gpt-5-mini thinks before it answers, and thinking counts toward this limit
      messages: [{ role: 'user', content: q }],
    }, { headers: { 'X-Xpenvo-Step': `question-${i + 1}` } })
    console.log(`${q}\n  ${r.choices[0].message.content}\n`)
  } catch (e) {
    const why = reason(e)
    if (!why) throw e
    console.log(`Xpenvo stopped this request: ${REASONS[why] ?? why}`)
    break
  }
}
