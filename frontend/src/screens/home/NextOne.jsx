// ホームの「次の1つ」（ルーレットを1行のスロットに縮めたもの。2026-12-07 依頼者の決定 1・4）
// - 回す：本体が段（今日の必須 → 締め切りが近いもの → 今週 → 先のもの → 締め切りなし）から重みつきで1つ選ぶ
//   （POST /api/roulette/roll。決まりは backend/app/logic.py roulette_candidates。画面は並べて見せるだけ）
// - スロットが回って止まり、ばねで弾む。始める＝集中モード（シートの行なら sheet_task_id で記録をそのやることに結び付ける）
// - 気分転換の側は今までどおり（勉強のみの回は出さない）。自分で選ぶ（DirSheets のシート）も今までどおり
// - 「動きを減らす」設定では回らずにすぐ止まる（motion.js の play）
import { useLayoutEffect, useRef, useState } from 'react'
import { faceOf, stageNote } from '../../lib/nextOne.js'
import { focusBlockedReason } from '../../lib/timerLive.js'
import { play } from './motion.js'
import { IconDice, IconPlay } from './icons.jsx'

const FACE_H = 64
const SPIN_FACES = 14
const SPIN_MS = 1700
const SPIN_EASE = 'cubic-bezier(0.15, 0.8, 0.25, 1.12)'

function Face({ f }) {
  if (!f) return null
  return (
    <div className="h2-face">
      <span className="h2-face-t">{f.title}</span>
      {f.tag && <span className={'h2-tg' + (f.tone ? ' ' + f.tone : '')}>{f.tag}</span>}
      {f.mm && <span className="h2-mm">{f.mm}</span>}
    </div>
  )
}

export default function NextOne({ home, origins }) {
  const { roulette, timer, state } = home
  const { busy, ro, roll, pool, choices, startChoice } = roulette
  const openPick = roulette.pick.openPick
  // 小窓の手のタイマーの計測中は集中モードを始めない（同じ時間を二重に数えない。本体も 409。lib/timerLive.js）
  const blocked = focusBlockedReason(timer)
  const items = pool?.items ?? []
  const study = ro ? ro['勉強'] : ''
  const found = items.find((x) => x.title === study)
  const resultFace = ro ? faceOf(found ?? { title: study, kind: study.startsWith('（') ? 'empty' : '' }) : null
  const startable = !!study && !study.startsWith('（')
  const refresh = choices.find((c) => c.cat === '気分転換' && c.task && !c.task.startsWith('（'))
  const studyOnly = !!(ro && state.force_study_only && !state.last_was_refresh)
  const warn = [blocked && `小窓で「${timer.liveTask || 'タスク未選択'}」を計測中のため始められません`, studyOnly && '今回は勉強のみです']
    .filter(Boolean).join('・')
  const warnFull = [blocked, studyOnly && '今回は勉強のみです'].filter(Boolean).join('　')

  // 回している間：ほかの候補を並べたリールを下から上へ流し、結果で止める
  const [spin, setSpin] = useState(null)   // { faces, key } 回している間だけ
  const [landKey, setLandKey] = useState(0)
  const [waiting, setWaiting] = useState(false)
  const reelRef = useRef(null)
  const slotRef = useRef(null)
  // 回すのが成功したときだけリールを回す（失敗したときは前の結果のまま。roll がトーストで知らせる）
  const [spinReq, setSpinReq] = useState(0)
  const [seenReq, setSeenReq] = useState(0)
  const onRoll = async () => {
    if (busy) return
    setWaiting(true)
    const r = await roll()
    setWaiting(false)
    if (r?.ok) setSpinReq(Date.now())
  }
  // 成功の知らせが来たら（新しい結果がそろった描画で）結果で止まるリールを作る
  if (spinReq !== seenReq) {
    setSeenReq(spinReq)
    if (ro && resultFace) {
      const others = items.length ? items.map(faceOf) : [resultFace]
      const faces = []
      for (let k = 0; k < SPIN_FACES; k++) faces.push(others[k % others.length])
      faces.push(resultFace)
      setSpin({ faces, key: spinReq })
    }
  }
  useLayoutEffect(() => {
    if (!spin || !reelRef.current) return undefined
    const end = -(spin.faces.length - 1) * FACE_H
    const a = play(reelRef.current, [{ transform: 'translateY(0)' }, { transform: `translateY(${end}px)` }],
      { duration: SPIN_MS, easing: SPIN_EASE, fill: 'forwards' })
    let alive = true
    const done = () => { if (alive) { setSpin(null); setLandKey((k) => k + 1) } }
    if (a) a.finished.then(done, done)
    else done()
    return () => { alive = false }
  }, [spin])
  // 止まったらスロットがばねで弾む（CSS の .landed。動きを減らす設定では弾まない）
  useLayoutEffect(() => {
    const el = slotRef.current
    if (!landKey || !el) return
    el.classList.remove('landed')
    void el.offsetWidth
    el.classList.add('landed')
  }, [landKey])

  return (
    <section className="h2-card h2-next" aria-label="次の1つ">
      <div className="h2-next-top">
        <h3>次の1つ</h3>
        <span className="h2-next-note">{stageNote(pool)}</span>
      </div>
      <div ref={slotRef} className="h2-slot" aria-live="polite" data-ux-auto="">
        {spin ? (
          <div ref={reelRef} className="h2-reel" key={spin.key}>
            {spin.faces.map((f, k) => <Face key={k} f={f} />)}
          </div>
        ) : resultFace ? <Face f={resultFace} />
          : <div className="h2-face is-hint">{waiting ? '回しています…' : '回すと、次にやる1つが出ます'}</div>}
      </div>
      <div className="h2-acts">
        {ro ? (
          <>
            <button type="button" className="h2-pill solid hd-press" data-ux="home.next-start" disabled={busy || !!spin || !startable || !!blocked}
                    onClick={() => startChoice(choices.find((c) => c.cat === '勉強'))}><IconPlay />始める</button>
            <button ref={origins.roll} type="button" className="h2-pill hd-press" data-ux="home.next-reroll" disabled={busy || !!spin}
                    onClick={onRoll}>↻ 回し直す</button>
          </>
        ) : (
          <button ref={origins.roll} type="button" className="h2-pill solid hd-press" data-ux="home.roulette-roll" disabled={busy}
                  onClick={onRoll}><IconDice />{waiting ? '回しています…' : '回す'}</button>
        )}
        {ro && refresh && !spin && (
          <button type="button" className="h2-alt hd-press" data-ux="home.next-refresh" disabled={busy || !!blocked}
                  onClick={() => startChoice(refresh)} title="気分転換で集中モードを始める">気分転換：{refresh.task}</button>
        )}
        <button ref={origins.pick} type="button" className="h2-link hd-press" data-ux="home.roulette-pick" onClick={openPick}
                disabled={busy || !!blocked}>自分で選ぶ ›</button>
      </div>
      {/* 知らせは1行にまとめる（1720×640 で左の列が縦に収まるように。全文は title・読み上げ） */}
      {warn && <p className="h2-warn" role="status" title={warnFull}>{warn}</p>}
    </section>
  )
}
