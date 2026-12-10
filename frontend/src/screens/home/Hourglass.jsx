// 計測中の砂時計（SVG と CSS だけ。styles/home-next.css の .hg）。2026-12-07 依頼者の決定 9
// running：上の砂が減って下に溜まり、落ちる筋が流れ、最後にくるっと返る（8 秒でひと回り）。止まっているときは動かない。
// 「動きを減らす」設定では止める（CSS の prefers-reduced-motion）。自分で動く部品なので data-ux-auto を付ける
import { useId } from 'react'

export default function Hourglass({ running = false, width = 50, height = 84, className = '' }) {
  const id = useId().replace(/:/g, '')
  return (
    <svg className={'hg' + (running ? ' run' : '') + (className ? ' ' + className : '')} width={width} height={height}
         viewBox="0 0 60 100" aria-hidden="true" data-ux-auto="">
      <defs>
        <clipPath id={`${id}t`}><path d="M11 8 C11 33, 27 42, 28.5 50 L31.5 50 C33 42, 49 33, 49 8 Z" /></clipPath>
        <clipPath id={`${id}b`}><path d="M28.5 50 C27 58, 11 67, 11 92 L49 92 C49 67, 33 58, 31.5 50 Z" /></clipPath>
      </defs>
      <g clipPath={`url(#${id}t)`}><rect className="hg-sand hg-top" x="0" y="16" width="60" height="40" /></g>
      <g clipPath={`url(#${id}b)`}><rect className="hg-sand hg-bot" x="0" y="58" width="60" height="40" /></g>
      {running && <line className="hg-stream" x1="30" y1="49" x2="30" y2="91" />}
      <path className="hg-frame" d="M10 8 C10 34, 27 42, 27 50 C27 58, 10 66, 10 92 M50 8 C50 34, 33 42, 33 50 C33 58, 50 66, 50 92" />
      <rect className="hg-cap" x="5" y="3" width="50" height="5" rx="2.5" />
      <rect className="hg-cap" x="5" y="92" width="50" height="5" rx="2.5" />
    </svg>
  )
}
