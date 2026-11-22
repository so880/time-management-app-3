// 古い返事を捨てる
// 日付や月を素早く切り替えると、前に頼んだ分の返事があとから届いて、表示が前の日に戻ることがある。
// 頼むたびに begin() を呼び、返事を反映する前に isLatest() を確かめる（画面を閉じたあとの返事も捨てる）
//   const begin = useLatestRequest()
//   const isLatest = begin()
//   api.getX(date).then((x) => { if (isLatest()) setX(x) })
import { useCallback, useEffect, useRef } from 'react'

export function useLatestRequest() {
  const seq = useRef(0)
  useEffect(() => {
    const s = seq
    return () => { s.current += 1 }
  }, [])
  return useCallback(() => {
    seq.current += 1
    const mine = seq.current
    return () => mine === seq.current
  }, [])
}
