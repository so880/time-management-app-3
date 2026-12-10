// ⌨️ キーボード操作（表示中のタブだけ）：←→＝前／次・T＝今へ戻る
// IosShell.jsx が出す fc-key（{ key, tab }）を受けて、そのタブの offset（0＝今日・今月）を動かす
import { useEffect } from 'react'

export function useTabKeys(tab, setOffset) {
  useEffect(() => {
    const h = (e) => {
      if (e.detail?.tab !== tab) return
      if (e.detail.key === 'ArrowLeft') setOffset((o) => o - 1)
      if (e.detail.key === 'ArrowRight') setOffset((o) => o + 1)
      if (e.detail.key === 't' || e.detail.key === 'T') setOffset(0)
    }
    window.addEventListener('fc-key', h)
    return () => window.removeEventListener('fc-key', h)
  }, [tab, setOffset])
}
