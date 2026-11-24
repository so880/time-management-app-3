// 解除の条件（unlockConds）・1 日の形（dayModel）・小窓の経過（widgetStatus）・習慣の通知（habitStage）・
// 「今日」のまとめと記録（DaySummary.checkRules・RecordDay.buildColumns / placeLabels）
import { describe, expect, it } from 'vitest'
import { condModel, gateProgress, habitState, studyGoalMet } from '../screens/home/unlockConds.js'
import { dayModel } from '../screens/today/dayModel.js'
import { elapsedSec, nextTickDelayMs } from '../lib/widgetStatus.js'
import { habitStage } from '../lib/useHabitNotifier.js'
import { checkRules } from '../screens/today/DaySummary.jsx'
import { buildColumns, placeLabels } from '../screens/today/RecordDay.jsx'
import { remainStudySec } from '../screens/home/RemainTime.jsx'

const gate = {
  required: [{ id: 1, title: 'ES', checked: true }, { id: 2, title: 'SPI', checked: false }],
  habits: [
    { id: 10, title: '英語', done: false, start: '09:00', end: '10:00' },
    { id: 11, title: '筋トレ', done: false, record_only: true },
    { id: 12, title: '読書', done: true },
  ],
  remaining: [{ id: 2 }, { id: 10 }],
  tasks_done: false,
  game_base: false,
  game_window: { start: '07:00', end: '21:00' },
}

describe('unlockConds', () => {
  it('gateProgress：記録だけの習慣は数えない・残りは本体の remaining', () => {
    const p = gateProgress(gate)
    expect(p.must).toMatchObject({ done: 1, total: 2 })
    expect(p.habits).toMatchObject({ done: 1, total: 2 })
    expect(p.left).toBe(2)
    expect(p.segs.map((s) => s.done)).toEqual([true, false, false, true])
    expect(gateProgress(null)).toBeNull()
  })
  it('gateProgress：消えていく途中の必須は済みとして数える', () => {
    expect(gateProgress(gate, [2]).segs[1].done).toBe(true)
  })
  it('gateProgress：/api/todo/today の形（must）でも数える', () => {
    expect(gateProgress({ must: [{ id: 1, checked: false }], habits: [] }).must.total).toBe(1)
  })
  it('habitState：時間の前・中・後・自由枠', () => {
    const h = { start: '09:00', end: '10:00' }
    expect(habitState(h, 8 * 60).note).toBe('1時間後から')
    expect(habitState(h, 9 * 60 + 30)).toMatchObject({ tone: 'now', note: 'いま・あと30分' })
    expect(habitState(h, 11 * 60).tone).toBe('late')
    expect(habitState({ need_minutes: 30 }, 0).win).toBe('自由枠・30分')
  })
  it('condModel：ゲームの時間帯と勉強の残り', () => {
    const m = condModel({ gate, todayMin: 50, target: 120, nowMin: 22 * 60 })
    expect(m.inWindow).toBe(false)
    expect(m.studyLeft).toBe(70)
    expect(condModel({ gate, todayMin: 0, target: 0, nowMin: 8 * 60 }).inWindow).toBe(true)
    // 本体が game_window を返さない古い版：予備の値（07:00〜21:00）
    expect(condModel({ gate: { ...gate, game_window: undefined }, nowMin: 6 * 60 }).inWindow).toBe(false)
  })
  // 勉強の ✓ は goal_met だけ。時間帯は別の条件（21:00 過ぎに目標達成が未達成に見えた不具合）
  it('condModel：勉強は達成・時間外 → 勉強 ✓、ゲームの時間帯 ✗', () => {
    const g = { ...gate, goal_met: true, game_window_open: false, game_base: false, study_minutes: 413, target_value: 180 }
    const m = condModel({ gate: g, todayMin: 413, target: 180, nowMin: 21 * 60 + 30 })
    expect(m.studyOk).toBe(true)
    expect(m.studyLeft).toBe(0)
    expect(m.inWindow).toBe(false)
  })
  it('condModel：勉強は未達成・時間内 → 勉強 ✗、ゲームの時間帯 ✓', () => {
    const g = { ...gate, goal_met: false, game_window_open: true, game_base: false }
    const m = condModel({ gate: g, todayMin: 100, target: 180, nowMin: 15 * 60 })
    expect(m.studyOk).toBe(false)
    expect(m.studyLeft).toBe(80)
    expect(m.inWindow).toBe(true)
  })
  it('condModel：勉強も時間帯も満たす → どちらも ✓', () => {
    const g = { ...gate, goal_met: true, game_window_open: true, game_base: true }
    const m = condModel({ gate: g, todayMin: 200, target: 180, nowMin: 20 * 60 + 59 })
    expect(m.studyOk).toBe(true)
    expect(m.inWindow).toBe(true)
  })
  it('studyGoalMet：goal_met が無い古い本体は分数で比べる（目標 0 は未達成）', () => {
    expect(studyGoalMet({}, 180, 180)).toBe(true)
    expect(studyGoalMet({}, 179, 180)).toBe(false)
    expect(studyGoalMet({}, 10, 0)).toBe(false)
    expect(studyGoalMet({ goal_met: false }, 999, 180)).toBe(false)   // 本体の判定（日付の確認を含む）を優先
  })
})

describe('dayModel（空き時間）', () => {
  const items = [
    { category: '睡眠', start: '23:30', end: '07:00' },
    { category: '大学', start: '09:00', end: '10:30', kind: 'schedule' },
    { category: '予定', start: '10:00', end: '11:00', kind: 'event' },
    { category: '予定', start: '13:00', end: '13:10', kind: 'event', cancelled: true },
  ]
  it('起きている時間・重なり・空き', () => {
    const m = dayModel(items, false, 0)
    expect([m.wake, m.bed]).toEqual([420, 1410])
    expect(m.busy.map((b) => [b.s, b.e, b.lane, b.lanes])).toEqual([[540, 630, 0, 2], [600, 660, 1, 2]])
    expect(m.gaps).toEqual([{ s: 420, e: 540 }, { s: 660, e: 1410 }])
    expect(m.freeTotal).toBe(120 + 750)
    expect(m.focus).toMatchObject({ s: 660, mode: 'longest' })
  })
  it('今日なら「いま」の空き → 無ければ次の空き', () => {
    expect(dayModel(items, true, 8 * 60).focus).toMatchObject({ s: 420, mode: 'now' })
    expect(dayModel(items, true, 9 * 60 + 30).focus).toMatchObject({ s: 660, mode: 'next' })
  })
  it('15 分未満の空きは数えない・日をまたぐ予定は起きている間だけ', () => {
    const m = dayModel([{ category: '予定', start: '07:00', end: '23:50' }, { category: '予定', start: '23:00', end: '01:00' }], false, 0)
    expect(m.gaps).toEqual([{ s: 360, e: 420 }])
  })
})

describe('widgetStatus（小窓の経過）', () => {
  it('started_at から数える', () => {
    const st = { running: true, started_at: 1000 }
    expect(elapsedSec(st, 1_065_900)).toBe(65)
    expect(elapsedSec({ running: false, started_at: 1000 }, 2_000_000)).toBe(0)
  })
  it('started_at が無い古い本体は elapsed_sec＋読んでからの経過', () => {
    expect(elapsedSec({ running: true, elapsed_sec: 10, fetchedAt: 5000 }, 8200)).toBe(13)
  })
  it('次の境目までの待ち（少し遅らせる）', () => {
    const st = { running: true, started_at: 1000 }
    expect(nextTickDelayMs(st, 1_000_250)).toBe(765)
    expect(nextTickDelayMs(st, 1_000_000)).toBe(1015)
    expect(nextTickDelayMs(st, 1_030_000, 60000)).toBe(30015)   // 分ごと
  })
})

describe('habitStage（習慣の通知）', () => {
  it('5 分前・開始・終わり・日をまたぐ', () => {
    expect(habitStage(600, 660, 596)).toBe('pre')
    expect(habitStage(600, 660, 590)).toBeNull()
    expect(habitStage(600, 660, 610)).toBe('now')
    expect(habitStage(600, 660, 660)).toBeNull()
    expect(habitStage(1380, 60, 1430)).toBe('now')
    expect(habitStage(600, -1, 600)).toBe('now')     // 終わりなし＝開始の分だけ
    expect(habitStage(-1, 660, 600)).toBeNull()
  })
})

describe('まとめ・記録・まだ勉強できる時間', () => {
  it('checkRules：カテゴリ・PC のアプリ（部分一致）・1 日の支出', () => {
    const stats = { categories: { 'ゲーム': 90 }, pc_apps: [{ app: 'steam.exe', minutes: 40 }, { app: 'SteamWebHelper', minutes: 10 }], money: { total: 3200.4 } }
    const r = checkRules([
      { key: 'ゲーム', max_minutes: 60 },
      { kind: 'pc_app', key: 'steam', max_minutes: 60 },
      { kind: 'money_day', max_minutes: '3000' },
      { key: 'x', max_minutes: 0 },
    ], stats)
    expect(r.map((x) => [x.used, x.over])).toEqual([[90, true], [50, false], [3200, true]])
    expect(r[2].isMoney).toBe(true)
  })
  it('buildColumns：予定（日をまたぐと 2 本）・記録・PC（短い切れ目はつなぐ）', () => {
    const dayStartMs = new Date(2026, 10, 8).getTime()
    const at = (h, m = 0) => (dayStartMs + (h * 60 + m) * 60000) / 1000
    const { cols, lo, hi } = buildColumns({
      items: [
        { kind: 'event', category: '予定', start: '23:00', end: '01:00', title: '夜' },
        { kind: 'entry', start: '09:00', end: '09:30', title: '散歩' },
        { kind: 'event', category: '睡眠', start: '00:00', end: '07:00', title: '睡眠' },
      ],
      day: { pc: [{ start_ts: at(10), end_ts: at(10, 30), app: 'code.exe' }, { start_ts: at(10, 35), end_ts: at(11), app: 'chrome.exe' }] },
      presence: { enabled: false },
      dayStartMs,
      m: { wake: 420, bed: 1380 },
    })
    expect([lo, hi]).toEqual([0, 1440])   // 日をまたぐ予定の分まで広げる
    expect(cols.map((c) => c.key)).toEqual(['plan', 'rec', 'pc'])
    expect(cols[0].bars.map((b) => [b.s, b.e])).toEqual([[1380, 1440], [0, 60]])
    expect(cols[1].sub).toBe('合計 30分')
    expect(cols[2].bars).toHaveLength(1)
    expect(cols[2].bars[0]).toMatchObject({ s: 600, e: 660, used: 55 })
    expect(cols[2].bars[0].label).toMatch(/ など$/)
  })
  it('placeLabels：入りきらないときは長いものを優先し、重ならないよう下へずらす', () => {
    const bars = [{ s: 0, e: 10, label: 'a' }, { s: 1, e: 100, label: 'b' }, { s: 2, e: 50, label: 'c' }]
    const out = placeLabels(bars, (m) => m, 36)   // 18px の名前が 2 つだけ入る
    expect(out.map((l) => l.b.label).sort()).toEqual(['b', 'c'])
    expect(out[1].top - out[0].top).toBeGreaterThanOrEqual(18)
  })
  it('remainStudySec：今日の時間帯の残り', () => {
    const now = new Date(2026, 10, 9, 10, 30).getTime()   // 月曜 10:30
    const settings = { daily_routine: [[{ start: '09:00', end: '12:00' }, { start: '13:00', end: '14:00' }]] }
    expect(remainStudySec(settings, now)).toBe((90 + 60) * 60)
    expect(remainStudySec(settings, new Date(2026, 10, 9, 15).getTime())).toBe(0)
  })
})
