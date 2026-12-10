// 起動時の「やることを決める」：締切が近いものは必須に固定（Notion の作業予定の欄は 2026-12-03 に外した）
import { describe, expect, it } from 'vitest'
import { countMust, countRoulette, dueLabel, groupRows, isForced } from '../lib/daySetup.js'

const TODAY = '2026-11-09'
const TOMORROW = '2026-11-10'
const row = (o) => ({ key: o.key, source: 'asg', title: o.title ?? o.key, tag: '', due: '', must: false, asg_id: null, ...o })

describe('締切と必須', () => {
  it('今日・明日・期限切れは固定、その先は固定しない', () => {
    expect(isForced(row({ key: 'a', due: '2026-11-08' }), TOMORROW)).toBe(true)
    expect(isForced(row({ key: 'b', due: TOMORROW }), TOMORROW)).toBe(true)
    expect(isForced(row({ key: 'c', due: '2026-11-11' }), TOMORROW)).toBe(false)
    expect(isForced(row({ key: 'd' }), TOMORROW)).toBe(false)
  })
  it('締切の言い方', () => {
    expect(dueLabel('2026-11-07', TODAY)).toBe('期限切れ（2日前）')
    expect(dueLabel(TODAY, TODAY)).toBe('今日が締切')
    expect(dueLabel(TOMORROW, TODAY)).toBe('明日が締切')
    expect(dueLabel('2026-11-14', TODAY)).toBe('あと5日')
  })
  it('まとまりに分ける（締切が近い・必須・必須にしないもの）', () => {
    const rows = [
      row({ key: 'f', due: TODAY, asg_id: 1 }),
      row({ key: 'w', due: '2026-11-20', asg_id: 2 }),
      row({ key: 'm', source: 'new', must: true }),
      row({ key: 'r', due: '2026-11-30', asg_id: 3 }),
    ]
    const g = groupRows(rows, TOMORROW)
    expect(g.forced.map((r) => r.key)).toEqual(['f'])
    expect(g.must.map((r) => r.key)).toEqual(['m'])
    expect(g.rest.map((r) => r.key)).toEqual(['w', 'r'])
    expect(countMust(rows, TOMORROW)).toBe(2)
    expect(countRoulette(rows)).toBe(3)
  })
})
