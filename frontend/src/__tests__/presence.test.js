import { describe, expect, it } from 'vitest'
import { calibNextText, countsText, faceBoxes, guideBox, habitCountText, minutesLeft, statusTone } from '../lib/presence.js'
import { fmtMSShort } from '../lib/format.js'

describe('faceBoxes', () => {
  it('converts ratios to percent and mirrors horizontally', () => {
    const [b] = faceBoxes([{ x: 0.1, y: 0.2, w: 0.3, h: 0.4, score: 0.9 }], 0.6)
    expect(b.left).toBeCloseTo(60)
    expect(b.top).toBeCloseTo(20)
    expect(b.width).toBeCloseTo(30)
    expect(b.ok).toBe(true)
    expect(b.cutTop).toBe(false)
  })
  it('keeps position when not mirrored, flags weak and cut-off faces', () => {
    const [b] = faceBoxes([{ x: 0.1, y: 0, w: 0.3, h: 0.2, score: 0.4 }], 0.6, false)
    expect(b.left).toBeCloseTo(10)
    expect(b.ok).toBe(false)
    expect(b.cutTop).toBe(true)
  })
  it('clamps out-of-range values and handles empty input', () => {
    expect(faceBoxes(null, 0.6)).toEqual([])
    const [b] = faceBoxes([{ x: -0.2, y: 1.4, w: 2, h: 0.1, score: 1 }], 0.6, false)
    expect(b.left).toBe(0)
    expect(b.top).toBe(100)
    expect(b.width).toBe(100)
  })
})

describe('guideBox', () => {
  it('mirrors the guide', () => {
    expect(guideBox({ x: 0.3, y: 0.1, w: 0.4, h: 0.6 })).toEqual({ left: 30, top: 10, width: 40, height: 60 })
    expect(guideBox({ x: 0.1, y: 0.1, w: 0.2, h: 0.5 }).left).toBeCloseTo(70)
    expect(guideBox(null)).toBeNull()
  })
})

describe('texts', () => {
  it('statusTone maps codes to meaning colors', () => {
    expect(statusTone('ok')).toBe('ok')
    expect(statusTone('dark')).toBe('bad')
    expect(statusTone('unavailable')).toBe('bad')
    expect(statusTone('no_face')).toBe('warn')
    expect(statusTone('starting')).toBe('')
  })
  it('countsText skips zero kinds', () => {
    expect(countsText({ P: 20, A: 3, D: 0, N: 2, L: 0 })).toBe('席にいた 20分・いなかった 3分・カメラが使えない 2分')
    expect(countsText({})).toBe('まだ記録がありません')
  })
  it('habitCountText explains how each habit is counted', () => {
    expect(habitCountText({ record_only: true })).toContain('記録だけ')
    expect(habitCountText({ timer_only: true, measured_minutes: 12, need_minutes: 20 })).toBe('タイマーだけで数える：12／20分')
    expect(habitCountText({ counted_minutes: 25, measured_minutes: 40, need_minutes: 60 }))
      .toBe('席にいた時間 25／60分（計測 40分）・今日あと35分（席にいた時間）')
    expect(habitCountText({ counted_minutes: 60, measured_minutes: 60, need_minutes: 60 })).toBe('席にいた時間 60／60分（計測 60分）')
  })
  it('minutesLeft and fmtMSShort', () => {
    expect(minutesLeft(30, 12)).toBe(18)
    expect(minutesLeft(30, 40)).toBe(0)
    expect(minutesLeft(null, 1)).toBeNull()
    expect(fmtMSShort(125)).toBe('2:05')
    expect(fmtMSShort(-3)).toBe('0:00')
  })
})

describe('calibNextText', () => {
  const phases = [{ name: 'sit', guide: '座る案内' }, { name: 'leave', guide: '席を離れてください' }]
  it('names the next phase and what to do', () => {
    expect(calibNextText(phases, 0, { leave: '席を離れる' })).toBe('次：席を離れる（席を離れてください）')
  })
  it('tells to come back after the last phase', () => {
    expect(calibNextText(phases, 1)).toBe('次：終わり（カバーを開けて、席に戻る）')
    expect(calibNextText(null, 0)).toBe('次：終わり（カバーを開けて、席に戻る）')
  })
})
