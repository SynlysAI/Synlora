import assert from 'node:assert/strict'
import { test } from 'node:test'

import {
  isHistoricalBotDraftToolCall,
  markHistoricalBotDraftToolCalls
} from '../../src/utils/botDraftHistory.js'

test('只有历史消息里的 bot_draft 工具调用被标记为不可恢复草稿', () => {
  const historical = { id: 'history-draft', name: 'bot_draft' }
  const live = { id: 'live-draft', name: 'bot_draft' }
  const other = { id: 'other-tool', name: 'web_search' }

  markHistoricalBotDraftToolCalls([{ tool_calls: [historical, other] }])

  assert.equal(isHistoricalBotDraftToolCall(historical), true)
  assert.equal(isHistoricalBotDraftToolCall(live), false)
  assert.equal(isHistoricalBotDraftToolCall(other), false)
})
