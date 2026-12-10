// 真ん中に今の名前、左右に隣の名前が切れて薄くのぞく切り替え（iPhone の Safari のタブグループと同じ見え方）
// - 押す（隣の名前）・横スクロール（トラックパッド／Shift＋ホイール）・左右にドラッグ・←→ キーで切り替え
// - 名前の列は指に 1 フレームで付いてきて、離すとばねで真ん中に収まる
// - 下のタブバー（SoftTabBar）とホームの「やること／予定」で使う
// - fade：隣の名前を 1 つ離れるごとにどれだけ薄くするか（0.16＝84% の濃さ。0.38＝62%）
import { useCallback, useEffect, useLayoutEffect, useRef } from 'react'
import { reducedMotion } from './motion.js'

const K = 260
const DAMP = 2 * 0.82 * Math.sqrt(K)

export default function PeekSwitcher({ items, value, onChange, itemWidth = 120, fade = 0.38, className = '', label }) {
  const idx = Math.max(0, items.findIndex((x) => x.id === value))
  const rootRef = useRef(null)
  const trackRef = useRef(null)
  const itemRefs = useRef([])
  const sim = useRef({ pos: idx, vel: 0, target: idx, mode: 'idle', last: 0 })
  const raf = useRef(0)
  const cfg = useRef({})
  cfg.current = { items, onChange, W: itemWidth, idx, fade }

  const draw = useCallback(() => {
    const { W, items: list, fade: f } = cfg.current
    const root = rootRef.current
    const track = trackRef.current
    if (!root || !track) return
    const p = sim.current.pos
    track.style.transform = `translateX(${(root.clientWidth / 2 - (p * W + W / 2)).toFixed(2)}px)`
    for (let i = 0; i < list.length; i++) {
      const el = itemRefs.current[i]
      if (!el) continue
      const d = Math.abs(i - p)
      // 隣（1 つ離れ）までは少しずつ薄く、2 つ離れで消す（2 つ離れは枠の端で切れた字のかけらしか見えず、崩れた文字に見えるため）
      el.style.opacity = String(d <= 1 ? 1 - d * f : Math.max(0, (1 - f) * (2 - d)))
      el.style.transform = `scale(${(1 - Math.min(d, 1.5) * 0.1).toFixed(3)})`
    }
  }, [])

  const frame = useCallback((now) => {
    const s = sim.current
    const dt = Math.min(0.034, (now - (s.last || now)) / 1000)
    s.last = now
    const acc = -K * (s.pos - s.target) - DAMP * s.vel
    s.vel += acc * dt
    s.pos += s.vel * dt
    if (Math.abs(s.pos - s.target) < 0.001 && Math.abs(s.vel) < 0.01) {
      s.pos = s.target; s.vel = 0; s.mode = 'idle'; draw(); return
    }
    draw()
    raf.current = requestAnimationFrame(frame)
  }, [draw])
  const springTo = useCallback((t) => {
    const s = sim.current
    s.target = t
    if (reducedMotion()) { s.pos = t; s.vel = 0; draw(); return }
    if (s.mode !== 'spring') { s.mode = 'spring'; s.last = 0; cancelAnimationFrame(raf.current); raf.current = requestAnimationFrame(frame) }
  }, [draw, frame])

  // 外から値が変わったら（キーの 1〜5・ほかの画面から）その位置へ
  useLayoutEffect(() => {
    const s = sim.current
    if (s.mode === 'drag' || s.mode === 'wheel') return
    if (s.target !== idx) springTo(idx)
    else draw()
  }, [idx, springTo, draw])
  useEffect(() => {
    const onResize = () => draw()
    window.addEventListener('resize', onResize)
    return () => { window.removeEventListener('resize', onResize); cancelAnimationFrame(raf.current) }
  }, [draw])

  const clampRubber = (p) => {
    const max = cfg.current.items.length - 1
    if (p < 0) return -Math.sqrt(-p) * 0.35
    if (p > max) return max + Math.sqrt(p - max) * 0.35
    return p
  }
  const commit = useCallback((t) => {
    const { items: list, onChange: cb, idx: cur } = cfg.current
    const n = Math.max(0, Math.min(list.length - 1, t))
    springTo(n)
    if (n !== cur) cb(list[n].id)
  }, [springTo])

  // 横スクロール（トラックパッド・Shift＋ホイール）。止まったら近い名前へ
  useEffect(() => {
    const root = rootRef.current
    if (!root) return undefined
    let timer = 0
    const onWheel = (e) => {
      const dx = Math.abs(e.deltaX) > Math.abs(e.deltaY) ? e.deltaX : e.shiftKey ? e.deltaY : 0
      if (!dx) return
      e.preventDefault()
      const s = sim.current
      cancelAnimationFrame(raf.current)
      if (s.mode !== 'wheel') { s.mode = 'wheel'; s.raw = s.pos }
      s.raw += dx / cfg.current.W * 0.8
      s.pos = clampRubber(s.raw)
      draw()
      clearTimeout(timer)
      timer = setTimeout(() => { s.mode = 'idle'; s.vel = 0; commit(Math.round(Math.max(0, s.pos))) }, 130)
    }
    root.addEventListener('wheel', onWheel, { passive: false })
    return () => { root.removeEventListener('wheel', onWheel); clearTimeout(timer) }
  }, [draw, commit])

  // ドラッグ（指・マウス）
  const g = useRef(null)
  const onDown = (e) => {
    if (e.button !== 0) return
    g.current = { x0: e.clientX, p0: sim.current.pos, drag: false, s: [{ p: sim.current.pos, t: e.timeStamp }], id: e.pointerId }
  }
  const onMove = (e) => {
    const d = g.current
    if (!d) return
    const dx = e.clientX - d.x0
    if (!d.drag) {
      if (Math.abs(dx) < 5) return
      d.drag = true
      sim.current.mode = 'drag'
      cancelAnimationFrame(raf.current)
      e.currentTarget.setPointerCapture(d.id)
    }
    const s = sim.current
    s.pos = clampRubber(d.p0 - dx / cfg.current.W)
    d.s.push({ p: s.pos, t: e.timeStamp })
    if (d.s.length > 6) d.s.shift()
    draw()
  }
  const onUp = (e) => {
    const d = g.current
    g.current = null
    if (!d || !d.drag) return
    const a = d.s[0]
    const b = d.s[d.s.length - 1]
    const dt = (e.timeStamp - a.t) / 1000
    const v = dt > 0 && e.timeStamp - b.t < 80 ? (b.p - a.p) / dt : 0
    const s = sim.current
    s.mode = 'idle'
    s.vel = v
    commit(Math.round(s.pos + v * 0.15))
    suppressNext.current = true
    setTimeout(() => { suppressNext.current = false }, 0)
  }
  const suppressNext = useRef(false)

  const onKey = (e) => {
    if (e.key !== 'ArrowLeft' && e.key !== 'ArrowRight') return
    e.preventDefault()
    e.stopPropagation()       // 「今日」「カレンダー」の ←→（日付送り）に渡さない
    const n = idx + (e.key === 'ArrowRight' ? 1 : -1)
    if (n < 0 || n >= items.length) return
    commit(n)
    requestAnimationFrame(() => itemRefs.current[n]?.focus())
  }

  return (
    <div ref={rootRef} className={'hd-peek' + (className ? ' ' + className : '')} role="tablist" aria-label={label}
         onPointerDown={onDown} onPointerMove={onMove} onPointerUp={onUp} onPointerCancel={onUp} onKeyDown={onKey}>
      <div ref={trackRef} className="hd-peek-track" style={{ width: items.length * itemWidth }}>
        {items.map((it, i) => (
          <button key={it.id} ref={(el) => { itemRefs.current[i] = el }} type="button" role="tab" data-ux={`peek.${it.id}`}
                  className={'hd-peek-item' + (i === idx ? ' on' : '')} style={{ width: itemWidth, left: i * itemWidth }}
                  aria-selected={i === idx} tabIndex={i === idx ? 0 : -1}
                  onClick={(e) => { if (suppressNext.current) { e.preventDefault(); return } commit(i); if (i === idx) it.onReselect?.() }}>
            {it.icon}<span>{it.label}</span>
          </button>
        ))}
      </div>
    </div>
  )
}
