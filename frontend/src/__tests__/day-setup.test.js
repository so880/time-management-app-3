// 起動時の「やることを決める」：締切が近いものは必須に固定、Notion の作業予定はスイッチで必須に入れる／外す
import { describe, expect, it } from 'vitest'
import { countMust, countRoulette, dueLabel, groupRows, isForced, toggleWork, workState, workWhen } from '../lib/daySetup.js'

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
  it('まとまりに分け、作業予定の項目は必須・必須にしないものに重ねて出さない', () => {
    const rows = [
      row({ key: 'f', due: TODAY, asg_id: 1 }),
      row({ key: 'w', due: '2026-11-20', asg_id: 2 }),
      row({ key: 'm', source: 'new', must: true }),
      row({ key: 'r', due: '2026-11-30', asg_id: 3 }),
    ]
    const g = groupRows(rows, TOMORROW, new Set([1, 2]))
    expect(g.forced.map((r) => r.key)).toEqual(['f'])   // 締切が近いものは作業予定でも「締切が近い」に出す
    expect(g.must.map((r) => r.key)).toEqual(['m'])
    expect(g.rest.map((r) => r.key)).toEqual(['r'])
    expect(countMust(rows, TOMORROW)).toBe(2)
    expect(countRoulette(rows)).toBe(3)
  })
})

describe('Notion の作業予定', () => {
  const w = { asg_id: 7, title: 'ベルシステム24 AI面接', tag: '就活', due: '', forced: false,
              plan_start: TODAY, plan_end: TODAY, start: '13:00', end: '14:00', allday: false }
  it('行が無ければ足し、外すと消す', () => {
    const on = toggleWork([], w, true, TOMORROW)
    expect(on).toHaveLength(1)
    expect(on[0]).toMatchObject({ asg_id: 7, must: true, source: 'notion_work', notion: true })
    expect(workState(on, w, TOMORROW).on).toBe(true)
    expect(toggleWork(on, w, false, TOMORROW)).toEqual([])
  })
  it('繰り越しの行があれば、その必須だけを切り替える', () => {
    const rows = [row({ key: 'a7', asg_id: 7, due: '2026-11-20' })]
    const on = toggleWork(rows, w, true, TOMORROW)
    expect(on).toHaveLength(1)
    expect(on[0].must).toBe(true)
    expect(toggleWork(on, w, false, TOMORROW)[0].must).toBe(false)
  })
  it('締切が近いものは外せない', () => {
    const rows = [row({ key: 'a7', asg_id: 7, due: TODAY, must: true })]
    expect(toggleWork(rows, w, false, TOMORROW)).toBe(rows)
    expect(workState(rows, w, TOMORROW)).toMatchObject({ on: true, forced: true })
  })
  it('時刻・期間の表示', () => {
    const md = (s) => s.slice(5).replace('-', '/')
    expect(workWhen(w, md)).toBe('13:00〜14:00')
    expect(workWhen({ ...w, allday: true, start: '', plan_start: '2026-11-08', plan_end: '2026-11-12' }, md)).toBe('11/08〜11/12')
    expect(workWhen({ ...w, allday: true, start: '' }, md)).toBe('終日')
  })
})
