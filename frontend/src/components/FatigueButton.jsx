// 「疲れた」ボタン（集中モード。小窓は desktop/widget/ の同じボタン）。2026-12-03 依頼者の決定 5
// - 押すと本体（POST /api/fatigue）が、いま計測している項目・始めてからの分・その時点の数えた分を記録する
// - タイマーは止めない（止めるかは本人が別に決める）。記録だけで、制限・数え方には使わない
// - 押したあと undo_sec 秒（本体の fatigue.UNDO_SEC）は「取り消す」を出す（押しまちがいを消す）。一覧は その他 › 疲れた
import { useEffect, useState } from 'react'
import * as api from '../api.js'
import { useAsyncAction } from '../lib/useAsyncAction.js'

export default function FatigueButton({ showToast, className = '' }) {
  const [run, busy] = useAsyncAction(showToast)
  const [last, setLast] = useState(null)   // { id, elapsed_min, until }
  useEffect(() => {
    if (!last) return undefined
    const id = setTimeout(() => setLast(null), Math.max(0, last.until - Date.now()))
    return () => clearTimeout(id)
  }, [last])

  const press = async () => {
    const r = await run(() => api.markFatigue(), '')
    if (r.ok) setLast({ id: r.value.id, elapsed_min: r.value.elapsed_min, until: Date.now() + (r.value.undo_sec ?? 15) * 1000 })
  }
  const undo = async () => {
    if (!last) return
    const r = await run(() => api.deleteFatigue(last.id), '「疲れた」の記録を取り消しました')
    if (r.ok) setLast(null)
  }
  return (
    <div className={'fatigue ' + className}>
      {last ? (
        <>
          <span className="fatigue-note" role="status">疲れたを記録しました（始めてから {last.elapsed_min}分）。タイマーは続いています</span>
          <button type="button" className="small" data-ux="fatigue.undo" onClick={undo} disabled={busy}>取り消す</button>
        </>
      ) : (
        <button type="button" className="small fatigue-btn" data-ux="fatigue.mark" onClick={press} disabled={busy}
                title="どこで疲れたかの記録だけを残します（タイマーは止めません）">😮‍💨 疲れた</button>
      )}
    </div>
  )
}
