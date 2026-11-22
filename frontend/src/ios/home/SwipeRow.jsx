// 左へスワイプすると操作（開始・完了）が出てくる行（iPhone のメール・リマインダーと同じ）
// - 指（マウス）に 1 フレームで付いてくる。離したら速さと位置で「開く／戻る」を決め、ばねで止まる
// - 縦のスクロールを邪魔しない（横に動いたと分かってから掴む。touch-action: pan-y）
// - 開いている行は 1 つだけ。どこかを押すと閉じる
// - leaving=true（完了にした直後）のとき、行の高さを縮めて消す
// - 操作はスワイプしなくても行の中のボタン・チェックで同じことができる（キーボードでも使える）
import { useEffect, useLayoutEffect, useRef } from 'react'
import { play, SPRING_SMOOTH, EASE_OUT } from './motion.js'

let closeOpenRow = null
const ACTION_W = 84

export default function SwipeRow({ actions = [], leaving = false, className = '', children }) {
  const wrapRef = useRef(null)
  const frontRef = useRef(null)
  const st = useRef(null)
  const isOpen = useRef(false)
  const suppressClick = useRef(false)
  const W = ACTION_W * actions.length
  const wRef = useRef(W)
  useEffect(() => { wRef.current = W })

  // 行ごとに 1 つだけ作る（ほかの行を閉じるときに自分かどうかを見分けるため、同じ関数を使い続ける）
  const fns = useRef(null)
  if (!fns.current) {
    const setX = (x) => { if (frontRef.current) frontRef.current.style.transform = x ? `translateX(${x}px)` : '' }
    const settle = (to, from) => {
      if (!frontRef.current) return
      setX(to)
      const a = play(frontRef.current, [{ transform: `translateX(${from}px)` }, { transform: to ? `translateX(${to}px)` : 'none' }],
        { duration: 460, easing: SPRING_SMOOTH, fill: 'none' })
      // 操作ボタンは動いている間・開いている間だけ見せる（丸い角のすき間から色がのぞかないように）
      const hide = () => { if (!isOpen.current) wrapRef.current?.classList.remove('is-active') }
      if (to === 0) { if (a) a.finished.then(hide, hide); else hide() }
      isOpen.current = to !== 0
      if (isOpen.current) {
        if (closeOpenRow && closeOpenRow !== close) closeOpenRow()
        closeOpenRow = close
      } else if (closeOpenRow === close) closeOpenRow = null
    }
    const close = () => { if (isOpen.current) settle(0, -wRef.current) }
    fns.current = { setX, settle, close }
  }
  const { setX, settle, close } = fns.current

  const onDown = (e) => {
    if (!actions.length || e.button !== 0) return
    st.current = { x0: e.clientX, y0: e.clientY, base: isOpen.current ? -W : 0, drag: false, s: [{ x: e.clientX, t: e.timeStamp }], id: e.pointerId }
  }
  const onMove = (e) => {
    const g = st.current
    if (!g) return
    const dx = e.clientX - g.x0
    const dy = e.clientY - g.y0
    if (!g.drag) {
      if (Math.abs(dx) > 8 && Math.abs(dx) > Math.abs(dy) * 1.2) {
        g.drag = true
        frontRef.current.getAnimations().forEach((a) => a.cancel())
        wrapRef.current?.classList.add('is-active')
        e.currentTarget.setPointerCapture(g.id)
        if (closeOpenRow && closeOpenRow !== close) closeOpenRow()
      } else if (Math.abs(dy) > 8) { st.current = null; return }
      else return
    }
    let x = g.base + dx
    if (x > 0) x = x * 0.2                                  // 右へはほとんど動かない
    if (x < -W) x = -W + (x + W) * 0.3                      // 開ききったあとはゴムのように
    g.x = x
    setX(x)
    g.s.push({ x: e.clientX, t: e.timeStamp })
    if (g.s.length > 6) g.s.shift()
  }
  const onUp = (e) => {
    const g = st.current
    st.current = null
    if (!g || !g.drag) return
    suppressClick.current = true
    setTimeout(() => { suppressClick.current = false }, 0)
    const first = g.s[0]
    const v = (e.clientX - first.x) / Math.max(1, e.timeStamp - first.t)   // px/ms（左が負）
    const x = g.x ?? g.base
    const to = v < -0.35 ? -W : v > 0.35 ? 0 : x < -W / 2 ? -W : 0
    settle(to, x)
  }
  // ドラッグの直後の click（チェックが入るなど）は無視。開いているときに本体を押したら閉じるだけ
  const onClickCapture = (e) => {
    if (suppressClick.current) { suppressClick.current = false; e.preventDefault(); e.stopPropagation(); return }
    if (isOpen.current) { e.preventDefault(); e.stopPropagation(); close() }
  }

  useEffect(() => () => { if (closeOpenRow === close) closeOpenRow = null }, [close])

  // 完了にした行：チェックの色が変わるのを少し見せてから、高さを縮めて消す
  const collapse = useRef(null)
  useLayoutEffect(() => {
    const el = wrapRef.current
    if (!el) return
    if (leaving) {
      if (isOpen.current) settle(0, -wRef.current)
      const h = el.offsetHeight
      collapse.current = play(el, [{ height: h + 'px', opacity: 1 }, { height: h + 'px', opacity: 1, offset: 0.3 }, { height: '0px', opacity: 0 }],
        { duration: 520, easing: EASE_OUT, fill: 'forwards' })
    } else if (collapse.current) {
      collapse.current.cancel()
      collapse.current = null
    }
  }, [leaving, settle])

  return (
    <div ref={wrapRef} className={'hd-swipe' + (className ? ' ' + className : '')}>
      {actions.length > 0 && (
        <div className="hd-swipe-acts" style={{ width: W }} aria-hidden="true">
          {actions.map((a) => (
            <button key={a.label} type="button" tabIndex={-1} className={'hd-swipe-act ' + (a.tone || 'tint')}
                    onClick={() => { close(); a.onClick() }}>{a.icon}{a.label}</button>
          ))}
        </div>
      )}
      <div ref={frontRef} className="hd-swipe-front"
           onPointerDown={onDown} onPointerMove={onMove} onPointerUp={onUp} onPointerCancel={onUp} onClickCapture={onClickCapture}>
        {children}
      </div>
    </div>
  )
}
