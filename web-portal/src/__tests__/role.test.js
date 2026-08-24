// role.js 单元冒烟测试（项目契约：四角色守卫 + 非法角色拒绝）
import { describe, it, expect, beforeEach, afterEach } from 'vitest'
import { ROLES, currentRole, setRole } from './role'

// node 环境无 localStorage——用最小 mock
const store = new Map()
globalThis.localStorage = {
  getItem: (k) => store.get(k) ?? null,
  setItem: (k, v) => store.set(k, String(v)),
}

describe('角色守卫（01 §6 / 04 §10 契约）', () => {
  beforeEach(() => store.clear())
  afterEach(() => store.clear())

  it('四角色枚举完整', () => {
    expect(ROLES).toEqual(['风控值班员', '风控审批官', '合规审计员', '风控策略管理员'])
  })

  it('缺省角色回退风控值班员', () => {
    expect(currentRole()).toBe('风控值班员')
  })

  it('合法角色可设置并读回', () => {
    setRole('风控审批官')
    expect(currentRole()).toBe('风控审批官')
  })

  it('非法角色拒绝写入', () => {
    setRole('黑客')
    expect(currentRole()).toBe('风控值班员')
  })
})
