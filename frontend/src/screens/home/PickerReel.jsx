// ルーレットのリール（iPhone の日付ピッカーと同じ円筒。案「ルーレットが主役」の目玉）
// - 押す・上下にはじく → 回る（はじいた強さと向きがそのまま回転の勢いになる）
// - 抽選結果（result）が届いたら、自然に減速してその項目に止まり、最後はばねで「カチッ」と収まる
// - 項目が真ん中を通るたびに右の爪が弾かれる（ルーレットの「爪」）
// - ゆっくり動かして離すと、いちばん近い項目にばねで戻るだけ（抽選はしない）
// 描画は 1 フレームごとに DOM を直接書き換える（React の再描画はしない）
import { useCallback, useEffect, useLayoutEffect, useRef } from 'react'
import { reducedMotion } from './motion.js'

const SLOTS = 9                  // 描く行の数（真ん中 ±4）
const STEP = 20                  // 1 行ぶんの角度（度）
const V_SPIN = 14                // 押して回したときの速さ（行/秒）
const V_MIN = 9                  // 結果を待っている間の最低の速さ
const DECEL = 9                  // 止まるときの減速（行/秒²）
const K = 170                    // 最後のばね
const DAMP = 2 * 0.5 * Math.sqrt(K)

const mod = (a, n) => ((a % n) + n) % n

export default function PickerReel({ faces, rowH = 52, disabled, onSpin, result, failed, onLanded, landed, spinRef, label }) {
  const rootRef = useRef(null)
  const outerRefs = useRef([])
  const innerRefs = useRef([])
  const flapRef = useRef(null)
  const sim = useRef({ pos: 0, vel: 0, mode: 'idle', target: 0, t0: 0, lastTick: 0, faces: faces.length ? faces : ['—'] })
  const props = useRef({ onSpin, onLanded, result, failed, disabled })
  const raf = useRef(0)
  const waitT = useRef(0)          // 動きを減らす設定のとき、結果を待つタイマー
  const R = rowH / (2 * Math.tan((STEP / 2) * Math.PI / 180))
  const rRef = useRef(R)
  const facesRef = useRef(faces)
  const landedRef = useRef(landed)
  // 1 フレームごとの処理（requestAnimationFrame）から最新の値を読むための参照。描画のあと、ほかの処理より先に入れ直す
  // （描画の途中で ref を書き換えない：React の決まり）
  useLayoutEffect(() => {
    props.current = { onSpin, onLanded, result, failed, disabled }
    rRef.current = R
    facesRef.current = faces
    landedRef.current = landed
  })

  const draw = useCallback(() => {
    const s = sim.current
    const R = rRef.current
    const n = s.faces.length
    const base = Math.round(s.pos)
    for (let k = 0; k < SLOTS; k++) {
      const i = base + k - (SLOTS - 1) / 2
      const off = i - s.pos
      const a = off * STEP
      const rad = a * Math.PI / 180
      const vis = Math.abs(a) < 88
      const tf = `translateY(${(R * Math.sin(rad)).toFixed(2)}px) translateZ(${(R * Math.cos(rad) - R).toFixed(2)}px) rotateX(${(-a).toFixed(2)}deg)`
      const text = s.faces[mod(i, n)]
      for (const el of [outerRefs.current[k], innerRefs.current[k]]) {
        if (!el) continue
        el.style.transform = tf
        el.style.visibility = vis ? 'visible' : 'hidden'
        if (el.textContent !== text) el.textContent = text
      }
      const o = outerRefs.current[k]
      if (o) o.style.opacity = vis ? String(Math.max(0, Math.cos(rad)) ** 1.5) : '0'
    }
  }, [])

  // 項目の一覧が変わったら差し替え（止まっていて、結果を出していないときだけ）
  const facesKey = faces.join('')
  useEffect(() => {
    const s = sim.current
    if (s.mode === 'idle' && !landedRef.current && facesRef.current.length) { s.faces = facesRef.current; draw() }
  }, [facesKey, draw])

  // すでに結果がある（開き直したとき・止まった直後）：真ん中がその項目になるようにしておく
  useLayoutEffect(() => {
    const s = sim.current
    if (!landed || !result || s.mode !== 'idle') return
    if (s.faces[mod(Math.round(s.pos), s.faces.length)] === result) return
    const i = s.faces.indexOf(result)
    if (i < 0) { s.faces = [...s.faces]; s.faces[mod(Math.round(s.pos), s.faces.length)] = result }
    else s.pos = i
    draw()
  }, [landed, result, draw])

  // 爪（真ん中を項目が通るたび）
  function tick(speed) {
    const f = flapRef.current
    if (!f || reducedMotion()) return
    const deg = Math.min(28, 8 + speed * 1.2)
    f.animate([{ transform: `rotate(${-deg}deg)` }, { transform: 'rotate(0deg)' }], { duration: 160, easing: 'cubic-bezier(0.2, 0.9, 0.3, 1.4)' })
  }

  function planLanding() {
    const s = sim.current
    const { result: res, failed: fail } = props.current
    const dir = s.vel >= 0 ? 1 : -1
    const v = Math.abs(s.vel)
    const minDist = Math.max(v * v / (2 * DECEL), 3)
    let T
    if (res && !fail) {
      if (!s.faces.includes(res)) {
        // 結果がリールにない項目なら、止まる位置の少し先に差し込む
        const at = Math.round(s.pos + dir * Math.ceil(minDist + 1))
        s.faces = [...s.faces]
        s.faces[mod(at, s.faces.length)] = res
      }
      T = dir > 0 ? Math.ceil(s.pos + minDist) : Math.floor(s.pos - minDist)
      while (s.faces[mod(T, s.faces.length)] !== res) T += dir
    } else {
      T = dir > 0 ? Math.ceil(s.pos + minDist) : Math.floor(s.pos - minDist)
    }
    s.target = T
    s.decel = (v * v) / (2 * Math.max(0.5, Math.abs(T - s.pos)))
    s.mode = 'land'
  }

  function frame(now) {
    const s = sim.current
    const dt = Math.min(0.034, (now - (s.last || now)) / 1000)
    s.last = now
    const before = Math.round(s.pos)
    if (s.mode === 'spin') {
      const vmin = V_MIN * Math.sign(s.vel || 1)
      s.vel += (vmin - s.vel) * (1 - Math.exp(-dt * 1.2))
      s.pos += s.vel * dt
      const p = props.current
      if ((p.result || p.failed) && now - s.t0 > 650) planLanding()
    } else if (s.mode === 'land') {
      const dir = Math.sign(s.target - s.pos) || 1
      const v = Math.max(0, Math.abs(s.vel) - s.decel * dt)
      s.vel = v * dir
      s.pos += s.vel * dt
      if (Math.abs(s.target - s.pos) < 0.45 || v < 0.8) s.mode = 'settle'
    } else if (s.mode === 'settle' || s.mode === 'snap') {
      const acc = -K * (s.pos - s.target) - DAMP * s.vel
      s.vel += acc * dt
      s.pos += s.vel * dt
      if (Math.abs(s.pos - s.target) < 0.002 && Math.abs(s.vel) < 0.02) {
        s.pos = s.target
        s.vel = 0
        const wasSettle = s.mode === 'settle'
        s.mode = 'idle'
        draw()
        if (wasSettle) props.current.onLanded?.(!!props.current.result && !props.current.failed)
        return
      }
    }
    if (Math.round(s.pos) !== before) tick(Math.abs(s.vel))
    draw()
    raf.current = requestAnimationFrame(frame)
  }
  const run = () => { cancelAnimationFrame(raf.current); sim.current.last = 0; raf.current = requestAnimationFrame(frame) }
  useEffect(() => () => { cancelAnimationFrame(raf.current); clearTimeout(waitT.current) }, [])
  useLayoutEffect(() => { draw() })   // 大きさ（rowH）が変わったときも描き直す

  // 動きを減らす設定：回さずに結果へ切り替えるだけ
  const startSpin = (v) => {
    const s = sim.current
    if (props.current.disabled || s.mode === 'spin' || s.mode === 'land' || s.mode === 'settle') return
    if (!props.current.onSpin?.()) return
    s.vel = v
    s.t0 = performance.now()
    s.mode = 'spin'
    if (reducedMotion()) {
      const wait = () => {
        const p = props.current
        if (!(p.result || p.failed)) { waitT.current = setTimeout(wait, 100); return }
        if (p.result && !p.failed) {
          let i = s.faces.indexOf(p.result)
          if (i < 0) { s.faces = [...s.faces]; i = mod(Math.round(s.pos), s.faces.length); s.faces[i] = p.result }
          s.pos = i
        }
        s.mode = 'idle'
        draw()
        p.onLanded?.(!!p.result && !p.failed)
      }
      wait()
      return
    }
    run()
  }
  // 外（「ルーレットを回す」ボタン）から回せるようにする
  useLayoutEffect(() => {
    if (!spinRef) return undefined
    spinRef.current = () => startSpin(V_SPIN)
    return () => { spinRef.current = null }
  })

  // ---- 指・マウス ----
  const g = useRef(null)
  const onDown = (e) => {
    const s = sim.current
    if (e.button !== 0 || props.current.disabled || (s.mode !== 'idle' && s.mode !== 'snap')) return
    cancelAnimationFrame(raf.current)
    s.mode = 'drag'
    g.current = { y0: e.clientY, p0: s.pos, moved: 0, samples: [{ p: s.pos, t: e.timeStamp }] }
    e.currentTarget.setPointerCapture(e.pointerId)
  }
  const onMove = (e) => {
    const d = g.current
    if (!d) return
    const s = sim.current
    const dy = e.clientY - d.y0
    d.moved = Math.max(d.moved, Math.abs(dy))
    const before = Math.round(s.pos)
    s.pos = d.p0 - dy / rowH
    if (Math.round(s.pos) !== before) tick(3)
    d.samples.push({ p: s.pos, t: e.timeStamp })
    if (d.samples.length > 6) d.samples.shift()
    draw()
  }
  const onUp = (e) => {
    const d = g.current
    if (!d) return
    g.current = null
    const s = sim.current
    const first = d.samples[0]
    const last = d.samples[d.samples.length - 1]
    const dt = (e.timeStamp - first.t) / 1000
    const v = dt > 0 && e.timeStamp - last.t < 80 ? (last.p - first.p) / dt : 0   // 行/秒
    s.mode = 'idle'
    if (d.moved < 5) { startSpin(V_SPIN); return }                       // 押しただけ → 回す
    if (Math.abs(v) > 5) {                                                // はじいた → その勢いで回す
      const vv = Math.sign(v) * Math.min(30, Math.max(10, Math.abs(v)))
      startSpin(vv)
      if (sim.current.mode === 'spin') return
    }
    s.vel = v
    s.target = Math.round(s.pos + v * 0.12)                              // ゆっくり → 近い項目へ戻るだけ
    s.mode = 'snap'
    run()
  }
  // キーボード：Enter・スペースで回す（押しっぱなしの繰り返しでは回し直さない）
  const onKey = (e) => {
    if (e.key !== 'Enter' && e.key !== ' ' && e.key !== 'Spacebar') return
    e.preventDefault()
    if (!e.repeat) startSpin(V_SPIN)
  }

  const h = Math.round(R * Math.sin(80 * Math.PI / 180) * 2)
  // 読み上げ：止まったら結果を知らせる（見た目のリールは aria-hidden）
  const announce = landed && result ? `止まりました：${result}` : failed ? '抽選できませんでした' : ''
  return (
    <>
    <span className="u-sr" aria-live="polite">{announce}</span>
    <div ref={rootRef} className={'hd-reel' + (disabled ? ' is-disabled' : '')} style={{ '--row-h': rowH + 'px', '--reel-h': h + 'px' }}
         role="button" tabIndex={disabled ? -1 : 0} aria-label={label} aria-disabled={disabled || undefined}
         onPointerDown={onDown} onPointerMove={onMove} onPointerUp={onUp} onPointerCancel={onUp} onKeyDown={onKey}>
      <div className="hd-reel-drum" aria-hidden="true">
        {Array.from({ length: SLOTS }, (_, k) => (
          <div key={k} ref={(el) => { outerRefs.current[k] = el }} className="hd-reel-face" />
        ))}
      </div>
      <div className="hd-reel-band" aria-hidden="true">
        <div className="hd-reel-drum hd-reel-inner">
          {Array.from({ length: SLOTS }, (_, k) => (
            <div key={k} ref={(el) => { innerRefs.current[k] = el }} className="hd-reel-face" />
          ))}
        </div>
      </div>
      <span ref={flapRef} className="hd-reel-flap" aria-hidden="true" />
    </div>
    </>
  )
}
