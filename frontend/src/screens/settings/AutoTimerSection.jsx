// 設定 › 自動のタイマー（2026-11-19 依頼者の決定）
// カメラ（席にいて画面に向かっている・スマホ／深くもたれた姿勢ではない）と PC の様子（ゲーム・動画サイトが開いていない）から、
// 勉強のタイマーを自動で始め・止める。止めた分は、何をしていたか答えるまで数えない。
// オフにするのは数えられる時間が減るだけなので、いつでもできる（既定はオン）
import { useState } from 'react'
import * as api from '../../api.js'
import { usePolling } from '../../lib/usePolling.js'
import { useAsyncAction } from '../../lib/useAsyncAction.js'
import { recentText } from '../../lib/autotimer.js'

export default function AutoTimerSection({ showToast }) {
  const [st, setSt] = useState(null)
  const [recent, setRecent] = useState([])
  const [runAction, busy] = useAsyncAction(showToast)

  usePolling((isAlive) => Promise.all([api.getAutoTimerStatus(), api.getAutoTimerPending()])
    .then(([s, p]) => { if (isAlive()) { setSt(s); setRecent(p.recent ?? []) } })
    .catch(() => { /* 次の読み込みで直る */ }), 10000, [])

  if (!st) return <div className="caption">読み込み中…</div>
  const r = st.rules ?? {}
  const toggle = async () => {
    const res = await runAction(() => api.setAutoTimerConfig(!st.enabled), st.enabled ? '自動のタイマーをオフにしました' : '自動のタイマーをオンにしました')
    if (res.ok) setSt({ ...st, enabled: res.value.enabled })
  }
  return (
    <div className="auto-set">
      <div className="caption u-mb8">
        席にいて画面に向かっている分が{r.start_min ?? 2}分続き、スマホ・深くもたれた姿勢と判定されておらず、
        ゲームと動画サイト（YouTube など制限のサイト）が開いていなければ、小窓のタイマーを自動で始めます（開始はその分の始めにさかのぼります）。
        席を離れた（{r.away_stop_min ?? 3}分）・スマホを{r.phone_stop_min ?? 2}分見ていた・ゲームや動画サイトを開いた、で止め、
        小窓とホームで「何をしていましたか」を聞きます。答えるまでは何にも数えません。今日のうちに答えなかった分と、
        {r.min_pending_min ?? 5}分より短い分は数えません。自動の計測を手で止めたあとは{r.cooldown_min ?? 20}分、自動では始めません。
        手で始めたタイマーも、ゲームを開くと止まります（それまでの分は記録します）。
      </div>
      <div className="edit-row">
        <button type="button" className="small" disabled={busy} onClick={toggle}>{st.enabled ? 'オフにする' : 'オンにする'}</button>
        <span className="caption">いま：{st.enabled ? 'オン' : 'オフ'}{st.status?.text ? `・${st.status.text}` : ''}</span>
      </div>
      {recent.length > 0 && (
        <ul className="auto-recent">
          {recent.map((p) => <li key={p.id} className="caption">{recentText(p)}</li>)}
        </ul>
      )}
    </div>
  )
}
