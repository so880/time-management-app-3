// 画面の幅などのメディアクエリ（変わったら再描画）
import { useEffect, useState } from 'react'

export function useMedia(query) {
  const get = () => typeof window !== 'undefined' && !!window.matchMedia && window.matchMedia(query).matches
  const [on, setOn] = useState(get)
  useEffect(() => {
    if (!window.matchMedia) return undefined
    const mq = window.matchMedia(query)
    const h = () => setOn(mq.matches)
    mq.addEventListener('change', h)
    return () => mq.removeEventListener('change', h)
  }, [query])
  return on
}

// ほかのタブ（今日・カレンダー・マネー・その他）で 2 列にする幅
export const WIDE = '(min-width: 1000px)'
