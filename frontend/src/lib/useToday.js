// 今日の日付（'YYYY-MM-DD'）。日付が変わったら（0:00 を過ぎたら）描き直す
// 画面を開いたまま夜をまたいでも、「今日」「今月」が前の日のままにならないように
import { useEffect, useState } from 'react'
import { ymd } from './format.js'

// 次の 0:00 までのミリ秒（少し遅らせて、境目の直前で読まないようにする）
function msToMidnight(now = new Date()) {
  const next = new Date(now)
  next.setHours(24, 0, 0, 0)
  return Math.max(1000, next - now + 500)
}

export function useToday() {
  const [today, setToday] = useState(() => ymd())
  useEffect(() => {
    let t = 0
    const arm = () => {
      t = setTimeout(() => { setToday(ymd()); arm() }, msToMidnight())
    }
    arm()
    // スリープから戻ったとき（タイマーが遅れる）も合わせる
    const onVisible = () => { if (document.visibilityState === 'visible') setToday(ymd()) }
    document.addEventListener('visibilitychange', onVisible)
    return () => { clearTimeout(t); document.removeEventListener('visibilitychange', onVisible) }
  }, [])
  return today
}
