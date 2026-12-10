// 完了の丸（押すと弾ける：丸が縮んでばねで戻り、まわりに粒と輪が散る。2026-12-07 依頼者の決定 9）
// onPress が false を返した（確認でやめた）ときは弾けない。弾けるのは CSS だけ（styles/home-next.css の .h2-ck）。
// onPress には押したボタン（要素）を渡す。シートの行のように、確認の画面で送れたあとに弾けるものは false を返し、
// 送れたときに BurstAt をその場所に出す（DeadlinePane）
// 「動きを減らす」設定では弾けない（CSS の prefers-reduced-motion で止める）
import { useEffect, useRef } from 'react'
import { IconCheck } from './icons.jsx'

const POP_MS = 800   // 弾けたあと、元の丸に戻すまで（粒が消えるのは 0.75 秒）
const COLORS = ['#30D158', '#FFD60A', '#0A84FF', '#FF9F0A', '#BF5AF2', '#64D2FF']
const SPARKS = Array.from({ length: 12 }, (_, k) => ({ a: k * 30 + (k % 2 ? 8 : -6), c: COLORS[k % COLORS.length] }))

function Burst() {
  return (
    <span className="h2-burst" aria-hidden="true">
      <b />
      {SPARKS.map((s) => <i key={s.a} style={{ '--a': `${s.a}deg`, '--c': s.c }} />)}
    </span>
  )
}

// 押した丸の場所（rect：getBoundingClientRect）に、完了の弾けだけを重ねて出す（行が消えたあとでも見える）
export function BurstAt({ rect }) {
  if (!rect) return null
  return (
    <span className="h2-ck pop h2-burst-at" aria-hidden="true" data-ux-auto=""
          style={{ left: rect.left, top: rect.top, width: rect.width, height: rect.height }}>
      <IconCheck />
      <Burst />
    </span>
  )
}

export default function DoneButton({ onPress, label, ux, disabled = false, title }) {
  const ref = useRef(null)
  const timer = useRef(0)
  useEffect(() => () => clearTimeout(timer.current), [])
  const pop = () => {
    const el = ref.current
    if (!el) return
    el.classList.remove('pop')
    void el.offsetWidth   // 続けて押しても最初から弾ける
    el.classList.add('pop')
    clearTimeout(timer.current)
    timer.current = setTimeout(() => ref.current?.classList.remove('pop'), POP_MS)
  }
  const onClick = async () => {
    const r = await onPress?.(ref.current)
    if (r !== false) pop()
  }
  return (
    <button ref={ref} type="button" className="h2-rb h2-ck hd-press" data-ux={ux} aria-label={label} title={title}
            disabled={disabled} onClick={onClick}>
      <IconCheck />
      <Burst />
    </button>
  )
}
