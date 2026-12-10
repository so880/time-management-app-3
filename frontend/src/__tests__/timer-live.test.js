// 計測中の「数える分（席にいた時間）」の数え方（lib/timerLive.js の純粋な関数。2026-12-01）
// どの画面（ホームの「今日」・解除の条件・習慣の全画面ロック・集中モード）も、本体の数える分と同じ出どころになることを確かめる
import { describe, expect, it } from 'vitest'
import { countedLine, habitLockMinutes, liveCounts, secSinceMidnight, todayCountedMin, uncountedText } from '../lib/timerLive.js'
import { condModel } from '../screens/home/unlockConds.js'

const at = (h, m = 0, s = 0) => new Date(2026, 11, 1, h, m, s).getTime()
// 本体の /api/timer/live の返事（本番の日・席にいない）
const gatedAway = {
  running: true, source: 'widget', auto: false, gating: true, mode: 'on',
  measured_min: 204, credited_min: 6, measured_today_min: 204, credited_today_min: 6,
  counting: false, reason: 'away', since_min: 30, message: '席にいない（30分前から）・今は数えていません',
  hint: '席に戻ると、また数えます', detail: '',
  uncounted: [{ code: 'camera_off', label: 'カメラ停止', minutes: 128 }, { code: 'away', label: '席にいない', minutes: 70 }],
}

describe('計測中（本番の日）', () => {
  it('ホームの「今日」は計測した分ではなく数える分で増える（止めても下がらない）', () => {
    const c = liveCounts(gatedAway, 205 * 60, at(14, 26))
    expect(c.measured).toBe(205)
    expect(c.credited).toBe(6)
    expect(countedLine(c)).toBe('計測 205分／数えた 6分')
    const base = 85   // 記録済みの数える分
    const before = todayCountedMin(base, c)
    expect(before).toBe(91)
    // 止めて記録すると、本体の今日の数える分（state.study_time_total）が 85＋6 になり、計測中の分は無くなる
    expect(todayCountedMin(base + 6, null)).toBe(before)
  })
  it('解除の条件の「勉強 ○/目標」も同じ数（あと何分）', () => {
    const c = liveCounts(gatedAway, 205 * 60, at(14, 26))
    const gate = { required: [], habits: [], remaining: [], tasks_done: true, goal_met: false }
    const m = condModel({ gate, todayMin: todayCountedMin(85, c), target: 180, nowMin: 14 * 60 })
    expect(m.studyLeft).toBe(180 - 91)
  })
  it('数えていないときは理由と次にすることを出す', () => {
    const c = liveCounts(gatedAway, 205 * 60, at(14, 26))
    expect(c.counting).toBe(false)
    expect(c.message).toContain('今は数えていません')
    expect(c.hint).toBe('席に戻ると、また数えます')
    expect(uncountedText(c.uncounted)).toBe('カメラ停止 128分・席にいない 70分')
  })
  it('数える分は計測の分を超えない（本体の値が少し進んでいても）', () => {
    const c = liveCounts({ ...gatedAway, credited_min: 30, credited_today_min: 30, counting: true }, 20 * 60, at(10, 20))
    expect(c.credited).toBe(20)
    expect(c.message).toBe('')
  })
})

describe('試運転の日・在席判定オフの日', () => {
  it('計測した分＝数える分（今までどおり）', () => {
    const live = { running: true, gating: false, mode: 'trial', credited_min: 0, credited_today_min: 0, counting: true }
    const c = liveCounts(live, 25 * 60 + 40, at(10, 25, 40))
    expect([c.measured, c.credited, c.creditedToday]).toEqual([25, 25, 25])
    expect(todayCountedMin(100, c)).toBe(125)
    expect(liveCounts({ ...live, mode: 'off' }, 600, at(10)).credited).toBe(10)
  })
})

describe('自動のタイマー・計測していないとき', () => {
  it('自動のタイマーは答えるまで今日の勉強に足さない', () => {
    const c = liveCounts({ ...gatedAway, auto: true }, 600, at(10))
    expect(todayCountedMin(50, c)).toBe(50)
  })
  it('計測していない（本体が running=false）・読み込み前は足さない', () => {
    expect(liveCounts({ running: false }, 600, at(10))).toBe(null)
    expect(liveCounts(null, 600, at(10))).toBe(null)
    expect(todayCountedMin(50, null)).toBe(50)
  })
})

describe('0時をまたぐ計測', () => {
  it('今日の勉強には 0時以降の分だけを足す（本番は本体の今日の数える分、試運転は 0時からの計測の分）', () => {
    const now = at(0, 10, 30)
    expect(secSinceMidnight(now)).toBe(630)
    const gated = liveCounts({ ...gatedAway, counting: true, credited_min: 20, credited_today_min: 10 }, 20 * 60 + 30, now)
    expect([gated.credited, gated.creditedToday, gated.measuredToday]).toEqual([20, 10, 10])
    const trial = liveCounts({ running: true, gating: false }, 20 * 60 + 30, now)
    expect([trial.credited, trial.creditedToday]).toEqual([20, 10])
  })
})

describe('習慣の全画面ロックの今日の合計（完了の判定と同じ数）', () => {
  const now = at(10, 30)
  it('ふつうの習慣：記録済みの席にいた時間＋計測中の今日の数える分（計測した分では進まない）', () => {
    const c = liveCounts({ ...gatedAway, credited_today_min: 4 }, 25 * 60, now)
    expect(habitLockMinutes({ before: 10, timerOnly: false, counts: c, running: true, liveSec: 25 * 60, nowMs: now })).toBe(14)
  })
  it('本体の値がまだ届いていないときは記録済みの分のまま（増やしすぎない）', () => {
    expect(habitLockMinutes({ before: 10, timerOnly: false, counts: null, running: true, liveSec: 600, nowMs: now })).toBe(10)
  })
  it('timer_only の習慣（画角外・カメラ停止）はタイマーの分', () => {
    expect(habitLockMinutes({ before: 10, timerOnly: true, counts: null, running: true, liveSec: 25 * 60, nowMs: now })).toBe(35)
  })
  it('この習慣を計測していなければ記録済みの分だけ', () => {
    expect(habitLockMinutes({ before: 10, timerOnly: true, counts: null, running: false, liveSec: 999, nowMs: now })).toBe(10)
  })
})

// ---- 第2弾（2026-12-01）：二重に数えない・席を離れて止めた ----
describe('集中モードを始められない理由（小窓の手のタイマーの計測中）', () => {
  it('小窓の手のタイマーの計測中だけ理由を出す（自動のタイマー・iPhone・止まっているときは出さない）', async () => {
    const { focusBlockedReason } = await import('../lib/timerLive.js')
    expect(focusBlockedReason({ live: true, auto: false, fromPhone: false, liveTask: '数学' })).toContain('小窓で「数学」を計測中')
    expect(focusBlockedReason({ live: true, auto: true, liveTask: '' })).toBe('')
    expect(focusBlockedReason({ live: true, fromPhone: true, liveTask: '英単語' })).toBe('')
    expect(focusBlockedReason({ live: false })).toBe('')
  })
})

describe('席を離れて止めた知らせ', () => {
  it('止めた時刻・計測と数えた分・続きから始める', async () => {
    const { lastStopView } = await import('../lib/timerLive.js')
    const v = lastStopView({ reason: '席を離れた', at_hm: '10:05', task: '数学', source: 'widget',
                             counted: { measured_min: 5, credited_min: 5 } })
    expect(v.title).toBe('席を離れたので 10:05 で止めました（「数学」）')
    expect(v.counted).toBe('計測 5分・数えたのは 5分')
    expect(v.resumeLabel).toBe('小窓で続きから始める')
    expect(lastStopView({ reason: '席を離れた', at_hm: '10:05', task: '数学', source: 'app' }).resumeLabel).toBe('集中モードを続きから始める')
    expect(lastStopView(null)).toBe(null)
  })
})
