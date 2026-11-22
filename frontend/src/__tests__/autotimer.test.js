import { describe, expect, it } from 'vitest'
import { answerChoices, answerText, pendingNote, pendingTitle, recentText } from '../lib/autotimer.js'

const P = { id: 'auto-1', start_hm: '10:05', end_hm: '10:47', minutes: 42, reason_label: 'スマホを見ていた', credited_estimate: 40 }

describe('自動のタイマーの保留の表示', () => {
  it('時刻と分数', () => {
    expect(pendingTitle(P)).toBe('10:05〜10:47・42分')
    expect(pendingTitle(null)).toBe('')
  })
  it('止めた理由と数える分', () => {
    expect(pendingNote(P)).toBe('止めた理由：スマホを見ていた・数えるのは席にいた 40分')
    expect(pendingNote({ ...P, reason_label: '', credited_estimate: undefined })).toBe('')
  })
})

describe('答えの選択肢', () => {
  it('勉強・今日の習慣（それぞれ）・勉強ではなかった の順', () => {
    const c = answerChoices(['SPI', '  ', 'TOEIC'])
    expect(c.map((x) => x.label)).toEqual(['勉強', 'SPI', 'TOEIC', '勉強ではなかった'])
    expect(c[1]).toEqual({ key: 'habit:SPI', label: 'SPI', choice: 'habit', habit: 'SPI' })
    expect(answerChoices(undefined).map((x) => x.choice)).toEqual(['study', 'no'])
  })
  it('答えたあとの知らせ', () => {
    expect(answerText('study', '', { credited_minutes: 40 })).toBe('「勉強」として 40分を数えました')
    expect(answerText('habit', 'SPI', { credited_minutes: 0 })).toBe('「SPI」：席にいた分が無いので、数えませんでした')
    expect(answerText('no', '', {})).toBe('勉強ではなかった分として、数えませんでした')
  })
  it('最近の答え', () => {
    expect(recentText({ ...P, status: 'habit', habit: 'SPI', credited: 38 })).toBe('10:05〜10:47 SPI（38分）')
    expect(recentText({ ...P, status: 'expired' })).toBe('10:05〜10:47 答えなかった（数えません）')
    expect(recentText({ ...P, status: 'no' })).toBe('10:05〜10:47 勉強ではなかった')
  })
})
