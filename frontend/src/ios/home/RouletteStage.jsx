// ルーレットの舞台：リール（PickerReel）＋「回す」ボタン、止まったら結果のカード
// ホーム（DirSoft）のリール。抽選は roulette.roll、開始は roulette.start（home/useHome.js）
// 流れ：idle → spinning（roulette.roll を待つ）→ landed（リールが帯 1 行に縮み、その下へ結果のカードが伸びて開く）
// ?demo=1 のときは抽選せず、表示だけを再生する
import { useEffect, useLayoutEffect, useRef, useState } from 'react'
import { roulettePool } from '../../lib/assignments.js'
import { POLICY_FALLBACK } from '../../lib/constants.js'
import { useAssignments, usePolicy } from '../../lib/sharedPoll.js'
import PickerReel from './PickerReel.jsx'
import { isHabitFull } from '../../lib/habitLevel.js'
import { play, SPRING_SMOOTH } from './motion.js'
import { IconCheck, IconDice } from './icons.jsx'

export default function RouletteStage({ home, rowH = 56, origins, className = '', hint = true }) {
  const { state, roulette, todo } = home
  const { busy, ro, roll, choices, selected, setSelected, start: startSelected } = roulette
  const openPick = roulette.pick.openPick
  const { mustOpen, gateHabits } = todo
  const spinRef = useRef(null)
  const cardRef = useRef(null)
  const demo = new URLSearchParams(window.location.search).get('demo') === '1'
  const demoTimer = useRef(0)
  useEffect(() => () => clearTimeout(demoTimer.current), [])

  // リールに並べる項目：本体の抽選と同じ順で決める（今日の必須の未完了 → 締め切りの段階 → 長期の段階。lib/assignments.js）。
  // 読めなければ今日の習慣。ルーレット項目はアプリ全体で 1 つの読み込み（lib/sharedPoll.js。その他のウィジェットと同じ）
  const asg = useAssignments()
  const days = usePolicy()?.roulette_deadline_days ?? POLICY_FALLBACK.roulette_deadline_days
  const faces = mustOpen.length ? mustOpen.map((x) => x.title) : asg ? roulettePool(asg, days).items.map((a) => a.title) : []
  const fallback = [...mustOpen.map((x) => x.title), ...gateHabits.filter((x) => !isHabitFull(x)).map((x) => x.title)]
  let reelFaces = faces.length ? faces : fallback.length ? fallback : ['ルーレット項目がありません']
  while (reelFaces.length < 6) reelFaces = [...reelFaces, ...reelFaces]

  const [phase, setPhase] = useState(ro && !demo ? 'landed' : 'idle')
  const [failed, setFailed] = useState(false)
  const [demoResult, setDemoResult] = useState(null)
  const result = demo ? demoResult : (ro ? ro['勉強'] : null)
  // 始めたら（ro が消えたら）最初に戻る
  const [prevRo, setPrevRo] = useState(ro)
  if (prevRo !== ro) {
    setPrevRo(ro)
    if (!ro && !demo && phase === 'landed') setPhase('idle')
    if (ro && !demo && phase === 'idle') setPhase('landed')
  }
  const onSpin = () => {
    if (phase !== 'idle' || busy || (ro && !demo)) return false
    setFailed(false)
    setPhase('spinning')
    if (demo) {
      setDemoResult(null)
      clearTimeout(demoTimer.current)
      demoTimer.current = setTimeout(() => setDemoResult(reelFaces[Math.floor(Math.random() * reelFaces.length)]), 900)
    } else {
      roll()
    }
    return true
  }
  // roll が終わって ro が来なかった＝失敗（roulette.roll がトーストを出す）
  const [prevBusy, setPrevBusy] = useState(busy)
  if (prevBusy !== busy) {
    setPrevBusy(busy)
    if (!busy && phase === 'spinning' && !ro && !demo) setFailed(true)
  }
  const onLanded = (ok) => setPhase(ok ? 'landed' : 'idle')
  const replayDemo = () => { setDemoResult(null); setPhase('idle') }

  // 結果のカード：リールが帯 1 行ぶんに縮むのと同時に、その下へ伸びて開く（中身は少しずつ遅れて出る）
  useLayoutEffect(() => {
    if (phase !== 'landed') return
    const card = cardRef.current
    if (!card) return
    play(card, [{ clipPath: 'inset(0 0 100% 0 round 0 0 20px 20px)' }, { clipPath: 'inset(0 0 0 0 round 0 0 20px 20px)' }],
      { duration: 560, easing: SPRING_SMOOTH, fill: 'backwards' })
    card.querySelectorAll(':scope > *').forEach((k, i) => play(k, [{ opacity: 0, transform: 'translateY(-10px)' }, { opacity: 1, transform: 'none' }],
      { duration: 460, delay: 120 + i * 50, easing: SPRING_SMOOTH, fill: 'backwards' }))
  }, [phase])

  const landed = phase === 'landed' && (demo ? !!demoResult : !!ro)
  const card = landed && (
    <div ref={cardRef} className="hdr-card" role="group" aria-label="今回のお題">
      <p className="hdr-card-k">今回のお題{state.force_study_only && !state.last_was_refresh ? '（今回は勉強のみ）' : ''}</p>
      {demo ? (
        <>
          <p className="hd-note">演出の確認用です。実際の抽選はしていません（本番では、ここに「勉強」「気分転換」の選択と「集中モードを始める」が出ます）</p>
          <div className="hdr-card-acts">
            <button type="button" className="hm-text hm-strong hd-press" onClick={replayDemo}>もう一度</button>
          </div>
        </>
      ) : (
        <>
          <div className="hdr-choices" role="radiogroup" aria-label="お題">
            {choices.map((c) => {
              const on = selected?.cat === c.cat && selected?.task === c.task
              return (
                <label key={c.cat} className={'hdr-choice' + (on ? ' on' : '')}>
                  <input type="radio" name="hdr_task" className="hdr-radio" checked={on} onChange={() => setSelected(c)} />
                  <span className="hdr-choice-body">
                    <span className="hdr-choice-title">{c.task}</span>
                    <span className="hdr-choice-sub">{c.cat}</span>
                  </span>
                  <span className="hdr-choice-mark" aria-hidden="true">{on && <IconCheck />}</span>
                </label>
              )
            })}
          </div>
          <button type="button" className="hm-primary hd-press hdr-start" onClick={startSelected} disabled={!selected || busy}>集中モードを始める</button>
        </>
      )}
    </div>
  )

  const reelDisabled = busy && phase === 'idle' ? true : (!demo && !!ro) || phase === 'landed'
  return (
    <div className={'hdr-stage' + (landed ? ' is-landed' : '') + (className ? ' ' + className : '')}>
      <div className="hdr-reelbox">
        <PickerReel faces={reelFaces} rowH={rowH} disabled={reelDisabled} onSpin={onSpin}
                    result={result} failed={failed} onLanded={onLanded} landed={landed} spinRef={spinRef}
                    label="ルーレット。押すか上下にはじくと回ります" />
      </div>
      {card || (
        <div className="hdr-foot">
          <button ref={origins.roll} type="button" className="hm-primary hd-press hdr-roll"
                  onClick={() => spinRef.current?.()}
                  disabled={busy || (!!ro && !demo) || phase !== 'idle'}>
            <IconDice className="hm-ic" />{phase === 'spinning' ? '回っています…' : 'ルーレットを回す'}
          </button>
          <button ref={origins.pick} type="button" className="hm-text hd-press" onClick={openPick} disabled={busy}>自分で選んで始める</button>
          {hint && <span className="hd-note hdr-hint">リールを押すか、上下にはじいても回せます</span>}
        </div>
      )}
    </div>
  )
}
