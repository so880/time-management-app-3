// Google 連携の設定の「シート（Google スプレッドシート）」の欄（GcalSection.jsx の中。2026-12-03 第2段階）
// - Apps Script の版（古いときは貼り直しの案内）・シートの状態（最後に読んだ時刻・エラー）・送信待ちの数
// - 1日あたりの必要時間の上限（分）：シートのスクリプト プロパティに書く。制限中は本体が 423（Google 連携の変更と同じ）
import { useEffect, useState } from 'react'
import * as api from '../../api.js'
import { fetchedText, stateText } from '../../lib/sheet.js'
import { useAsyncAction } from '../../lib/useAsyncAction.js'

const CAP_MIN = 10    // 本体の sheet_sync.CAP_RANGE と同じ
const CAP_MAX = 600

export default function GcalSheetPart({ gasVersion, showToast }) {
  const [view, setView] = useState(null)
  const [cap, setCap] = useState('')
  const [run, busy] = useAsyncAction(showToast)
  useEffect(() => {
    let alive = true
    api.getSheetView().then((v) => {
      if (!alive) return
      setView(v)
      setCap((c) => (c === '' && v.cap_min != null ? String(v.cap_min) : c))
    }).catch(() => {})
    return () => { alive = false }
  }, [])

  if (!view) return null
  const version = view.gas_version || gasVersion || ''
  const old = view.state === 'old_gas'
  const n = Number(cap)
  const capOk = Number.isInteger(n) && n >= CAP_MIN && n <= CAP_MAX
  const reload = () => run(async () => setView(await api.refreshSheet()), '', 'シートを読めませんでした')
  const saveCap = () => run(async () => {
    const r = await api.setSheetCap(n)
    setView(await api.getSheetView())
    return r
  }, (r) => `1日の上限を ${r.cap_min}分にしました`)

  return (
    <div className="u-mt10">
      <div className="caption">📊 シート（Google スプレッドシート）</div>
      <div className={old || ['error', 'token'].includes(view.state) ? 'warn-box' : 'info-box'}>
        <div className="caption">
          Apps Script の版：{version || '不明'}{view.min_gas_version ? `（シートには ${view.min_gas_version} 以降が要ります）` : ''}
        </div>
        {old && <div>⚠️ Apps Script を貼り直して、デプロイを新しい版にしてください（手順は docs/SHEET_SETUP.md）</div>}
        <div className="caption">{fetchedText(view)}{view.outbox_count > 0 ? `・送信待ち ${view.outbox_count} 件` : ''}</div>
        {stateText(view) && <div className="caption">{stateText(view)}</div>}
      </div>
      <div className="edit-row">
        <button type="button" className="small" data-ux="gcal.sheet-reload" disabled={busy} onClick={reload}>🔄 シートを読み直す</button>
        <label>1日の上限（分）：
          <input type="number" min={CAP_MIN} max={CAP_MAX} value={cap} style={{ width: 80 }} aria-label="1日あたりの必要時間の上限（分）"
                 onChange={(e) => setCap(e.target.value)} />
        </label>
        <button type="button" className="small" data-ux="gcal.sheet-cap-save" disabled={busy || !capOk || !view.can_write || n === view.cap_min}
                onClick={saveCap}>保存</button>
      </div>
      <div className="caption">
        1日あたりの必要時間（残りの目安 ÷ 締切までの日数）がこの分数を超えるやることは、締め切りが近いもの（1段目）に入ります。
        制限中は変えられません。
      </div>
    </div>
  )
}
