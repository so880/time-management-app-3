// スマホ・iPad から開いたときの画面の選び方と表示の計算（lib/phoneView.js）
import { describe, expect, it } from 'vitest'
import { afterStopText, dueLabel, pickView, remainingCount, scheduleState, urgentItems } from '../lib/phoneView.js'
import { fmtClockShort } from '../lib/format.js'

describe('pickView', () => {
  it('PC の中ではいつも今までの画面', () => {
    expect(pickView({ remote: false, width: 390 })).toBe('full')
    expect(pickView({ remote: false, width: 1720 })).toBe('full')
  })
  it('スマホ（狭い）はスマホのホーム、iPad（広い）は今までの画面', () => {
    expect(pickView({ remote: true, width: 390 })).toBe('phone')
    expect(pickView({ remote: true, width: 1024 })).toBe('full')
    expect(pickView({ remote: true, width: 1366 })).toBe('full')
  })
  it('URL の ?view= と、本人が選んだものが優先', () => {
    expect(pickView({ remote: false, width: 1720, query: '?view=phone' })).toBe('phone')
    expect(pickView({ remote: true, width: 390, query: '?view=full' })).toBe('full')
    expect(pickView({ remote: true, width: 390, saved: 'full' })).toBe('full')
    expect(pickView({ remote: true, width: 390, saved: 'full', query: '?view=phone' })).toBe('phone')
    expect(pickView({ remote: true, width: 390, saved: 'xx' })).toBe('phone')
  })
})

describe('scheduleState', () => {
  it('終わった・いま・これから・終日', () => {
    expect(scheduleState({ start: '09:00', end: '10:30' }, '11:00')).toBe('past')
    expect(scheduleState({ start: '09:00', end: '10:30' }, '09:00')).toBe('now')
    expect(scheduleState({ start: '09:00', end: '10:30' }, '08:59')).toBe('next')
    expect(scheduleState({ start: '', end: '' }, '08:59')).toBe('allday')
  })
  it('日をまたぐ予定は終わりを翌日として扱う', () => {
    expect(scheduleState({ start: '23:00', end: '01:00' }, '23:30')).toBe('now')
    expect(scheduleState({ start: '23:00', end: '06:30' }, '05:00')).toBe('now')
    expect(scheduleState({ start: '23:00', end: '06:30' }, '21:00')).toBe('next')
  })
})

describe('表示の言葉', () => {
  it('期限', () => {
    expect(dueLabel(-2)).toBe('2日過ぎ')
    expect(dueLabel(0)).toBe('今日まで')
    expect(dueLabel(1)).toBe('明日まで')
    expect(dueLabel(3)).toBe('3日後まで')
    expect(dueLabel(null)).toBe('')
  })
  it('経過時間', () => {
    expect(fmtClockShort(0)).toBe('0:00')
    expect(fmtClockShort(725)).toBe('12:05')
    expect(fmtClockShort(3725)).toBe('1:02:05')
  })
})

describe('急ぎ・あと何件', () => {
  const summary = {
    must: [{ title: 'A', done: false }, { title: 'B', done: true }],
    habits: [{ title: 'H1', done: false, record_only: false }, { title: '筋トレ', done: false, record_only: true },
      { title: 'H2', done: true, record_only: false }],
    due: [{ title: 'レポート', days_left: 1 }],
  }
  it('終わっていない必須と、解放の条件に入る習慣だけ数える（記録だけの習慣は数えない）', () => {
    expect(remainingCount(summary)).toBe(2)
    expect(urgentItems(summary).habits.map((h) => h.title)).toEqual(['H1'])
    expect(urgentItems(null)).toEqual({ must: [], habits: [], due: [] })
  })
})

describe('止めたあとの知らせ（2026-12-01）', () => {
  it('最後の記録の計測した分と数えた分、答え待ちの自動の計測の数', () => {
    expect(afterStopText({ last_record: { task: '就活', minutes: 205, credited: 6, at: '14:26' }, auto_pending: 1 }))
      .toBe('最後の記録：「就活」計測 205分／数えた 6分（14:26）。自動の計測 1件は、PC で答えるまで数えません（今日中）')
  })
  it('どちらも無ければ空・古い本体（項目なし）でも落ちない', () => {
    expect(afterStopText({})).toBe('')
    expect(afterStopText(null)).toBe('')
  })
})

// ---- 統合（2026-12-01）：スマホのホームから始められなかった理由 ----
describe('始められなかった理由', () => {
  it('本体の理由（409 の文）をそのまま「始まりませんでした」に付ける', async () => {
    const { startRefusedText } = await import('../lib/phoneView.js')
    expect(startRefusedText('英語', new Error('アプリの集中モードで「数学」を計測中です。集中モードを終えてから小窓で始めてください')))
      .toBe('「英語」は始まりませんでした：アプリの集中モードで「数学」を計測中です。集中モードを終えてから小窓で始めてください')
    expect(startRefusedText('英語', null)).toBe('「英語」は始まりませんでした：理由が分かりません（PC が動いているか確かめてください）')
  })
})
