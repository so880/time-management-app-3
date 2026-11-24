// 設定 › スマホから使う（Tailscale。docs/PHONE.md）
// - PC の Tailscale の名前（〜.ts.net）と、使ってよい Tailscale のアカウントを決めて、オン／オフする
// - 名前・アカウントは PC の Tailscale から読んだものを最初から入れる（GET /api/remote/info の tailscale）
// - オンにする・名前やアカウントを変えるのは、制限中はできない（本体が 423）。オフにするのはいつでも
// - Tailscale Serve（画面を tailnet に出す）は scripts\setup_tailscale.bat。オンなら起動のたびに launcher が出し直す
import { useCallback, useEffect, useState } from 'react'
import * as api from '../../api.js'
import { useAsyncAction } from '../../lib/useAsyncAction.js'

export default function RemoteSection({ showToast }) {
  const [info, setInfo] = useState(null)
  const [host, setHost] = useState('')
  const [login, setLogin] = useState('')
  const [runAction, busy] = useAsyncAction(showToast)

  const apply = useCallback((r) => {
    setInfo((prev) => (r.tailscale?.checked || !prev ? r : { ...r, tailscale: prev.tailscale }))
    setHost(r.host || r.tailscale?.host || '')
    setLogin(r.allowed_login || r.tailscale?.login || '')
  }, [])
  useEffect(() => { api.getRemoteInfo(true).then(apply).catch(() => {}) }, [apply])

  const save = async (enabled, okMsg) => {
    const r = await runAction(() => api.setRemoteConfig({ enabled, host: host.trim(), allowed_login: login.trim() }), okMsg)
    if (r.ok) apply(r.value)
  }

  if (!info) return <div className="caption">読み込み中…</div>
  if (info.remote) return <div className="caption">この設定は PC の画面でだけ変えられます。</div>
  const ts = info.tailscale || {}
  return (
    <div className="remote-set">
      <div className="caption u-mb8">
        iPhone・iPad から、この PC のアプリを開けるようにします（Tailscale：自分の端末だけの私的なネットワーク。インターネットには公開しません）。
        スマホからできるのは、見ることと、タイマーの開始・停止（習慣は PC の前で）・ルーレット・起きた／寝たの記録だけです。
        設定の変更・解除の申請はできません。
      </div>
      {ts.checked && !ts.installed && (
        <div className="caption u-mb8">
          この PC に Tailscale が見つかりません。手順は docs\PHONE.md（winget install --id Tailscale.Tailscale -e）。
        </div>
      )}
      <div className="edit-row">
        <span style={{ minWidth: 96 }}>PC の名前</span>
        <input type="text" value={host} placeholder="desktop-xxxx.tailxxxx.ts.net" aria-label="PC の Tailscale の名前"
               onChange={(e) => setHost(e.target.value)} style={{ flex: 1, minWidth: 200 }} />
      </div>
      <div className="edit-row">
        <span style={{ minWidth: 96 }}>アカウント</span>
        <input type="text" value={login} placeholder="Tailscale にログインしたメールアドレス" aria-label="使ってよい Tailscale のアカウント"
               onChange={(e) => setLogin(e.target.value)} style={{ flex: 1, minWidth: 200 }} />
      </div>
      <div className="edit-row u-mt10">
        {info.enabled
          ? <button type="button" className="small" disabled={busy} onClick={() => save(false, 'スマホからの接続をオフにしました')}>オフにする</button>
          : <button type="button" className="small" disabled={busy || !host.trim() || !login.trim()}
                    onClick={() => save(true, 'スマホからの接続をオンにしました')}>オンにする</button>}
        {info.enabled && (
          <button type="button" className="small" disabled={busy} onClick={() => save(true, '保存しました')}>名前・アカウントを保存</button>
        )}
      </div>
      <div className="caption">
        {info.enabled ? <>オン：スマホで <strong>{info.url}</strong> を開いてください（Tailscale をオンにした状態で）。</> : 'オフ：スマホからは開けません。'}
        {!info.can_change && ' 制限中は、オンにする・名前やアカウントを変えることはできません（オフにするのはいつでもできます）。'}
      </div>
    </div>
  )
}
