// ホーム（案A）の右の面の行：左に印、真ん中に名前・補足・1日あたりの行、右に押せる丸（開始・完了）
// 見た目は styles/home-next.css の .h2-row。表示されるときは少しずつ順に浮かび上がる（i）
import { fmtMinJa } from '../../lib/format.js'

export function Dot({ kind = 'open', label }) {
  return <span className={'h2-dot' + (kind === 'half' ? ' half' : kind === 'ok' ? ' ok' : '')} role={label ? 'img' : undefined}
               aria-label={label} aria-hidden={label ? undefined : 'true'} />
}

// 「今日は 2時間 ▬▬ 数えた 25分・残り 6時間 ÷ 3日」／出せないときは理由（lib/sheet.js perDayView）
export function PerDayLine({ v, green = false }) {
  if (!v) return null
  if (v.note) return <div className="h2-pd"><span className="h2-dim">{v.note}</span></div>
  return (
    <div className="h2-pd">
      {v.label} <b className="h2-num">{fmtMinJa(v.minutes)}</b>
      {v.ratio != null && (
        <span className={'h2-bar' + (green ? ' green' : '')} aria-hidden="true" data-ux-auto="">
          <i style={{ width: `${Math.round(v.ratio * 100)}%` }} />
        </span>
      )}
      {v.rest && <span className="h2-dim">{v.rest}</span>}
    </div>
  )
}

export default function HomeRow({ lead, title, sub, pd, tone = '', done = false, acts, i = 0, className = '', as: Tag = 'div' }) {
  return (
    <Tag className={'h2-row' + (tone ? ` tone-${tone}` : '') + (done ? ' is-done' : '') + (className ? ' ' + className : '')}
         style={{ '--i': i }}>
      {lead}
      <div className="h2-row-body">
        <div className="h2-row-t">{title}</div>
        {sub && <div className="h2-row-s">{sub}</div>}
        {pd}
      </div>
      {acts && <div className="h2-row-acts">{acts}</div>}
    </Tag>
  )
}
