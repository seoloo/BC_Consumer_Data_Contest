import { expect, test } from 'claude-code/testing'

// 테스트의 on('agent.spawn')은 mod 아래(엔진 자리)에 놓여, mod가 넘긴 모델을 그대로 받아 봅니다.
async function spawnedModel($: any, on: any, subagentType: string, model?: string) {
  let seen: string | undefined = 'not-called'
  on('agent.spawn', (_: unknown, e: { model?: string }) => {
    seen = e.model
    return { model: e.model ?? 'inherit', agentId: 'a1' }
  })
  await $.agent.spawn({ prompt: '확인', subagentType, model })
  return seen
}

test('자료 찾기 에이전트는 haiku로 뜬다', async ($, on) => {
  expect(await spawnedModel($, on, 'Explore')).toBe('haiku')
})

test('web-fetch도 haiku로 뜬다', async ($, on) => {
  expect(await spawnedModel($, on, 'web-fetch')).toBe('haiku')
})

test('Plan 에이전트는 opus로 뜬다', async ($, on) => {
  expect(await spawnedModel($, on, 'Plan')).toBe('opus')
})

test('작업 에이전트는 모델을 바꾸지 않는다 (세션 모델을 따름)', async ($, on) => {
  expect(await spawnedModel($, on, 'general-purpose')).toBeUndefined()
})

test('fork는 건드리지 않는다', async ($, on) => {
  expect(await spawnedModel($, on, 'fork')).toBeUndefined()
})
