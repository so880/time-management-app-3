import { describe, expect, it } from 'vitest'
import {
  askText, canWrite, completeText, dueText, fetchedText, needChoices, needText, rowSub, showOnHome, stateText,
  todayMinText, todayRatio, todaySpentText, todayTally, withLocalDone, hasSheetWaiting, newlyRefused, createViewGate,
} from '../lib/sheet.js'

const TODAY = '2026-12-03'

describe('シートの状態', () => {
  it('ホームに出すのは、つながっているか読めない・古い内容のときだけ', () => {
    expect(showOnHome({ state: 'ok' })).toBe(true)
    expect(showOnHome({ state: 'stale' })).toBe(true)
    expect(showOnHome({ state: 'error' })).toBe(true)
    expect(showOnHome({ state: 'off' })).toBe(false)
    expect(showOnHome({ state: 'not_set' })).toBe(false)
    expect(showOnHome({ state: 'old_gas' })).toBe(false)
    expect(showOnHome(null)).toBe(false)
  })
  it('書けるかは本体の can_write', () => {
    expect(canWrite({ can_write: true })).toBe(true)
    expect(canWrite({ can_write: false })).toBe(false)
    expect(canWrite(null)).toBe(false)
  })
  it('状態の文（ok は空・古い版は貼り直しの案内）', () => {
    expect(stateText({ state: 'ok' })).toBe('')
    expect(stateText({ state: 'stale', message: '12分前の内容です' })).toBe('12分前の内容です')
    expect(stateText({ state: 'old_gas', message: '' })).toContain('貼り直して')
    expect(stateText(null)).toBe('読み込み中')
  })
  it('最後に読めた時刻', () => {
    expect(fetchedText({ fetched: '2026-12-03 10:20:05', age_min: 0 })).toBe('10:20 に読みました')
    expect(fetchedText({ fetched: '2026-12-03 10:20:05', age_min: 12 })).toBe('10:20 に読みました（12分前）')
    expect(fetchedText({ fetched: '' })).toBe('まだ読めていません')
  })
})

describe('やることの行', () => {
  it('締切の文：期限切れ・今日・先', () => {
    expect(dueText({ due: '2026-12-01' }, TODAY)).toBe('期限切れ 12/1')
    expect(dueText({ due: TODAY, due_time: '17:00' }, TODAY)).toBe('今日 17:00 締切')
    expect(dueText({ due: '2026-12-05' }, TODAY)).toBe('12/5 締切')
    expect(dueText({ due: '' }, TODAY)).toBe('')
  })
  it('今日の分の進み（今日の分があるものだけ・1 を超えない）', () => {
    expect(todayMinText({ today_min: 40, credited_today: 25 })).toBe('数えた 25 / 40分')
    expect(todayMinText({ today_min: null })).toBe('')
    expect(todayRatio({ today_min: 40, credited_today: 50 })).toBe(1)
    expect(todayRatio({ today_min: 40, credited_today: 10 })).toBe(0.25)
    expect(todayRatio({ today_min: null })).toBe(null)
  })
  it('今日の時間：数えた分を先に、計測した分が違えば並べる', () => {
    expect(todaySpentText({ credited_today: 30, measured_today: 34 })).toBe('今日 数えた 30分（計測 34分）')
    expect(todaySpentText({ credited_today: 30, measured_today: 30 })).toBe('今日 30分')
    expect(todaySpentText({})).toBe('')
  })
  it('補足に区分・締切・目安・送る途中・スマホで完了済みが並ぶ', () => {
    const s = rowSub({ category: '大学', due: TODAY, estimate: 120, done_min: 30, unsent_min: 15, pending_done: true,
                       reasons: ['締切が今日'] }, TODAY)
    expect(s).toBe('大学・今日 締切・やった 30 / 目安 120分・シートへ送る途中 15分・スマホで完了済み')
    expect(rowSub({ reasons: ['やる日'] }, TODAY)).toBe('やる日が今日')
    expect(rowSub({ category: '大学', estimate: 60, done_min: 10 }, TODAY, { compact: true })).toBe('大学')
  })
  it('件数は済み／全部', () => {
    expect(todayTally({ today_tasks: [{ done: true }, { done: false }, { done: true, name: '' }] })).toEqual({ done: 2, total: 3 })
    expect(todayTally(null)).toEqual({ done: 0, total: 0 })
  })
})

describe('答えが要るもの・問い・完了', () => {
  it('時間：分からないときは「入っていた／送る／送らない」', () => {
    const n = { kind: 'time', row_id: 5, id: 'T12', name: 'レポート', state: 'unknown', minutes: 25, date: TODAY }
    expect(needText(n).what).toBe('「レポート」に 25分（12/3）')
    expect(needChoices(n).map((c) => c.answer)).toEqual(['added', 'resend', 'drop'])
  })
  it('名前が違う完了は「このやることに送る／完了をやめる」', () => {
    const n = { req_id: 'r1', action: 'task_complete', id: 'T3', name: 'ES', state: 'mismatch' }
    expect(needText(n).title).toBe('シートの名前が変わっていました')
    expect(needChoices(n).map((c) => c.label)).toEqual(['このやることに送る', '完了をやめる'])
  })
  it('問いの文', () => {
    expect(askText({ kind: 'today_min', name: 'レポート', today_min: 40 })).toContain('今日の分（40分）')
    expect(askText({ kind: 'urgent', name: 'ES' })).toContain('締切が今日か過ぎています')
  })
  it('完了の返事', () => {
    expect(completeText({ sent: true })).toBe('シートを完了にしました')
    expect(completeText({ already: true })).toBe('もう完了にしています')
    expect(completeText({ sent: false, error: 'busy' })).toContain('送信待ち')
    expect(completeText({ queued: true, sent: false })).toBe('完了にしました（シートへは裏で送ります）')
  })
})

describe('押したばかりの完了を重ねる（2026-12-04）', () => {
  const view = {
    state: 'ok',
    today_tasks: [{ id: 'T001', name: 'レポート', done: false }, { id: 'T002', name: 'ES', done: false, complete_refused: true }],
    tier2: [{ id: 'T003', name: '買い出し' }], tier3: [{ id: 'T004', name: 'メモ' }],
    pending: [{ id: 'T003', name: '買い出し' }],
  }
  it('押す前に読み始めた古い表示が届いても、今日やる分は「済み・送っています」のまま', () => {
    const v = withLocalDone(view, new Set(['T001']))
    expect(v.today_tasks[0]).toMatchObject({ id: 'T001', done: true, sending: true })
    expect(v.today_tasks[1].done).toBe(false)
    expect(todayTally(v)).toEqual({ done: 1, total: 2 })
  })
  it('2・3段目・スマホの保留からは外す（本体の表示と同じ）', () => {
    const v = withLocalDone(view, new Set(['T003', 'T004']))
    expect(v.tier2).toEqual([])
    expect(v.tier3).toEqual([])
    expect(v.pending).toEqual([])
  })
  it('押したものが無ければ、そのまま返す', () => {
    expect(withLocalDone(view, new Set())).toBe(view)
    expect(withLocalDone(null, new Set(['T001']))).toBe(null)
  })
})

describe('送信待ちの見張り（2026-12-04）', () => {
  it('送信待ちの完了がある間だけ速く読む（時間の行・メモの送信待ちだけでは速くしない）', () => {
    expect(hasSheetWaiting(null)).toBe(false)
    expect(hasSheetWaiting({ completes_pending: 0, outbox_count: 3 })).toBe(false)
    expect(hasSheetWaiting({ completes_pending: 1, outbox_count: 1 })).toBe(true)
    expect(hasSheetWaiting({ outbox_count: 2, today_tasks: [{ id: 'T001', sending: true }] })).toBe(false)
  })
  it('断られた行は知らせて見張りを終える。送れた行は知らせずに終える。送っている行は見張り続ける', () => {
    const view = {
      today_tasks: [{ id: 'T001', name: 'レポート', done: false, complete_refused: true },
                    { id: 'T002', name: 'ES', done: true, sending: false },
                    { id: 'T003', name: '読書', done: true, sending: true }],
      tier2: [{ id: 'T004', name: '買い出し', complete_refused: true }],
    }
    const r = newlyRefused(view, new Set(['T001', 'T002', 'T003', 'T004', 'T009']))
    expect(r.refused.map((t) => t.id)).toEqual(['T001', 'T004'])
    expect(r.finished.sort()).toEqual(['T001', 'T002', 'T004', 'T009'])
  })
})

describe('押した前後に届く表示の見分け（createViewGate）', () => {
  it('押す前に読み始めた表示は使わない', () => {
    const gate = createViewGate()
    const m = gate.begin()
    gate.pressed()
    expect(gate.accept(m)).toBe(null)
  })
  it('続けて2つ押したとき、1つ目の返事のあとの読み直しが捨てられても1つ目の重ねは外さない', () => {
    const gate = createViewGate()
    gate.pressed()                       // A を押した
    gate.answered('A')                   // A の返事
    const mA = gate.begin()              // A の後の読み直しを始めた
    gate.pressed()                       // B を押した → mA は捨てる
    expect(gate.accept(mA)).toBe(null)   // 外さない（A は「済み」のまま）
    gate.answered('B')
    const mB = gate.begin()
    expect([...gate.accept(mB)].sort()).toEqual(['A', 'B'])   // 受け取れた表示で両方外す
    expect(gate.accept(gate.begin()).size).toBe(0)
  })
})
