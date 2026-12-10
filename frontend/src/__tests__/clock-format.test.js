// 秒を時計の形にする4つの関数の違い（分のゼロ埋め・時間の桁・空や文字の値の扱い）を固定する
import { describe, expect, it } from 'vitest'
import { fmtClock, fmtClockShort, fmtMS, fmtMSShort } from '../lib/format.js'

describe('秒 → 時計の形', () => {
  it('fmtClock：1 時間未満は MM:SS（分をゼロ埋め）、以上は H:MM:SS', () => {
    expect(fmtClock(0)).toBe('00:00')
    expect(fmtClock(59.9)).toBe('00:59')
    expect(fmtClock(3599)).toBe('59:59')
    expect(fmtClock(3661)).toBe('1:01:01')
    expect(fmtClock(36005)).toBe('10:00:05')
    expect(fmtClock(-5)).toBe('00:00')
    expect(fmtClock(NaN)).toBe('NaN:NaN')
  })
  it('fmtMS：時間の桁なしの MM:SS（60 分を超えても分のまま）', () => {
    expect(fmtMS(0)).toBe('00:00')
    expect(fmtMS(5)).toBe('00:05')
    expect(fmtMS(3725)).toBe('62:05')
    expect(fmtMS(36000)).toBe('600:00')
    expect(fmtMS(-1)).toBe('00:00')
  })
  it('fmtClockShort：1 時間未満は M:SS（分をゼロ埋めしない）、以上は H:MM:SS。空は 0', () => {
    expect(fmtClockShort(0)).toBe('0:00')
    expect(fmtClockShort(59)).toBe('0:59')
    expect(fmtClockShort(725)).toBe('12:05')
    expect(fmtClockShort(3725)).toBe('1:02:05')
    expect(fmtClockShort(undefined)).toBe('0:00')
    expect(fmtClockShort(null)).toBe('0:00')
    expect(fmtClockShort(-3)).toBe('0:00')
  })
  it('fmtMSShort：時間の桁なしの M:SS（分をゼロ埋めしない）。空・数にならない値は 0、数字の文字は数に', () => {
    expect(fmtMSShort(0)).toBe('0:00')
    expect(fmtMSShort(125)).toBe('2:05')
    expect(fmtMSShort(3725)).toBe('62:05')
    expect(fmtMSShort('125')).toBe('2:05')
    expect(fmtMSShort(undefined)).toBe('0:00')
    expect(fmtMSShort('x')).toBe('0:00')
    expect(fmtMSShort(-3)).toBe('0:00')
  })
})
