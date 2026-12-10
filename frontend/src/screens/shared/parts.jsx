// ホーム以外のタブ（今日・カレンダー・マネー・その他）の共通部品
// - 見た目は styles/soft-parts.css（.sft の下に閉じる）。色・文字・間隔は tokens.css の変数とホームの soft と同じ値
// - 動き：ばね（--spring）。押すと少し縮む。「動きを減らす」設定では止める
import { useCallback, useEffect, useLayoutEffect, useRef, useState } from 'react'
import Sheet from '../home/Sheet.jsx'
import { IconChevronLeft, IconChevronRight, IconEllipsis } from './icons.jsx'

// 画面の幅などのメディアクエリ（中身は lib/useMedia.js。ここからも読めるようにしておく）
export { useMedia, WIDE } from '../../lib/useMedia.js'

// ページ全体（見出しは固定、本文だけが内側でスクロールする .fit-page の形）
// overlay：シートなど（見出しの外に置く。重なりの順番が見出しに閉じ込められないように）
export function SoftPage({ className = '', head, children, bodyClassName = '', overlay }) {
  return (
    <div className={'sft sft-page fit-page' + (className ? ' ' + className : '')}>
      <div className="fit-head sft-top">{head}</div>
      <div className={'fit-body sft-body' + (bodyClassName ? ' ' + bodyClassName : '')}>{children}</div>
      {overlay}
    </div>
  )
}

// 大きな見出し（左：見出しと補足、右：操作）
export function LargeTitle({ title, sub, lead, after, actions, className = '' }) {
  return (
    <header className={'sft-lt' + (className ? ' ' + className : '')}>
      <div className="sft-lt-main">
        {lead}
        <div className="sft-lt-text">
          <h1 className="sft-lt-title">{title}</h1>
          {sub && <p className="sft-lt-sub">{sub}</p>}
        </div>
        {after}
      </div>
      {actions && <div className="sft-lt-acts">{actions}</div>}
    </header>
  )
}

// 丸いボタン（アイコンだけ。名前は aria-label と title）
export function RoundBtn({ icon, label, onClick, btnRef, tone = '', disabled, size = '' }) {
  return (
    <button ref={btnRef} type="button" className={'sft-round' + (tone ? ' ' + tone : '') + (size ? ' ' + size : '')}
            onClick={onClick} aria-label={label} title={label} disabled={disabled}>
      {icon}
    </button>
  )
}

// 文字つきの丸いボタン
export function Pill({ icon, children, onClick, tone = '', btnRef, disabled, title, className = '', ...rest }) {
  return (
    <button ref={btnRef} type="button" className={'sft-pill' + (tone ? ' ' + tone : '') + (className ? ' ' + className : '')}
            onClick={onClick} disabled={disabled} title={title} {...rest}>
      {icon}{children != null && <span>{children}</span>}
    </button>
  )
}

// 切り替え（選んだところへ下地がばねで滑る）
export function Segmented({ items, value, onChange, label, className = '' }) {
  const refs = useRef([])
  const thumb = useRef(null)
  const root = useRef(null)
  const [ready, setReady] = useState(false)
  const idx = Math.max(0, items.findIndex((x) => x.id === value))
  const place = useCallback(() => {
    const b = refs.current[idx]
    const t = thumb.current
    if (!b || !t) return
    t.style.width = `${b.offsetWidth}px`
    t.style.transform = `translateX(${b.offsetLeft}px)`
  }, [idx])
  useLayoutEffect(() => {
    place()
    if (!ready) requestAnimationFrame(() => setReady(true))
  }, [place, ready])
  useEffect(() => {
    const ro = typeof ResizeObserver !== 'undefined' ? new ResizeObserver(() => place()) : null
    if (ro && root.current) ro.observe(root.current)
    return () => ro?.disconnect()
  }, [place])
  return (
    <div ref={root} className={'sft-seg' + (ready ? ' ready' : '') + (className ? ' ' + className : '')} role="tablist" aria-label={label}>
      <span ref={thumb} className="sft-seg-thumb" aria-hidden="true" />
      {items.map((it, i) => (
        <button key={it.id} ref={(el) => { refs.current[i] = el }} type="button" role="tab" data-ux={`seg.${it.id}`}
                aria-selected={i === idx} className={'sft-seg-btn' + (i === idx ? ' on' : '')}
                onClick={() => onChange(it.id)}>
          {it.icon}<span>{it.label}</span>
        </button>
      ))}
    </div>
  )
}

// 「…」メニュー：押したボタンの位置から、ばねで広がる小さな一覧
// items: [{ id, label, icon, onClick, sub, tone: 'danger', divider }]
export function Menu({ items, label = 'ほかの操作', icon, text, tone = '', btnRef: outerRef }) {
  const [open, setOpen] = useState(false)
  const [pos, setPos] = useState(null)
  const innerRef = useRef(null)
  const btn = outerRef || innerRef
  const pop = useRef(null)
  const toggle = () => {
    if (open) { setOpen(false); return }
    const r = btn.current?.getBoundingClientRect()
    if (r) {
      const right = Math.max(8, window.innerWidth - r.right)
      setPos({ top: r.bottom + 8, right, maxH: Math.max(200, window.innerHeight - r.bottom - 24) })
    }
    setOpen(true)
  }
  useEffect(() => {
    if (!open) return undefined
    const onDown = (e) => {
      if (pop.current?.contains(e.target) || btn.current?.contains(e.target)) return
      setOpen(false)
    }
    const onKey = (e) => { if (e.key === 'Escape') { e.stopPropagation(); setOpen(false) } }
    window.addEventListener('pointerdown', onDown, true)
    window.addEventListener('keydown', onKey, true)
    return () => { window.removeEventListener('pointerdown', onDown, true); window.removeEventListener('keydown', onKey, true) }
  }, [open, btn])
  useEffect(() => { if (open) pop.current?.querySelector('button')?.focus({ preventScroll: true }) }, [open])
  return (
    <>
      {text ? (
        <Pill btnRef={btn} tone={tone} icon={icon || <IconEllipsis />} onClick={toggle} aria-haspopup="menu" aria-expanded={open}>{text}</Pill>
      ) : (
        <button ref={btn} type="button" className={'sft-round' + (tone ? ' ' + tone : '')} onClick={toggle}
                aria-label={label} title={label} aria-haspopup="menu" aria-expanded={open}>
          {icon || <IconEllipsis />}
        </button>
      )}
      {open && pos && (
        <div ref={pop} className="sft sft-menu" role="menu" aria-label={label}
             style={{ top: pos.top, right: pos.right, maxHeight: pos.maxH }}>
          {items.filter(Boolean).map((it, i) => it.divider ? <div key={'d' + i} className="sft-menu-div" /> : (
            <button key={it.id || it.label} type="button" role="menuitem"
                    className={'sft-menu-item' + (it.tone ? ' ' + it.tone : '')} style={{ '--i': i }}
                    onClick={() => { setOpen(false); it.onClick?.() }} disabled={it.disabled}>
              <span className="sft-menu-text">{it.label}{it.sub && <span>{it.sub}</span>}</span>
              {it.icon && <span className="sft-menu-ic">{it.icon}</span>}
            </button>
          ))}
        </div>
      )}
    </>
  )
}

// 下から出るシート（ホームと同じ部品。押したボタンの位置から開き、下へ引っぱると閉じる）
export function SoftSheet({ open, onClose, originRef, title, wide = false, children }) {
  return (
    <div className="sft sft-host">
      <Sheet open={open} onClose={onClose} originRef={originRef} title={title} wide={wide}>
        <div className="sft-sheet-body">{children}</div>
      </Sheet>
    </div>
  )
}

// 「設定」アプリ風のまとまり（見出し＋丸い面の中に行）
export function Group({ title, aside, foot, children, className = '' }) {
  return (
    <section className={'sft-group' + (className ? ' ' + className : '')}>
      {(title || aside) && <h3 className="sft-gt"><span>{title}</span>{aside != null && <span>{aside}</span>}</h3>}
      <div className="sft-gl">{children}</div>
      {foot && <p className="sft-gf">{foot}</p>}
    </section>
  )
}

// まとまりの中の 1 行。onClick があればボタン
export function Row({ icon, iconColor, lead, title, sub, right, chevron, onClick, selected, className = '', btnRef, ...rest }) {
  const Tag = onClick ? 'button' : 'div'
  return (
    <Tag ref={btnRef} type={onClick ? 'button' : undefined} onClick={onClick}
         className={'sft-row' + (onClick ? ' is-btn' : '') + (selected ? ' is-sel' : '') + (className ? ' ' + className : '')}
         aria-current={selected || undefined} {...rest}>
      {icon && <span className="sft-ic" style={iconColor ? { '--ic': iconColor } : undefined}>{icon}</span>}
      {lead && <span className="sft-row-lead">{lead}</span>}
      <span className="sft-row-body">
        <span className="sft-row-title">{title}</span>
        {sub && <span className="sft-row-sub">{sub}</span>}
      </span>
      {right != null && right !== false && <span className="sft-row-right">{right}</span>}
      {chevron && <IconChevronRight className="sft-row-chev" />}
    </Tag>
  )
}

// 余白で区切る見出しつきのひとまとまり（箱にしない）
export function Section({ title, aside, children, className = '' }) {
  return (
    <section className={'sft-sec' + (className ? ' ' + className : '')}>
      {(title || aside) && <h2 className="sft-sec-title"><span>{title}</span>{aside != null && <span>{aside}</span>}</h2>}
      {children}
    </section>
  )
}

// 状態の小さなカプセル（意味の色の薄い背景＋その色の文字）
export function Capsule({ tone = '', children }) {
  return <span className={'sft-cap' + (tone ? ' ' + tone : '')}>{children}</span>
}

export function Note({ children, className = '' }) {
  return <p className={'sft-note' + (className ? ' ' + className : '')}>{children}</p>
}

// その他から開いた画面の見出し（左上の戻る＋大きな見出し）。戻るはブラウザの戻る・Esc と同じ
export function SubHeader({ title, backLabel, onBack }) {
  return (
    <>
      <div className="sft-subbar">
        <button type="button" className="sft-back" data-ux="sub.back" onClick={onBack} aria-label="戻る">
          <IconChevronLeft />{backLabel || '戻る'}
        </button>
      </div>
      <h1 className="sft-subtitle">{title}</h1>
    </>
  )
}
