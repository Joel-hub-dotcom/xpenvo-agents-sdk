'use strict'

/** The agent key an n8n workflow uses with Xpenvo Agents. Stored encrypted by n8n, never by Xpenvo. */
class XpenvoApi {
  constructor() {
    this.name = 'xpenvoApi'
    this.displayName = 'Xpenvo Agents API'
    this.icon = 'file:xpenvo.svg'
    this.documentationUrl = 'https://agents.xpenvo.com/guides/n8n-spending-limit'
    this.properties = [
      {
        displayName: 'Agent Key',
        name: 'agentKey',
        type: 'string',
        typeOptions: { password: true },
        default: '',
        required: true,
        placeholder: 'xpv_...',
        description: 'An agent key from the Xpenvo Agents dashboard (Agent keys). It belongs to a budget with a hard limit.',
      },
      {
        displayName: 'Base URL',
        name: 'baseUrl',
        type: 'string',
        default: 'https://agents.xpenvo.com',
        description: 'Leave as it is unless Xpenvo support gave you another address',
      },
    ]
    this.authenticate = {
      type: 'generic',
      properties: { headers: { 'X-Xpenvo-Key': '={{$credentials.agentKey}}' } },
    }
    // Free, changes nothing: answers whether the key is valid and what it can still spend.
    this.test = {
      request: { baseURL: '={{$credentials.baseUrl.replace(/\/+$/, "")}}', url: '/v1/xpenvo/status', method: 'GET' },
    }
  }
}

module.exports = { XpenvoApi }
