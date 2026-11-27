#!/usr/bin/env node
// Xpenvo Agents MCP server over stdio: one JSON-RPC message per line. See server.mjs.
import { handle } from './server.mjs'

let buf = ''
const pending = new Set()
const send = m => { if (m) process.stdout.write(JSON.stringify(m) + '\n') }
process.stdin.setEncoding('utf8')
process.stdin.on('data', chunk => {
  buf += chunk
  if (buf.length > 1_000_000) buf = '' // refuse absurdly large input
  let i
  while ((i = buf.indexOf('\n')) >= 0) {
    const line = buf.slice(0, i).trim()
    buf = buf.slice(i + 1)
    if (!line) continue
    let msg
    try { msg = JSON.parse(line) } catch { send({ jsonrpc: '2.0', id: null, error: { code: -32700, message: 'Parse error' } }); continue }
    const p = handle(msg).then(send, () => send({ jsonrpc: '2.0', id: msg.id ?? null, error: { code: -32603, message: 'Internal error' } }))
    pending.add(p)
    p.finally(() => pending.delete(p))
  }
})
// The client closed the connection: answer what is still in flight, then let Node stop on its own
// (forcing process.exit while a network handle is closing can crash Node on Windows).
process.stdin.on('end', () => { Promise.allSettled([...pending]).then(() => { process.exitCode = 0 }) })
