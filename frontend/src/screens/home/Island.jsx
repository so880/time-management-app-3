// 上の真ん中に浮かぶ状態のカプセル（iPhone の Dynamic Island 風。案「1日の流れ」の目玉）
// - 小さいとき：計測中ならタスクと時間、計測していなければ「解除まであと N 件」と次の予定
// - マウスを乗せる（少し待つ）・押す・Enter で、その場でばねのように広がって詳しい内容と操作が出る
// - 外を押す・Esc・マウスが離れる（押して開いたときは離れても閉じない）で縮む
// 大きさは中身を測って width/height に入れ、CSS のばね（transition）で動かす。
// 中身（小さいとき・広げたとき）の大きさが変わったら ResizeObserver で測り直す（描くたびには測らない）
import { useEffect, useLayoutEffect, useRef, useState } from 'react'

export default function Island({ compact, expanded, label, className = '' }) {
  const [open, setOpen] = useState(false)
  const [pinned, setPinned] = useState(false)
  const slotRef = useRef(null)
  const boxRef = useRef(null)
  const cRef = useRef(null)
  const eRef = useRef(null)
  const hoverT = useRef(0)

  // 中身の大きさに合わせる：開閉したとき・中身の大きさが変わったとき（件数・状態の文字・画面の幅）
  useLayoutEffect(() => {
    const measure = () => {
      const box = boxRef.current
      const inner = open ? eRef.current : cRef.current
      if (!box || !inner) return
      box.style.width = inner.offsetWidth + 'px'
      box.style.height = inner.offsetHeight + 'px'
      // 置き場所は小さいときの大きさのまま（広がっても周りの並びは動かさず、上に重なる）
      if (slotRef.current && cRef.current) slotRef.current.style.width = cRef.current.offsetWidth + 'px'
    }
    measure()
    if (typeof ResizeObserver === 'undefined') return undefined
    const ro = new ResizeObserver(measure)
    if (cRef.current) ro.observe(cRef.current)
    if (eRef.current) ro.observe(eRef.current)
    return () => ro.disconnect()
  }, [open])

  // 外を押す・Esc で閉じる
  useEffect(() => {
    if (!open) return undefined
    const onDown = (e) => { if (boxRef.current && !boxRef.current.contains(e.target)) { setOpen(false); setPinned(false) } }
    const onKey = (e) => { if (e.key === 'Escape') { setOpen(false); setPinned(false) } }
    window.addEventListener('pointerdown', onDown, true)
    window.addEventListener('keydown', onKey)
    return () => { window.removeEventListener('pointerdown', onDown, true); window.removeEventListener('keydown', onKey) }
  }, [open])
  useEffect(() => () => clearTimeout(hoverT.current), [])

  const enter = (e) => {
    if (e.pointerType !== 'mouse') return
    clearTimeout(hoverT.current)
    hoverT.current = setTimeout(() => setOpen(true), 180)
  }
  const leave = (e) => {
    if (e.pointerType !== 'mouse') return
    clearTimeout(hoverT.current)
    if (!pinned) hoverT.current = setTimeout(() => setOpen(false), 280)
  }
  const toggle = () => {
    clearTimeout(hoverT.current)
    if (open && pinned) { setOpen(false); setPinned(false) } else { setOpen(true); setPinned(true) }
  }

  return (
    <div ref={slotRef} className={'hd-island-slot' + (className ? ' ' + className : '')}>
      <div ref={boxRef} className={'hd-island' + (open ? ' is-open' : '')} onPointerEnter={enter} onPointerLeave={leave}>
        <button ref={cRef} type="button" className="hd-island-compact" onClick={toggle} aria-expanded={open} aria-label={label}
                tabIndex={open ? -1 : 0} aria-hidden={open || undefined}>
          {compact}
        </button>
        <div ref={eRef} className="hd-island-expanded" role="group" aria-label={label} aria-hidden={!open || undefined} inert={!open}>
          {expanded}
        </div>
      </div>
    </div>
  )
}
