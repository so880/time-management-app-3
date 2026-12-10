// 設定 › 操作の記録（UX ログ。2026-12-03。docs/UXLOG.md）
// 押した所・カーソルの位置などを PC の中のファイルに記録し、その他 › 操作の記録 で使いにくい所を見る。
// 既定はオフ。オン・オフ・記録を消すのはいつでもできる（PC の中からだけ）
import { useEffect, useState } from 'react'
import * as api from '../../api.js'
import { confirmDialog } from '../../lib/confirm.js'
import { useAsyncAction } from '../../lib/useAsyncAction.js'

export default function UxLogSection({ showToast, onSettingsChange }) {
  const [cfg, setCfg] = useState(null)
  const [runAction, busy] = useAsyncAction(showToast)
  useEffect(() => { api.getUxConfig().then(setCfg).catch(() => {}) }, [])

  if (!cfg) return <div className="caption">読み込み中…</div>
  const toggle = async () => {
    const r = await runAction(() => api.setUxConfig(!cfg.enabled), cfg.enabled ? '操作の記録をオフにしました' : '操作の記録をオンにしました')
    if (r.ok) {
      setCfg({ ...cfg, enabled: r.value.enabled, accepting: r.value.enabled })
      window.dispatchEvent(new Event('fc-uxlog-config'))   // lib/uxlog.js がすぐ読み直す
      api.getSettings().then(onSettingsChange).catch(() => {})   // 設定の行・その他の面の「オン／オフ」も合わせる
    }
  }
  const wipe = async () => {
    if (!await confirmDialog('操作の記録を全部消しますか？（元に戻せません）')) return
    const r = await runAction(() => api.deleteUxLogs(), '操作の記録を消しました')
    if (r.ok) window.dispatchEvent(new Event('fc-uxlog-config'))
  }
  return (
    <div>
      <div className="caption u-mb8">
        画面のどこを押したか・カーソルの位置・押してから反応までの時間・連打・エラーを、この PC の中のファイル（backend\data\uxlog）にだけ記録します。
        外へは送りません。打った文字・合言葉の欄・画面に出ている文（やること・習慣・予定・メモの名前、家計の金額など）は記録しません。
        部品は決まった名前と種類だけで見分けます。{cfg.keep_days} 日より古い記録は自動で消します。
        見るのは その他 › 操作の記録 です。
      </div>
      <div className="caption u-mb8">※ 記録そのものが「何時にどの画面で何をしたか」という使い方を表します。</div>
      <div className="edit-row">
        <button type="button" className="small" data-ux="uxlog.toggle" disabled={busy} onClick={toggle}>{cfg.enabled ? 'オフにする' : 'オンにする'}</button>
        <span className="caption">いま：{cfg.enabled ? 'オン' : 'オフ'}</span>
        <button type="button" className="small" data-ux="uxlog.delete" disabled={busy} onClick={wipe}>記録を全部消す</button>
      </div>
    </div>
  )
}
