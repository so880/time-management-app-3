// ⏱ 自動のタイマーの保留（何をしていたか答える前の自動の計測）の一覧。ホームに、答え待ちがあるときだけ出す。
// 小窓の吹き出しと同じ答え（勉強／今日の習慣／勉強ではなかった）。答えるまでは何にも数えない（解放の判定にも入らない）。
// その日のうちに答えなかった分は数えない。スマホ（Tailscale）からは答えられない（本体が 403）
import { useState } from 'react'
import * as api from '../../api.js'
import { usePolling } from '../../lib/usePolling.js'
import { useAsyncAction } from '../../lib/useAsyncAction.js'
import { answerChoices, answerText, pendingNote, pendingTitle } from '../../lib/autotimer.js'

const POLL_MS = 15000

export default function AutoTimerPending({ showToast, onAnswered, className = '' }) {
  const [data, setData] = useState(null)
  const [runAction, busy] = useAsyncAction(showToast)

  const load = (isAlive = () => true) => api.getAutoTimerPending()
    .then((d) => { if (isAlive()) setData(d) })
    .catch(() => { /* 次の読み込みで直る */ })
  usePolling(load, POLL_MS, [], { refreshOn: ['fc-widget-stopped', 'fc-widget-changed'], onVisible: true })

  const pending = data?.pending ?? []
  if (pending.length === 0) return null
  const choices = answerChoices(data.habits)

  const answer = async (p, c) => {
    const r = await runAction(() => api.answerAutoTimer(p.id, c.choice, c.habit), (res) => answerText(c.choice, c.habit, res))
    if (r.ok) {
      await load()
      onAnswered?.()
    }
  }

  return (
    <section className={'auto-pend ' + className} aria-label="自動の計測：答え待ち">
      <div className="auto-pend-head">
        <strong>自動の計測：何をしていましたか</strong>
        <span className="auto-pend-sub">答えるまで数えません（今日のうちに）</span>
      </div>
      <ul className="auto-pend-list">
        {pending.map((p) => (
          <li key={p.id} className="auto-pend-item">
            <div className="auto-pend-time">{pendingTitle(p)}</div>
            <div className="auto-pend-note">{pendingNote(p)}</div>
            <div className="auto-pend-acts">
              {choices.map((c) => (
                <button type="button" key={c.key} disabled={busy}
                        className={'auto-pend-btn' + (c.choice === 'study' ? ' primary' : c.choice === 'no' ? ' quiet' : '')}
                        onClick={() => answer(p, c)}>{c.label}</button>
              ))}
            </div>
          </li>
        ))}
      </ul>
    </section>
  )
}
