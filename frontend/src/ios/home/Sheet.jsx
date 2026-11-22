// 下から出るシート（ホームの「何をやる？」「ほかの情報」、ほかのタブの SoftSheet・就活の追加／編集）
// - 開くとき：開いたボタン（originRef）の位置から、ばねで大きくなって出てくる。ボタンがなければ下から
// - 閉じるとき：引っぱって閉じたら下へ、それ以外は開いたボタンへ戻るように縮む
// - 上の取っ手と見出しを下へ引っぱると閉じる（指を離したときの速さも見る）。Esc・背景を押しても閉じる
// - キーボード：開いている間は Tab がシートの中だけを回る。閉じたら、開く前にいた場所（ボタン）へ戻る
import { useEffect, useLayoutEffect, useRef, useState } from 'react'
import { IconXmark } from './icons.jsx'
import { play, reducedMotion, EASE_OUT, SPRING, SPRING_SMOOTH } from './motion.js'

// Tab で移れる部品（見えているものだけ）
const FOCUSABLE = 'a[href], button:not([disabled]), input:not([disabled]):not([type="hidden"]), select:not([disabled]), textarea:not([disabled]), summary, [tabindex]:not([tabindex="-1"])'

export default function Sheet({ open, onClose, originRef, label, title, wide = false, children }) {
  const [mounted, setMounted] = useState(open)
  const [prevOpen, setPrevOpen] = useState(open)
  if (open !== prevOpen) {            // React 公式の「前回の値から state を合わせる」書き方
    setPrevOpen(open)
    if (open) setMounted(true)
  }
  const sheetRef = useRef(null)
  const backRef = useRef(null)
  const drag = useRef(null)
  const draggedOut = useRef(false)
  const closeRef = useRef(onClose)
  useEffect(() => { closeRef.current = onClose })
  const returnTo = useRef(null)   // 開く前にフォーカスがあった場所（閉じたら戻す）

  // 開く
  useLayoutEffect(() => {
    if (!open || !mounted) return
    const el = sheetRef.current
    const bd = backRef.current
    if (!el) return
    draggedOut.current = false
    if (!returnTo.current) returnTo.current = document.activeElement
    const o = originRef?.current?.getBoundingClientRect?.()
    const r = el.getBoundingClientRect()
    if (o && o.width > 0 && !reducedMotion()) {
      const s = Math.max(0.2, Math.min(o.width / r.width, 0.9))
      const dx = o.left + o.width / 2 - (r.left + r.width / 2)
      const dy = o.top + o.height / 2 - (r.top + r.height / 2)
      play(el, [
        { transform: `translate(${dx}px, ${dy}px) scale(${s})`, opacity: 0, borderRadius: '24px' },
        { opacity: 1, offset: 0.3 },
        { transform: 'none', opacity: 1, borderRadius: '12px 12px 0 0' },
      ], { duration: 520, easing: SPRING_SMOOTH, fill: 'backwards' })
    } else {
      play(el, [{ transform: 'translateY(100%)' }, { transform: 'none' }], { duration: 480, easing: SPRING_SMOOTH, fill: 'backwards' })
    }
    play(bd, [{ opacity: 0 }, { opacity: 1 }], { duration: 280, easing: EASE_OUT, fill: 'backwards' })
    el.focus({ preventScroll: true })
  }, [open, mounted, originRef])

  // 閉じる（動きが終わってから外す）
  useEffect(() => {
    if (open || !mounted) return undefined
    const el = sheetRef.current
    const bd = backRef.current
    if (!el) { setMounted(false); return undefined }
    let alive = true
    const done = () => {
      if (!alive) return
      setMounted(false)
      // 開く前の場所へフォーカスを戻す（その部品がもう無ければ何もしない）
      const back = returnTo.current
      returnTo.current = null
      if (back && back.isConnected && typeof back.focus === 'function') back.focus({ preventScroll: true })
    }
    const cur = getComputedStyle(el).transform
    const o = originRef?.current?.getBoundingClientRect?.()
    const r = el.getBoundingClientRect()
    let a
    if (!draggedOut.current && o && o.width > 0) {
      const s = Math.max(0.2, Math.min(o.width / r.width, 0.9))
      const dx = o.left + o.width / 2 - (r.left + r.width / 2)
      const dy = o.top + o.height / 2 - (r.top + r.height / 2)
      a = play(el, [{ transform: 'none', opacity: 1 }, { opacity: 0, offset: 0.75 },
        { transform: `translate(${dx}px, ${dy}px) scale(${s})`, opacity: 0 }], { duration: 340, easing: EASE_OUT, fill: 'forwards' })
    } else {
      a = play(el, [{ transform: cur === 'none' ? 'none' : cur }, { transform: 'translateY(105%)' }], { duration: 280, easing: EASE_OUT, fill: 'forwards' })
    }
    play(bd, [{ opacity: getComputedStyle(bd).opacity }, { opacity: 0 }], { duration: 280, easing: EASE_OUT, fill: 'forwards' })
    if (a) a.finished.then(done, done)
    else done()
    return () => { alive = false }
  }, [open, mounted, originRef])

  // Esc で閉じる。Tab はシートの中だけを回す（後ろの画面へ移らない）
  useEffect(() => {
    if (!open) return undefined
    const onKey = (e) => {
      if (e.key === 'Escape') { e.stopPropagation(); closeRef.current?.(); return }
      if (e.key !== 'Tab') return
      const el = sheetRef.current
      if (!el) return
      const items = [...el.querySelectorAll(FOCUSABLE)].filter((x) => x.offsetParent !== null || x === document.activeElement)
      if (!items.length) { e.preventDefault(); el.focus({ preventScroll: true }); return }
      const first = items[0]
      const last = items[items.length - 1]
      const inside = el.contains(document.activeElement)
      if (e.shiftKey && (!inside || document.activeElement === first || document.activeElement === el)) {
        e.preventDefault(); last.focus()
      } else if (!e.shiftKey && (!inside || document.activeElement === last)) {
        e.preventDefault(); first.focus()
      }
    }
    window.addEventListener('keydown', onKey, true)
    return () => window.removeEventListener('keydown', onKey, true)
  }, [open])

  // 取っ手・見出しを下へ引っぱって閉じる
  const onDown = (e) => {
    if (!open || e.button !== 0) return
    if (e.target.closest('button, input, select, a, label')) return
    const el = sheetRef.current
    el.getAnimations().forEach((x) => x.cancel())
    drag.current = { y0: e.clientY, h: el.offsetHeight, s: [{ y: e.clientY, t: e.timeStamp }] }
    e.currentTarget.setPointerCapture(e.pointerId)
  }
  const onMove = (e) => {
    const g = drag.current
    if (!g) return
    let dy = e.clientY - g.y0
    if (dy < 0) dy = -Math.sqrt(-dy) * 3          // 上へはゴムのように少しだけ
    sheetRef.current.style.transform = `translateY(${dy}px)`
    backRef.current.style.opacity = String(1 - Math.max(0, dy) / g.h)
    g.s.push({ y: e.clientY, t: e.timeStamp })
    if (g.s.length > 6) g.s.shift()
  }
  const onUp = (e) => {
    const g = drag.current
    if (!g) return
    drag.current = null
    const dy = e.clientY - g.y0
    const first = g.s[0]
    const v = (e.clientY - first.y) / Math.max(1, e.timeStamp - first.t)   // px/ms（下向きが正）
    const el = sheetRef.current
    const bd = backRef.current
    if (dy > g.h * 0.28 || (v > 0.5 && dy > 12)) {
      draggedOut.current = true
      closeRef.current?.()
      return
    }
    el.style.transform = ''
    bd.style.opacity = ''
    play(el, [{ transform: `translateY(${Math.max(dy, -40)}px)` }, { transform: 'none' }], { duration: 450, easing: SPRING, fill: 'none' })
  }

  if (!mounted) return null
  return (
    <>
      <div ref={backRef} className="hd-backdrop" onClick={() => closeRef.current?.()} />
      <div ref={sheetRef} className={'hm-sheet hd-sheet' + (wide ? ' wide' : '')} role="dialog" aria-modal="true"
           aria-label={label || title} tabIndex={-1}>
        <div className="hd-sheet-grip can-drag"
             onPointerDown={onDown} onPointerMove={onMove} onPointerUp={onUp} onPointerCancel={onUp}>
          <div className="hm-grabber" />
          <div className="hm-sheet-head">
            <h3 className="hm-sheet-title">{title}</h3>
            <button type="button" className="hm-sheet-close" onClick={() => closeRef.current?.()} aria-label="閉じる"><IconXmark /></button>
          </div>
        </div>
        {children}
      </div>
    </>
  )
}
