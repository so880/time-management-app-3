// lib/format.js・lib/schedule.js の純粋な関数。日付はすべて現地時刻の Date（new Date(年, 月-1, 日)）で作るので、
// テストを動かす PC のタイムゾーンに左右されない
import { describe, expect, it } from 'vitest'
import {
  addDays, dayDiff, daysBetween, fmtClock, fmtHM, fmtMD, fmtMDJa, fmtMinJa, fmtMS, hmOf, hmToMin, parseYmd,
  relDayLabel, weekdayIdx, weekdayJa, ym, ymd,
} from '../lib/format.js'
import { inRangeAt, isPastAt, isPlan, isRecord, itemSpans, normalizeDayItems, toSpans, todayIntervalsMs } from '../lib/schedule.js'

describe('lib/format', () => {
  it('ymd・ym は現地時刻の日付', () => {
    const d = new Date(2026, 10, 8, 0, 30)   // 11/8 0:30（UTC ではまだ 11/7 の地域もある）
    expect(ymd(d)).toBe('2026-11-08')
    expect(ym(d)).toBe('2026-11')
  })
  it('parseYmd は 0:00 の Date', () => {
    const d = parseYmd('2026-02-28')
    expect([d.getFullYear(), d.getMonth(), d.getDate(), d.getHours()]).toEqual([2026, 1, 28, 0])
  })
  it('addDays は月・年をまたぐ', () => {
    expect(ymd(addDays(new Date(2026, 11, 31), 1))).toBe('2027-01-01')
    expect(ymd(addDays(new Date(2026, 2, 1), -1))).toBe('2026-02-28')
  })
  it('hmToMin は時刻でない値に null', () => {
    expect(hmToMin('07:05')).toBe(425)
    expect(hmToMin('7:5')).toBe(425)
    expect(hmToMin('23:59:30')).toBe(1439)
    expect(hmToMin('')).toBeNull()
    expect(hmToMin('〜')).toBeNull()
    expect(hmToMin('終日')).toBeNull()
    expect(hmToMin(null)).toBeNull()
    expect(hmToMin('00:00')).toBe(0)
  })
  it('fmtHM・hmOf', () => {
    expect(fmtHM(425)).toBe('07:05')
    expect(hmOf(new Date(2026, 10, 8, 9, 3))).toBe('09:03')
  })
  it('fmtClock は 1 時間以上で H:MM:SS', () => {
    expect(fmtClock(59)).toBe('00:59')
    expect(fmtClock(3600)).toBe('1:00:00')
    expect(fmtClock(-5)).toBe('00:00')
    expect(fmtMS(3725)).toBe('62:05')
  })
  it('曜日は月曜始まり（月=0 … 日=6）', () => {
    expect(weekdayIdx(new Date(2026, 10, 9))).toBe(0)   // 月
    expect(weekdayIdx(new Date(2026, 10, 8))).toBe(6)   // 日
    expect(weekdayJa(new Date(2026, 10, 8))).toBe('日')
  })
  it('日数の差と表示', () => {
    expect(dayDiff('2026-11-01', '2026-11-08')).toBe(7)
    expect(daysBetween('2026-11-08', '2026-11-10')).toBe(2)
    expect(daysBetween(new Date(2026, 10, 8, 23, 59), '2026-11-07')).toBe(-1)
    expect([0, 1, -1, 3, -2].map(relDayLabel)).toEqual(['今日', '明日', '昨日', '3日後', '2日前'])
  })
  it('月日・分の表示', () => {
    expect(fmtMD('2026-11-08')).toBe('11/8')
    expect(fmtMD('2026-11-08', true)).toBe('11/08')
    expect(fmtMDJa('2026-01-05')).toBe('1月5日')
    expect(fmtMinJa(90)).toBe('1時間30分')
    expect(fmtMinJa(120)).toBe('2時間')
    expect(fmtMinJa(45)).toBe('45分')
  })
})

describe('lib/schedule', () => {
  it('toSpans：日をまたぐ時間帯は 2 つに分ける', () => {
    expect(toSpans(60, 120)).toEqual([[60, 120]])
    expect(toSpans(1380, 60)).toEqual([[1380, 1440], [0, 60]])
    expect(toSpans(60, 60)).toEqual([])
    expect(toSpans(null, 60)).toEqual([])
    expect(toSpans(-1, 60)).toEqual([])
  })
  it('itemSpans：終日・時刻なしは空', () => {
    expect(itemSpans({ start: '23:00', end: '01:30' })).toEqual([[1380, 1440], [0, 90]])
    expect(itemSpans({ start: '', end: '終日' })).toEqual([])
    expect(itemSpans({ start: '10:00', end: '終日' })).toEqual([])
  })
  it('inRangeAt・isPastAt（日をまたぐ時間帯）', () => {
    const night = { start: '23:00', end: '02:00' }
    expect(inRangeAt('23:30', night)).toBe(true)
    expect(inRangeAt('01:59', night)).toBe(true)
    expect(inRangeAt('02:00', night)).toBe(false)
    expect(inRangeAt('12:00', night)).toBe(false)
    expect(isPastAt('03:00', night)).toBe(false)   // 日をまたぐものは過ぎていない扱い
    expect(isPastAt('12:00', { start: '09:00', end: '10:00' })).toBe(true)
    expect(isPastAt('09:30', { start: '09:00', end: '10:00' })).toBe(false)
  })
  it('normalizeDayItems：種類を付けて時刻順に 1 本へ', () => {
    const items = normalizeDayItems({
      schedule: [{ id: 1, start: '09:00', end: '10:30', title: '講義' }],
      events: [{ id: 2, start: '08:00', end: '08:30', title: '朝会' }],
      google: [{ id: 'x', allday: true, title: '祝日' }],
      sheet: [{ id: 'E1', kind: 'event', start: '13:00', end: '14:00', title: '作業', category: '私用', allday: false },
              { id: 'T2', kind: 'due', start: '17:00', end: '', title: 'ES', category: '就活', allday: false }],
      entries: [{ id: 3, start: '07:00', end: '07:30', title: '散歩' }],
      study: [{ start: '11:00', end: '11:25', title: '英単語' }],
    })
    expect(items.map((i) => i.kind)).toEqual(['google', 'entry', 'event', 'schedule', 'study', 'sheet', 'sheet'])
    const g = items[0]
    expect([g.start, g.end, g.id]).toEqual(['', '終日', 'gx'])
    expect(items[5]).toMatchObject({ id: 'shE1', sheetKind: 'event', category: '私用', label: 'シート', end: '14:00' })
    // シートの締切は時刻があっても時間帯ではない（予定の時間・空き時間に入れない）
    expect(items[6]).toMatchObject({ id: 'shT2d', sheetKind: 'due', category: '締切', label: 'シート・締切', start: '17:00', end: '' })
    expect(isPlan(items[6])).toBe(false)
    expect(isPlan(items[5])).toBe(true)
    expect(items[4].id).toBe('s0')
    expect(isRecord(items[1])).toBe(true)
    expect(isPlan(items[2])).toBe(true)
    expect(isPlan(items[0])).toBe(false)
    expect(normalizeDayItems(null)).toEqual([])
  })
  it('todayIntervalsMs：今日の曜日の時間帯だけ。壊れた行は無視', () => {
    const settings = { daily_routine: [[{ start: '09:00', end: '12:00' }, { start: 'x', end: '13:00' }], [], [], [], [], [], []] }
    const mon = new Date(2026, 10, 9, 15, 0)   // 月曜
    const out = todayIntervalsMs(settings, mon)
    expect(out).toHaveLength(1)
    expect(out[0]).toEqual([new Date(2026, 10, 9, 9, 0).getTime(), new Date(2026, 10, 9, 12, 0).getTime()])
    expect(todayIntervalsMs(settings, new Date(2026, 10, 10))).toEqual([])
    expect(todayIntervalsMs({}, mon)).toEqual([])
  })
})
