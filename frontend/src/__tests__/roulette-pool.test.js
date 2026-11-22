// ルーレットの2段階（本体 logic.get_pool と同じ決まり）：締め切り（期限切れ〜7日後）→ 無ければ長期
import { describe, expect, it } from 'vitest'
import { roulettePool, rouletteStage } from '../lib/assignments.js'

const a = (id, days_left, extra = {}) => ({ id, title: 'T' + id, days_left, done: false, enabled: true, ...extra })

describe('roulettePool', () => {
  it('段階の境目は 7 日（その日を含む）', () => {
    expect(rouletteStage(a(1, -2), 7)).toBe(1)
    expect(rouletteStage(a(1, 7), 7)).toBe(1)
    expect(rouletteStage(a(1, 8), 7)).toBe(2)
    expect(rouletteStage(a(1, null), 7)).toBe(2)
  })
  it('締め切りの項目があればそれだけ・完了と無効は除く', () => {
    const p = roulettePool([a(1, 3), a(2, 20), a(3, null), a(4, 1, { done: true }), a(5, 0, { enabled: false })], 7)
    expect(p.stage).toBe(1)
    expect(p.items.map((x) => x.id)).toEqual([1])
  })
  it('無ければ長期（先の期限・期限なし。重点が先）', () => {
    const p = roulettePool([a(2, 20), a(3, null, { focus: true })], 7)
    expect(p.stage).toBe(2)
    expect(p.items.map((x) => x.id)).toEqual([3, 2])
  })
})
