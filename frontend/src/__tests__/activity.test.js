import { describe, expect, it } from 'vitest'
import {
  accuracyText, elapsedText, eventText, falseText, foundText, matrixRows, stageActions, thresholdText,
} from '../lib/activity.js'
import { countsText } from '../lib/presence.js'

const LABELS = [
  { key: 'screen', name: '画面で勉強', study: true },
  { key: 'notes', name: 'ノート', study: true },
  { key: 'think', name: '考え事', study: true },
  { key: 'phone', name: 'スマホ', study: false },
  { key: 'recline', name: 'リクライニング', study: false },
]

describe('stageActions', () => {
  it('needs a baseline before 記録だけ', () => {
    expect(stageActions('eval', false)).toEqual([{ to: 'record', label: '記録だけにする', disabled: true }])
    expect(stageActions('eval', true)[0].disabled).toBe(false)
  })
  it('asks before 本番 and before going back from 本番', () => {
    const rec = stageActions('record', true)
    expect(rec.map((a) => a.to)).toEqual(['on', 'eval'])
    expect(rec[0].confirm).toMatch('本番')
    expect(stageActions('on', true)).toEqual([expect.objectContaining({ to: 'record', confirm: expect.stringContaining('明日') })])
  })
})

describe('matrixRows', () => {
  it('marks study false positives and hits', () => {
    const rows = matrixRows({
      labels: LABELS,
      matrix: {
        screen: { study: 8, phone: 0, recline: 0 }, notes: { study: 3, phone: 1, recline: 0 },
        think: { study: 2, phone: 0, recline: 0 }, phone: { study: 1, phone: 2, recline: 0 },
        recline: { study: 0, phone: 0, recline: 4 },
      },
    })
    expect(rows[0].total).toBe(8)
    expect(rows[1].cells.find((c) => c.key === 'phone').bad).toBe(true)
    expect(rows[3].cells.find((c) => c.key === 'phone').hit).toBe(true)
    expect(rows[3].cells.find((c) => c.key === 'study').bad).toBe(false)
  })
  it('handles an empty report', () => {
    expect(matrixRows(null)).toEqual([])
  })
})

describe('texts', () => {
  it('falseText / foundText', () => {
    expect(falseText(null)).toMatch('まだ')
    expect(falseText({ study_minutes: 15, study_false: 0, study_false_rate: 0 })).toBe('勉強のラベル 15分のうち「勉強ではない」とした分：0分（0%）')
    expect(foundText({ phone_minutes: 3, phone_found: 2, recline_minutes: 0 })).toBe('スマホ：3分のうち 2分を判定・リクライニング：記録なし')
  })
  it('accuracyText', () => {
    expect(accuracyText({})).toBe('まだ判定がありません')
    expect(accuracyText({ record: { events: 4, yes: 3, no: 1, unanswered: 0, rate: 0.75 } }))
      .toBe('判定 4回：はい 3・いいえ 1・未回答 0（当たった割合 75%）')
  })
  it('thresholdText shows disabled kinds', () => {
    expect(thresholdText({ phone_score: null, pitch_down: null, face_ratio: null, shoulder_ratio: null }))
      .toBe('スマホ：判定しない／リクライニング：判定しない')
    expect(thresholdText({ phone_score: 0.7, pitch_down: 0.15, face_ratio: 0.8, shoulder_ratio: 0.85, pitch_up: 0.1, drop_delta: null }))
      .toBe('スマホ：確からしさ 0.70 以上・下向き 0.15 以上・操作なし／リクライニング：顔の大きさ 80% 以下・肩幅 85% 以下・上向き 0.10 以上')
  })
  it('elapsedText / eventText', () => {
    expect(elapsedText(192)).toBe('3分12秒')
    expect(elapsedText(5)).toBe('5秒')
    expect(eventText({ date: '2026-11-11', start: '10:01', end: '10:03', kind: 'recline', minutes: 3, stage: 'on', answer: '' }))
      .toBe('11-11 10:01〜10:03 リクライニング（3分・本番・未回答）')
  })
  it('countsText includes 勉強ではない minutes', () => {
    expect(countsText({ P: 5, X: 2 })).toBe('席にいた 5分・勉強ではない 2分')
  })
})
