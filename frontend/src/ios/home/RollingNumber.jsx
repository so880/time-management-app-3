// 変わった数字だけが下から転がって入れ替わる表示（タイマー・残りの件数）。最初の表示では動かさない
// 読み上げには、1 文字ずつの見た目（aria-hidden）ではなく、隠した値の文字（u-sr）を読ませる
import { useEffect, useState } from 'react'

export default function RollingNumber({ value, className = '' }) {
  const [ready, setReady] = useState(false)
  useEffect(() => { setReady(true) }, [])
  const chars = String(value).split('')
  return (
    <span className={'hd-roll' + (className ? ' ' + className : '')}>
      <span className="u-sr">{String(value)}</span>
      {chars.map((c, i) => (/\d/.test(c)
        ? <span key={`${chars.length - i}-${c}`} className={'hd-roll-d' + (ready ? ' anim' : '')} aria-hidden="true">{c}</span>
        : <span key={`${chars.length - i}-s`} className="hd-roll-s" aria-hidden="true">{c}</span>))}
    </span>
  )
}
