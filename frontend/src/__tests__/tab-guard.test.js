import { describe, expect, it } from 'vitest'
import { initialState, isLocalHost, newerClaim, pingBody, readClaim, step } from '../lib/tabGuard.js'

// 出来事を順に流して、最後の状態と、それぞれのやることを返す
function play(events, state = initialState()) {
  const actions = []
  for (const ev of events) {
    const r = step(state, ev)
    state = r.state
    actions.push(r.actions)
  }
  return { state, actions }
}

const claimMsg = (at, id = 'x') => ({ type: 'message', data: { t: 'takeover', boot: at, at, id } })

describe('開いたとき', () => {
  it('見えている状態で開いたタブはすぐ使う側になり、名乗る', () => {
    const { state, actions } = play([{ type: 'start', visible: true, now: 100, id: 'a' }])
    expect(state.mode).toBe('active')
    expect(state.claim).toEqual({ at: 100, id: 'a' })
    expect(actions[0]).toEqual(['claim', 'mount'])
  })

  it('裏で開いたタブは奪わない：使っているタブが答えたら待機', () => {
    const { state, actions } = play([
      { type: 'start', visible: false, now: 100, id: 'b' },
      { type: 'message', data: { t: 'here' } },
      { type: 'ask-timeout', now: 600 },
    ])
    expect(actions[0]).toEqual(['ask'])
    expect(actions[1]).toEqual(['standby'])
    expect(actions[2]).toEqual([])          // 待機に回ったあとは時間切れでも名乗らない
    expect(state.mode).toBe('standby')
  })

  it('裏で開いたタブも、使っているタブが無ければ時間切れで使う側になる（ブラウザが前回のタブを復元したとき）', () => {
    const { state, actions } = play([
      { type: 'start', visible: false, now: 100, id: 'b' },
      { type: 'ask-timeout', now: 600 },
    ])
    expect(actions[1]).toEqual(['claim', 'mount'])
    expect(state.claim).toEqual({ at: 600, id: 'b' })
  })
})

describe('2枚のタブ', () => {
  it('新しく名乗られたら、使っていたタブは待機に回る', () => {
    const { state, actions } = play([
      { type: 'start', visible: true, now: 100, id: 'a' },
      claimMsg(200, 'b'),
    ])
    expect(actions[1]).toEqual(['standby'])
    expect(state.mode).toBe('standby')
  })

  it('自分より古い名乗りには、名乗り直して相手に待機してもらう（奪い返されない）', () => {
    const { state, actions } = play([
      { type: 'start', visible: true, now: 200, id: 'a' },
      claimMsg(100, 'b'),
    ])
    expect(actions[1]).toEqual(['claim'])
    expect(state.mode).toBe('active')
  })

  it('前の版のタブの名乗り（boot だけ）も読む', () => {
    expect(readClaim({ t: 'takeover', boot: 5 })).toEqual({ at: 5, id: '' })
    expect(readClaim('alive')).toBeNull()
    expect(readClaim({ t: 'takeover' })).toBeNull()
  })

  it('同じ時刻に名乗ったら id で決まり、必ず片方だけが残る', () => {
    const a = { at: 100, id: 'a' }
    const b = { at: 100, id: 'b' }
    expect(newerClaim(a, b)).not.toBe(newerClaim(b, a))
    const ta = play([{ type: 'start', visible: true, now: 100, id: 'a' }, claimMsg(100, 'b')]).state
    const tb = play([{ type: 'start', visible: true, now: 100, id: 'b' }, claimMsg(100, 'a')]).state
    expect([ta.mode, tb.mode].sort()).toEqual(['active', 'standby'])
  })

  it('使っているタブだけが「使っている」と答える', () => {
    const active = play([{ type: 'start', visible: true, now: 1, id: 'a' }]).state
    expect(step(active, { type: 'message', data: { t: 'who' } }).actions).toEqual(['here'])
    const standby = play([{ type: 'start', visible: true, now: 1, id: 'a' }, claimMsg(2)]).state
    expect(step(standby, { type: 'message', data: { t: 'who' } }).actions).toEqual([])
  })
})

describe('待機中のタブに戻ったとき', () => {
  const standby = play([{ type: 'start', visible: true, now: 1, id: 'a' }, claimMsg(2)]).state

  it('見えるようになった・クリックしたら読み直す（1回だけ）', () => {
    const r1 = step(standby, { type: 'return', visible: true })
    expect(r1.actions).toEqual(['reload'])
    expect(step(r1.state, { type: 'return', visible: true }).actions).toEqual([])
  })

  it('裏に回っただけでは何もしない（背景のタブは奪わない＝ちらつかない）', () => {
    expect(step(standby, { type: 'return', visible: false }).actions).toEqual([])
  })

  it('使っているタブは、戻っても読み直さない', () => {
    const active = play([{ type: 'start', visible: true, now: 1, id: 'a' }]).state
    expect(step(active, { type: 'return', visible: true }).actions).toEqual([])
  })
})

describe('起動役の「最新にして」（本体の返事の refresh）', () => {
  const start = { type: 'start', visible: true, now: 1, id: 'a' }

  it('裏にあるタブは、次に戻ったときに読み直す', () => {
    const { state } = play([start, { type: 'ping', refresh: 0, visible: true }, { type: 'ping', refresh: 1, visible: false }])
    expect(state.reloadPending).toBe(true)
    expect(step(state, { type: 'return', visible: false }).actions).toEqual([])
    expect(step(state, { type: 'return', visible: true }).actions).toEqual(['reload'])
  })

  it('見ている最中のタブは読み直さない（入力中のものを消さない）', () => {
    const { state } = play([start, { type: 'ping', refresh: 0, visible: true }, { type: 'ping', refresh: 1, visible: true }])
    expect(state.reloadPending).toBe(false)
    expect(step(state, { type: 'return', visible: true }).actions).toEqual([])
  })

  it('最初の返事は基準にするだけ（開いたばかりのタブは読み直さない）', () => {
    const { state } = play([start, { type: 'ping', refresh: 7, visible: false }])
    expect(state.reloadPending).toBe(false)
  })
})

describe('isLocalHost', () => {
  it('PC のブラウザだけ本体へ知らせる', () => {
    expect(isLocalHost('localhost')).toBe(true)
    expect(isLocalHost('127.0.0.1')).toBe(true)
    expect(isLocalHost('my-pc.tail1234.ts.net')).toBe(false)
  })
})

describe('pingBody（本体への知らせに画面の番号を付ける。2026-12-04）', () => {
  it('番号を数にして送る。無い・おかしいときは null', () => {
    expect(pingBody('5173')).toEqual({ port: 5173 })
    expect(pingBody('5174')).toEqual({ port: 5174 })
    expect(pingBody('')).toEqual({ port: null })
    expect(pingBody('abc')).toEqual({ port: null })
    expect(pingBody('70000')).toEqual({ port: null })
  })
})
