import assert from 'node:assert/strict'
import test from 'node:test'

import {
  BOT_BODY_MAX_LENGTH,
  botImageFallbackText,
  botLinkFallbackText,
  isSameOriginUrl,
  prepareBotMarkdown
} from '../../src/utils/botMarkdown.js'

test('正文超过上限时截断并标记', () => {
  const prepared = prepareBotMarkdown('x'.repeat(BOT_BODY_MAX_LENGTH + 10))
  assert.equal(prepared.truncated, true)
  assert.equal(prepared.text.length, BOT_BODY_MAX_LENGTH)

  const short = prepareBotMarkdown('## 结论')
  assert.equal(short.truncated, false)
  assert.equal(short.text, '## 结论')
})

test('可执行预览围栏被替换为说明，普通围栏保留', () => {
  const prepared = prepareBotMarkdown(
    ['## 结论', '', '```html', '<script>alert(1)</script>', '```', '', '```js', 'const a = 1', '```'].join(
      '\n'
    )
  )
  assert.match(prepared.text, /已省略可执行预览内容/)
  assert.doesNotMatch(prepared.text, /<script>/)
  assert.match(prepared.text, /const a = 1/)

  const unterminated = prepareBotMarkdown(['正文', '```svg', '<svg></svg>'].join('\n'))
  assert.match(unterminated.text, /已省略可执行预览内容/)
  assert.doesNotMatch(unterminated.text, /<svg>/)
})

test('只有同源地址可以渲染或点击', () => {
  const base = 'https://synlora.example.com/chat'
  assert.equal(isSameOriginUrl('/api/files/1.png', base), true)
  assert.equal(isSameOriginUrl('https://synlora.example.com/a.png', base), true)
  assert.equal(isSameOriginUrl('https://evil.example.com/a.png', base), false)
  assert.equal(isSameOriginUrl('data:image/png;base64,AAA', base), false)
  assert.equal(isSameOriginUrl('javascript:alert(1)', base), false)
  assert.equal(isSameOriginUrl('', base), false)
  assert.equal(isSameOriginUrl('https://synlora.example.com/a.png', ''), false)
})

test('降级文案保留原地址便于用户判断', () => {
  assert.equal(botImageFallbackText('https://x/a.png'), '图片：https://x/a.png（未加载）')
  assert.equal(botLinkFallbackText('https://x/a'), '（https://x/a）')
})
