/**
 * 하위 에이전트가 뜰 때 역할에 맞는 모델로 바꿉니다 (CLAUDE.md '모델 역할').
 *
 * 왜 mod로 하나요?
 *   CLAUDE.md에 규칙만 적어 두면 에이전트를 띄울 때 모델을 빠뜨릴 수 있습니다.
 *   agent.spawn 훅에서 에이전트 종류를 보고 모델을 정하면, 누가 띄우든 같은 규칙이 지켜집니다.
 *
 * 무엇을 바꾸나요?
 *   자료 찾기 · 확인 (Explore, web-fetch, claude-code-guide) → haiku  읽기만 하니 싸고 빠른 모델
 *   계획 · 방향 (Plan)                                     → opus   설계 판단이 필요한 곳
 *   나머지 (general-purpose 등)                              → 그대로  세션 모델(Sonnet)을 따름
 *   이어서 실행(resume) · fork는 건드리지 않습니다 (fork는 늘 부모 모델을 씀).
 */
import type { Register } from 'claude-code'

const RESEARCH_AGENTS = new Set(['Explore', 'web-fetch', 'claude-code-guide'])
const ADVICE_AGENTS = new Set(['Plan'])

export const register: Register = on => {
  on('agent.spawn', ($, e, next) => {
    if (e.resume || e.fork) return next(e)
    if (RESEARCH_AGENTS.has(e.subagentType)) return next({ ...e, model: 'haiku' })
    if (ADVICE_AGENTS.has(e.subagentType)) return next({ ...e, model: 'opus' })
    return next(e)
  })
}
