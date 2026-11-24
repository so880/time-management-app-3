// 習慣の段階（完了／着手／まだ）の表示：着手（level min）は完了に数えない。解除の条件は本体の done のまま
import { describe, expect, it } from 'vitest'
import { habitLevel, habitStartedText, isHabitFull } from '../lib/habitLevel.js'
import { condModel, gateProgress } from '../screens/home/unlockConds.js'

const full = { id: 1, title: '就活', checked: true, level: 'full', done: true, need_minutes: 25, done_minutes: 30 }
const minOk = { id: 2, title: 'AI面接', checked: true, level: 'min', done: false, need_minutes: 30, done_minutes: 12 }
const minForced = { id: 3, title: '英語', checked: true, level: 'min', done: false, need_minutes: 30 }
const open = { id: 4, title: '読書', checked: false, level: '', done: false, need_minutes: 25, done_minutes: 0 }

describe('habitLevel', () => {
  it('full / min / open を分ける（古い形：done だけの行は完了）', () => {
    expect(habitLevel(full)).toBe('full')
    expect(habitLevel(minOk)).toBe('min')
    expect(habitLevel(minForced)).toBe('min')
    expect(habitLevel(open)).toBe('open')
    expect(habitLevel({ done: true })).toBe('full')
    expect(habitLevel(null)).toBe('open')
    expect(isHabitFull(minOk)).toBe(false)
  })
  it('着手の説明：今日の合計と、完了までの残り（今日の合計で完了）', () => {
    expect(habitStartedText(minOk)).toBe('着手・今日 12分（今日あと18分の計測で完了）')
    expect(habitStartedText({ ...minForced, done_minutes: undefined })).toBe('着手（今日の計測の合計30分で完了）')
  })
})

describe('gateProgress と着手', () => {
  const gate = { required: [], habits: [full, minOk, open], remaining: ['AI面接', '読書'], tasks_done: false }
  it('完了の数は full だけ・着手は started・解除の条件として満たした数は gateOk（本体の done＝full だけ）', () => {
    const p = gateProgress(gate)
    expect(p.habits).toMatchObject({ done: 1, started: 1, gateOk: 1, total: 3 })
    expect(p.left).toBe(2)
    const m = condModel({ gate, todayMin: 0, target: 180, nowMin: 600 })
    expect(m).toMatchObject({ hDone: 1, hStarted: 1, hGateOk: 1 })
  })
})
