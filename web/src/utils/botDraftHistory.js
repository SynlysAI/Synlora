const historicalDraftToolCallIds = new Set()

/** 标记从历史消息加载的草稿工具调用；这些卡片不能跨刷新恢复。 */
export const markHistoricalBotDraftToolCalls = (messages = []) => {
  for (const message of messages) {
    for (const toolCall of message?.tool_calls || []) {
      const name = toolCall?.name || toolCall?.function?.name || ''
      if (name === 'bot_draft' && toolCall?.id) historicalDraftToolCallIds.add(String(toolCall.id))
    }
  }
}

/** 当前页面会话中新产生的草稿调用仍可展示卡片。 */
export const isHistoricalBotDraftToolCall = (toolCall) =>
  Boolean(toolCall?.id && historicalDraftToolCallIds.has(String(toolCall.id)))
