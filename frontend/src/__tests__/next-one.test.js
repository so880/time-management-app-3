// ホームの「次の1つ」の表示（lib/nextOne.js）・締め切りの面の1日あたり（lib/sheet.js）・直近28日で勉強した日（lib/studyDays.js）
// 段と重みは本体（backend/app/logic.py roulette_candidates。backend/tests/test_roulette_stages.py）が決める。ここは見せ方だけ
import { describe, expect, it } from 'vitest'
import { faceOf, stageNote } from '../lib/nextOne.js'
import { dueShort, dueTone, perDayView, TIER_LABEL, SHEET_NEAR_TITLE } from '../lib/sheet.js'
import { streakOf, studyDaysIn } from '../lib/studyDays.js'

const TODAY = '2026-12-04'

describe('次の1つの面', () => {
  it('印：必須・期限切れ・今日締め切り・締め切りが近いもの・あとN日・締め切りなし', () => {
    expect(faceOf({ title: 'A', kind: 'must' }).tag).toBe('今日の必須')
    // 同じ名前のシートの行にまとめた必須（段①）も「今日の必須」
    expect(faceOf({ title: 'A', kind: 'sheet', stage: 1, sheet_task_id: 'T1' }).tag).toBe('今日の必須')
    expect(faceOf({ title: 'A', kind: 'sheet', stage: 2, reasons: ['期限切れ'] })).toMatchObject({ tag: '期限切れ', tone: 'red', mm: '' })
    expect(faceOf({ title: 'A', kind: 'sheet', stage: 2, reasons: ['締切が今日'], days_left: 0 }).tag).toBe('今日締め切り')
    expect(faceOf({ title: 'A', kind: 'sheet', stage: 2, reasons: ['必要時間が上限超え'], today_min: 120, days_left: 2 }))
      .toMatchObject({ tag: '今日やる', mm: '今日は 2時間' })
    expect(faceOf({ title: 'A', kind: 'sheet', stage: 3, days_left: 4, per_day: 86.4 })).toMatchObject({ tag: 'あと4日', mm: '1日あたり 1時間27分' })
    expect(faceOf({ title: 'A', kind: 'assignment', stage: 5, days_left: null }).tag).toBe('締め切りなし')
  })
  it('段の説明：いまの段と件数・次の段・締め切りなしは最後だけ', () => {
    const stages = [{ stage: 1, label: '今日の必須', count: 0 }, { stage: 2, label: '締め切りが近いもの', count: 4 },
      { stage: 3, label: '今週（7日以内）', count: 2 }, { stage: 4, label: '先のもの', count: 5 }, { stage: 5, label: '締め切りなし', count: 7 }]
    expect(stageNote({ stage: 2, label: '締め切りが近いもの', count: 4, stages }))
      .toBe('締め切りが近いもの 4件から（なくなったら 今週（7日以内） → 先のもの。締め切りなしは最後だけ）')
    expect(stageNote({ stage: 5, label: '締め切りなし', count: 7, stages })).toContain('ほかに出せるものがない')
    expect(stageNote({ stage: 0, stages })).toContain('出せるものがありません')
  })
})

describe('締め切りの面', () => {
  it('名前は「締め切りが近いもの」', () => {
    expect(SHEET_NEAR_TITLE).toBe('締め切りが近いもの')
    expect(TIER_LABEL[1]).toBe('締め切りが近いもの')
  })
  it('締切の短い文と色', () => {
    expect(dueShort({ due: '2026-12-03' }, TODAY)).toBe('期限切れ 12/3')
    expect(dueShort({ due: TODAY, due_time: '23:59' }, TODAY)).toBe('今日 23:59 締め切り')
    expect(dueShort({ due: '2026-12-08' }, TODAY)).toBe('12/8 締め切り（あと4日）')
    expect(dueTone({ due: '2026-12-03' }, TODAY)).toBe('red')
    expect(dueTone({ due: TODAY }, TODAY)).toBe('orange')
    expect(dueTone({ due: '2026-12-08' }, TODAY, true)).toBe('blue')
  })
  it('1日あたり＝残り ÷ 今日を含めた日数（Apps Script の per_day を使う）', () => {
    const v = perDayView({ due: '2026-12-08', estimate: 435, done_min: 0, per_day: 87 }, TODAY)
    expect(v).toMatchObject({ label: '1日あたり', minutes: 87, rest: '残り 7時間15分 ÷ 5日' })
  })
  it('今日やる分は「今日は ○分」（今日の分があればその値）と数えた分', () => {
    const v = perDayView({ due: '2026-12-06', estimate: 385, done_min: 25, per_day: 120, today_min: 120, credited_today: 25 },
      TODAY, { isToday: true })
    expect(v.label).toBe('今日は')
    expect(v.minutes).toBe(120)
    expect(v.rest).toBe('数えた 25分・残り 6時間 ÷ 3日')
    expect(v.ratio).toBeCloseTo(25 / 120)
    // 今日の分が無い（やる日が今日）ときは1日あたりの切り上げ
    expect(perDayView({ due: '2026-12-10', estimate: 315, done_min: 0, per_day: 45 }, TODAY, { isToday: true }).minutes).toBe(45)
  })
  it('出せないとき：目安が空・締め切りが空・今日締め切り・期限切れ', () => {
    expect(perDayView({ due: '2026-12-07', estimate: null }, TODAY).note).toBe('目安(分)が空なので、1日あたりを出せません')
    expect(perDayView({ due: '', estimate: 60 }, TODAY).note).toContain('締め切りが空')
    expect(perDayView({ due: TODAY, estimate: 60 }, TODAY).note).toContain('今日中に')
    expect(perDayView({ due: '2026-12-01', estimate: 60 }, TODAY).note).toContain('終わったかどうかだけ')
  })
})

describe('直近28日で勉強した日（表示だけ）', () => {
  const mins = { '2026-12-04': 30, '2026-12-03': 0, '2026-12-02': 10, '2026-12-01': 5, '2026-11-07': 40, '2026-11-06': 50 }
  const of = (d) => mins[d] ?? 0
  it('1日抜けても 0 に戻らない数（28日の窓の外は数えない）', () => {
    expect(studyDaysIn(of, TODAY)).toBe(4)   // 12/4・12/2・12/1・11/7（11/6 は29日前）
  })
  it('続いた日数は副（今日がまだ 0 分なら昨日から）', () => {
    expect(streakOf(of, TODAY)).toBe(1)
    expect(streakOf(of, '2026-12-03')).toBe(2)
  })
})
