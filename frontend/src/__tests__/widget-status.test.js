// 小窓・スマホ・アプリの計測の状態のそろえ方（lib/widgetStatus.js の純粋な関数）
import { describe, expect, it } from 'vitest'
import { elapsedSec, stopNotice, stoppedView, widgetEvent } from '../lib/widgetStatus.js'

describe('widgetEvent', () => {
  it('計測中 → 止まった（アプリ・小窓・スマホのどこで止めても）で知らせる', () => {
    expect(widgetEvent({ running: true, rev: 1 }, { running: false, stopping: true, rev: 1 })).toBe(true)
  })
  it('記録の番号が変わったら知らせる（止めたあとに小窓が記録を書いた）', () => {
    expect(widgetEvent({ running: false, rev: 1 }, { running: false, rev: 2 })).toBe(true)
  })
  it('変わらなければ知らせない・最初の読み込みでは知らせない・古い本体（rev なし）でも落ちない', () => {
    expect(widgetEvent({ running: true, rev: 3 }, { running: true, rev: 3 })).toBe(false)
    expect(widgetEvent(null, { running: false, rev: 3 })).toBe(false)
    expect(widgetEvent({ running: false }, { running: false })).toBe(false)
  })
})

describe('止めた直後の経過', () => {
  it('本体が running=false（stopping）を返したら経過は 0 で止まる', () => {
    expect(elapsedSec({ running: false, stopping: true, started_at: null }, Date.now())).toBe(0)
  })
})

describe('アプリから止めた直後（2026-11-09）', () => {
  const running = { alive: true, running: true, task: '勉強', started_at: 1000, elapsed_sec: 60, source: 'widget', rev: 1 }
  it('本体の返事を待たずに止まった表示にする（経過は 0）', () => {
    const v = stoppedView(running)
    expect(v.running).toBe(false)
    expect(v.stopping).toBe(true)
    expect(elapsedSec(v, 2_000_000)).toBe(0)
    expect(widgetEvent(running, v)).toBe(true)
  })
  it('iPhone のタイマー・止まっている状態はそのまま', () => {
    const phone = { ...running, source: 'phone' }
    expect(stoppedView(phone)).toBe(phone)
    expect(stoppedView(null)).toBe(null)
  })
  it('止めた場所に「開始」をすぐ出さない：止めましたを holdMs の間出す', () => {
    const last = { task: '勉強', at: 10_000 }
    expect(stopNotice(last, { running: false }, 10_500, 60_000)).toEqual({ task: '勉強', awaiting: false })
    expect(stopNotice(last, { running: false }, 80_000, 60_000)).toBe(null)
    expect(stopNotice(null, { running: false }, 10_500, 60_000)).toBe(null)
  })
  it('小窓で何をやったか選んでいる間は「小窓で記録を選んでください」（小窓で止めたときも）', () => {
    expect(stopNotice(null, { running: false, awaiting: true }, 0, 3000)).toEqual({ task: '', awaiting: true })
    expect(stopNotice({ task: '勉強', at: 0 }, { running: false, awaiting: true }, 99_999, 3000)).toEqual({ task: '勉強', awaiting: true })
  })
  it('新しい計測が始まっていれば出さない', () => {
    expect(stopNotice({ task: '勉強', at: 10_000 }, running, 10_500, 60_000)).toBe(null)
  })
})
