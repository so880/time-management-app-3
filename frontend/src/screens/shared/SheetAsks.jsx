// シートのやることの問い（今日の分が終わった・締切が今日か過ぎているものを記録した）。AutoTimerPending と同じ形の札。
// 「全部終わった」→ 完了のシートを開く／「まだ」→ 今日はもう聞かない。答えは PC の中からだけ（スマホのホームからは 403）
import * as api from '../../api.js'
import { askText } from '../../lib/sheet.js'
import { useAsyncAction } from '../../lib/useAsyncAction.js'

export default function SheetAsks({ view, setView, showToast, onOpenComplete, className = '' }) {
  const [run, busy] = useAsyncAction(showToast)
  const asks = view?.asks ?? []
  if (asks.length === 0) return null
  const answer = async (a, ans) => {
    const r = await run(() => api.answerSheetAsk(a.id, ans), ans === 'not_yet' ? '今日はもう聞きません' : '')
    if (!r.ok) return
    setView?.((v) => (v ? { ...v, asks: (v.asks ?? []).filter((x) => x.id !== a.id) } : v))
    if (ans === 'all_done') onOpenComplete?.({ id: a.id, name: a.name })
  }
  return (
    <section className={'auto-pend sheet-ask ' + className} aria-label="シートのやること：問い">
      <div className="auto-pend-head">
        <strong>シートのやること</strong>
        <span className="auto-pend-sub">答えるまで完了にはしません</span>
      </div>
      <ul className="auto-pend-list">
        {asks.map((a) => (
          <li key={a.id} className="auto-pend-item">
            <div className="auto-pend-note sheet-ask-text">{askText(a)}</div>
            <div className="auto-pend-acts">
              <button type="button" className="auto-pend-btn primary" disabled={busy} data-ux="sheet.ask-done"
                      onClick={() => answer(a, 'all_done')}>{a.kind === 'today_min' ? '全部終わった' : '終わった'}</button>
              <button type="button" className="auto-pend-btn" disabled={busy} data-ux="sheet.ask-notyet"
                      onClick={() => answer(a, 'not_yet')}>まだ</button>
            </div>
          </li>
        ))}
      </ul>
    </section>
  )
}
