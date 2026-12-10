// ホームの右の面の切り替え「やること｜締め切り｜予定」（2026-12-07 依頼者の決定 1）。つまみがばねで滑る（CSS だけ）
// ←→ キーでも切り替える（「今日」「カレンダー」の日付送りに渡さない）
import { useRef } from 'react'

export default function HomeTabs({ items, value, onChange, label }) {
  const idx = Math.max(0, items.findIndex((x) => x.id === value))
  const refs = useRef([])
  const onKey = (e) => {
    if (e.key !== 'ArrowLeft' && e.key !== 'ArrowRight') return
    e.preventDefault()
    e.stopPropagation()
    const n = idx + (e.key === 'ArrowRight' ? 1 : -1)
    if (n < 0 || n >= items.length) return
    onChange(items[n].id)
    refs.current[n]?.focus()
  }
  return (
    <div className="h2-tabs" role="tablist" aria-label={label} onKeyDown={onKey}>
      <span className="h2-knob" style={{ '--i': idx }} aria-hidden="true" />
      {items.map((it, i) => (
        <button key={it.id} ref={(el) => { refs.current[i] = el }} type="button" role="tab" className="h2-tab"
                id={`h2-tab-${it.id}`} aria-controls={`h2-page-${it.id}`} data-ux={`home.tab-${it.id}`}
                aria-selected={i === idx} tabIndex={i === idx ? 0 : -1} onClick={() => onChange(it.id)}>
          {it.label}
          {it.count != null && <span className={'h2-tab-n' + (it.hot ? ' hot' : '')}>{it.count}</span>}
        </button>
      ))}
    </div>
  )
}
