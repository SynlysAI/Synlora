import assert from 'node:assert/strict'
import test from 'node:test'

import {
  botResultArtifacts,
  botSafeResultText,
  botResultUnverifiedPaths,
  botUnverifiedOutputPaths
} from '../../src/utils/botResultAdapter.js'

test('结果适配器只返回可读正文，不把内部 JSON 当回答', () => {
  const envelope = {
    schema: 'plane-agent-result.v1',
    report: { markdown: '## 结果\n\n已完成核对。' }
  }
  assert.equal(botSafeResultText(JSON.stringify(envelope)), envelope.report.markdown)
  assert.equal(botSafeResultText(JSON.stringify({ secret: 'internal' })), '')
  assert.equal(botSafeResultText({ nested: { raw: true } }), '')
})

test('已提交项目文件形成可复制引用的产物卡，不把相对路径冒充打开地址', () => {
  const artifacts = botResultArtifacts({
    result: {
      artifact: {
        provider: 'plane',
        kind: 'PROJECT_FILE',
        object_id: 'artifact-1',
        resource_uri: 'plane://artifacts/artifact-1',
        path: 'docs/report.md',
        project_name: '示例项目',
        access: '项目成员',
        commit: 'abcdef123456'
      }
    }
  })
  assert.equal(artifacts.length, 1)
  assert.equal(artifacts[0].title, 'report.md')
  assert.equal(artifacts[0].kindLabel, '项目文件')
  assert.equal(artifacts[0].project, '示例项目')
  assert.equal(artifacts[0].location, 'docs/report.md')
  assert.equal(artifacts[0].access, '项目成员')
  assert.equal(artifacts[0].version, 'abcdef123456')
  assert.equal(artifacts[0].openUrl, '')
  assert.equal(artifacts[0].downloadUrl, '')
  assert.equal(artifacts[0].reference, 'plane://artifacts/artifact-1')
  assert.equal(artifacts[0].availabilityLabel, '可访问')
})

test('领域对象报告使用安全链接，禁止脚本地址和宿主机路径', () => {
  const report = botResultArtifacts({
    result: {
      report_id: 'report-1',
      report_url: 'https://plane.example/workspace/reports/report-1',
      snapshot_version: 2,
      delivery: {
        provider: 'plane',
        kind: 'DOMAIN_OBJECT',
        object_id: 'report-1',
        version: 'report-v2'
      }
    }
  })
  assert.equal(report.length, 1)
  assert.equal(report[0].openUrl, 'https://plane.example/workspace/reports/report-1')
  assert.equal(report[0].version, 'report-v2')
  assert.equal(report[0].reference, 'plane:DOMAIN_OBJECT:report-1@report-v2')

  const unsafe = botResultArtifacts({
    result: {
      artifact: {
        title: '危险链接',
        open_url: 'javascript:alert(1)',
        path: '/home/private/report.md'
      }
    }
  })
  assert.equal(unsafe.length, 0)

  const hostPath = botResultArtifacts({
    result: {
      artifact: {
        kind: 'PROJECT_FILE',
        resource_uri: 'plane://artifacts/1',
        path: '/home/private/report.md',
        project_name: '示例项目'
      }
    }
  })
  assert.equal(hostPath.length, 1)
  assert.equal(hostPath[0].location, '')
  assert.equal(JSON.stringify(hostPath).includes('/home/private'), false)

  const hiddenLabels = botResultArtifacts({
    result: {
      artifact: {
        title: '/workspace/secret/report.md',
        kind: 'PROJECT_FILE',
        resource_uri: 'plane://artifacts/2',
        available: false,
        reason: '/workspace/secret/a.md 已删除'
      }
    }
  })
  assert.equal(hiddenLabels[0].title, '已提交产物')
  assert.equal(JSON.stringify(hiddenLabels).includes('/workspace/secret'), false)

  const boundaryLabels = botResultArtifacts({
    result: {
      artifact: {
        title: '见“/workspace/secret/report.md”',
        kind: 'PROJECT_FILE',
        resource_uri: 'plane://artifacts/4',
        project: '见《/workspace/secret/project》',
        access: '见：\\\\host\\share\\report.md',
        path: '见。/workspace/secret/report.md',
        version: '~/secret/version'
      }
    }
  })
  assert.equal(boundaryLabels[0].title, '已提交产物')
  assert.equal(boundaryLabels[0].project, '')
  assert.equal(boundaryLabels[0].access, '')
  assert.equal(boundaryLabels[0].location, '')
  assert.equal(boundaryLabels[0].version, '')
  assert.equal(JSON.stringify(boundaryLabels).includes('workspace/secret'), false)
  assert.equal(JSON.stringify(boundaryLabels).includes('host'), false)

  const punctuationLabels = botResultArtifacts({
    result: {
      artifact: {
        title: '`/workspace/secret/report.md`',
        kind: 'PROJECT_FILE',
        resource_uri: 'plane://artifacts/5',
        project: '路径 |/workspace/secret/report.md|',
        access: '见！/workspace/secret/report.md',
        path: '见？/workspace/secret/report.md',
        version: '见、/workspace/secret/version'
      }
    }
  })
  assert.equal(punctuationLabels[0].title, '已提交产物')
  assert.equal(punctuationLabels[0].project, '')
  assert.equal(punctuationLabels[0].access, '')
  assert.equal(punctuationLabels[0].location, '')
  assert.equal(punctuationLabels[0].version, '')
  assert.equal(JSON.stringify(punctuationLabels).includes('workspace/secret'), false)

  const localUriLabels = botResultArtifacts({
    result: {
      artifact: {
        title: 'file:///workspace/secret/report.md',
        kind: 'PROJECT_FILE',
        resource_uri: 'plane://artifacts/3',
        version: 'file:///workspace/secret/version',
        updated_at: '\\\\host\\share\\report.md'
      }
    }
  })
  assert.equal(localUriLabels[0].title, '已提交产物')
  assert.equal(localUriLabels[0].version, '')
  assert.equal(localUriLabels[0].updatedAt, '')
  assert.equal(JSON.stringify(localUriLabels).includes('workspace/secret'), false)
  assert.equal(JSON.stringify(localUriLabels).includes('host'), false)

  assert.deepEqual(
    botResultArtifacts({
      result: {
        artifact: {
          kind: 'PROJECT_FILE',
          resource_uri: 'plane:/workspace/secret/report.md'
        }
      }
    }),
    []
  )
  assert.deepEqual(
    botResultArtifacts({
      result: {
        artifact: {
          kind: 'PROJECT_FILE',
          resource_uri: 'plane:\\\\host\\share\\report.md'
        }
      }
    }),
    []
  )
  assert.deepEqual(
    botResultArtifacts({
      result: {
        artifact: {
          kind: 'PROJECT_FILE',
          resource_uri: 'plane:///workspace/secret/report.md'
        }
      }
    }),
    []
  )

  assert.deepEqual(
    botResultUnverifiedPaths({
      result: {
        artifact: {
          kind: 'PROJECT_FILE',
          path: './outputs/legacy.md'
        }
      }
    }),
    ['outputs/legacy.md']
  )
  assert.deepEqual(
    botResultUnverifiedPaths({
      result: {
        artifact: {
          kind: 'PROJECT_FILE',
          path: 'docs/legacy.md'
        }
      }
    }),
    ['docs/legacy.md']
  )
})

test('失效产物保留记录但移除打开与下载动作', () => {
  const artifacts = botResultArtifacts({
    result: {
      artifact: {
        title: '已删除文件',
        kind: 'PROJECT_FILE',
        resource_uri: 'plane://artifacts/deleted-1',
        path: 'docs/old.md',
        open_url: 'https://plane.example/files/old',
        download_url: 'https://plane.example/files/old/download',
        available: false,
        reason: '文件已删除或权限已收回'
      }
    }
  })
  assert.equal(artifacts.length, 1)
  assert.equal(artifacts[0].availabilityLabel, '已不可访问')
  assert.equal(artifacts[0].unavailableReason, '文件已删除或权限已收回')
  assert.equal(artifacts[0].openUrl, '')
  assert.equal(artifacts[0].downloadUrl, '')
  assert.equal(artifacts[0].reference, 'plane://artifacts/deleted-1')
})

test('未确认 outputs 路径仍只作为警告，不生成产物入口', () => {
  const source = {
    result: {
      summary: '正文写到 outputs/guide.md，请查收。',
      envelope: {
        schema: 'plane-agent-result.v1',
        summary: '正文写到 outputs/guide.md，请查收。'
      }
    }
  }
  assert.deepEqual(botResultArtifacts(source), [])
  assert.deepEqual(botUnverifiedOutputPaths(source.result.summary), ['outputs/guide.md'])
})

test('只有相对路径的对象不能冒充已提交产物', () => {
  const source = {
    result: {
      artifact: {
        kind: 'PROJECT_FILE',
        path: 'outputs/legacy.md'
      }
    }
  }
  assert.deepEqual(botResultArtifacts(source), [])
  assert.deepEqual(botResultUnverifiedPaths(source), ['outputs/legacy.md'])
})
