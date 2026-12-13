import assert from 'node:assert/strict'
import test from 'node:test'
import { createServer } from 'vite'

test('Plane 数据引用从 instrument/data asset 工具结果提取并去重', async () => {
  const server = await createServer({
    server: { middlewareMode: true, hmr: false },
    appType: 'custom'
  })
  try {
    const { MessageProcessor } = await server.ssrLoadModule('/src/utils/messageProcessor.js')
    const conv = {
      messages: [
        {
          type: 'ai',
          tool_calls: [
            {
              name: 'plane_read_instrument_data',
              tool_call_result: {
                content: JSON.stringify({
                  data: {
                    citation: {
                      reference_id: 'ref-1',
                      title: 'XRD.csv',
                      excerpt: '第一条引用',
                      content_hash: 'h1'
                    }
                  }
                })
              }
            },
            {
              name: 'plane_get_data_asset',
              tool_call_result: {
                content: JSON.stringify({
                  data: {
                    asset: {
                      revision_id: 'rev-2',
                      logical_asset_id: 'asset-2',
                      revision_number: 3,
                      logical_path: 'data/b.csv'
                    }
                  }
                })
              }
            },
            {
              name: 'plane_get_data_asset',
              tool_call_result: {
                content: JSON.stringify({
                  data: {
                    asset: {
                      revision_id: 'rev-2',
                      logical_asset_id: 'asset-2',
                      revision_number: 3,
                      logical_path: 'data/b.csv'
                    }
                  }
                })
              }
            },
            {
              name: 'plane_get_data_asset',
              tool_call_result: { content: 'not-json' }
            }
          ]
        }
      ]
    }

    const citations = MessageProcessor.extractDataCitationsFromConversation(conv)
    assert.equal(citations.length, 2)
    assert.equal(citations[0].asset_id, 'ref-1')
    assert.equal(citations[0].source, 'instrument_data')
    assert.equal(citations[1].asset_id, 'asset-2')
    assert.equal(citations[1].asset_version, 3)
    assert.equal(citations[1].source, 'data_asset')

    const sources = MessageProcessor.extractSourcesFromConversation(conv)
    assert.equal(sources.dataCitations.length, 2)
  } finally {
    await server.close()
  }
})

test('失败结果不产生引用，复数形状与数组 content 可提取', async () => {
  const server = await createServer({
    server: { middlewareMode: true, hmr: false },
    appType: 'custom'
  })
  try {
    const { MessageProcessor } = await server.ssrLoadModule('/src/utils/messageProcessor.js')
    const conv = {
      messages: [
        {
          type: 'ai',
          tool_calls: [
            {
              name: 'plane_get_data_asset',
              status: 'error',
              tool_call_result: {
                content: JSON.stringify({
                  data: { asset: { logical_asset_id: 'failed', revision_id: 'failed' } }
                })
              }
            },
            {
              name: 'plane_get_data_asset',
              tool_call_result: { content: JSON.stringify({ ok: false, error: 'boom' }) }
            },
            {
              name: 'plane_get_data_asset',
              tool_call_result: {
                content: JSON.stringify({
                  data: {
                    assets: [
                      null,
                      {
                        logical_asset_id: 'asset-3',
                        revision_id: 'rev-3',
                        revision_number: 2,
                        logical_path: 'data/c.csv'
                      }
                    ]
                  }
                })
              }
            },
            {
              name: 'plane_read_instrument_data',
              tool_call_result: {
                content: [
                  {
                    type: 'text',
                    text: JSON.stringify({
                      data: {
                        citations: [
                          null,
                          { reference_id: 'ref-9', title: '实验数据', excerpt: '片段' }
                        ]
                      }
                    })
                  }
                ]
              }
            }
          ]
        }
      ]
    }

    const citations = MessageProcessor.extractDataCitationsFromConversation(conv)
    assert.equal(citations.length, 2)
    assert.equal(citations[0].asset_id, 'asset-3')
    assert.equal(citations[0].asset_version, 2)
    assert.equal(citations[1].asset_id, 'ref-9')
  } finally {
    await server.close()
  }
})
