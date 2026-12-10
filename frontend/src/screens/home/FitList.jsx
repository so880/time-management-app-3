// 面の中の行を、入る分だけ出す（2026-12-07 依頼者の決定：ホームはスクロールしなくて済むこと）
// - 面の中にスクロールを出さない。入らない行は出さず、最後に「ほか ○件 ›」を出す（隠れた行があることが必ず分かる）
// - 並べる順（締め切りの近い順・未完了を先）は呼び出し側が決める。ここは前から入る分だけ出す
// - 子は行（HomeRow など）と見出し。見出しは head で渡す（数えない・最後に見出しだけが残るなら出さない）
// - 大きさが変わったら測り直す（ResizeObserver）。狭い画面（スマホ）は高さが決まっていないので全部出る
import { Children, useLayoutEffect, useRef, useState } from 'react'

const MORE_H = 30   // 「ほか ○件 ›」の高さ（行の間を含む）

// 見出し（数えない）
export function FitHead({ children }) {
  return children
}

export default function FitList({ children, onMore, ux }) {
  const items = Children.toArray(children).filter(Boolean)
  const ref = useRef(null)
  const [height, setHeight] = useState(0)
  const sig = `${items.map((c) => c.key).join('|')}#${height}`
  const [fit, setFit] = useState({ sig: '', n: items.length })
  const n = fit.sig === sig ? fit.n : items.length

  useLayoutEffect(() => {
    const el = ref.current
    if (!el || typeof ResizeObserver === 'undefined') return undefined
    const ro = new ResizeObserver(() => setHeight(el.clientHeight))
    ro.observe(el)
    return () => ro.disconnect()
  }, [])

  // 全部出した描画で測り、入らなければ入る分の数を決める（描く前に直すので、ちらつかない）
  useLayoutEffect(() => {
    if (fit.sig === sig) return
    const el = ref.current
    if (!el) return
    const limit = el.clientHeight
    if (el.scrollHeight <= limit + 1) { setFit({ sig, n: items.length }); return }
    const kids = [...el.children].filter((c) => c.dataset.fitItem !== undefined)
    let k = 0
    for (const c of kids) {
      if (c.offsetTop + c.offsetHeight > limit - MORE_H) break
      k++
    }
    while (k > 0 && kids[k - 1].dataset.fitItem === 'head') k--   // 見出しだけが最後に残らないように
    setFit({ sig, n: k })
  }, [sig, fit.sig, items.length])

  const shown = items.slice(0, n)
  const hidden = items.slice(n).filter((c) => c.type !== FitHead).length
  return (
    <div ref={ref} className="h2-fit">
      {shown.map((c) => (
        <div key={c.key} data-fit-item={c.type === FitHead ? 'head' : 'row'}>{c}</div>
      ))}
      {hidden > 0 && (
        <button type="button" className="h2-fit-more hd-press" data-ux={ux} onClick={onMore}>ほか {hidden}件 ›</button>
      )}
    </div>
  )
}
