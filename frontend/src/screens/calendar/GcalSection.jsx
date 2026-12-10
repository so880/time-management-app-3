// ☁️ Google 連携の設定（カレンダータブの「…」› Google 連携の設定 のシートの中）
// Apps Script 経由で Google カレンダーに反映（スマホでも見られる）・メインカレンダーの読み取り・iPhone の記録の取り込み
import { useCallback, useEffect, useState } from 'react'
import * as api from '../../api.js'
import { confirmDialog } from '../../lib/confirm.js'
import { useAsyncAction } from '../../lib/useAsyncAction.js'
import GcalSheetPart from './GcalSheetPart.jsx'

export default function GcalSection({ settings, onSettingsChange, showToast, onPulled }) {
  const [url, setUrl] = useState(settings.gas_url ?? '')
  // 合言葉は本体から中身が返らない（secrets_set で設定済みかだけ分かる）。入力したときだけ上書きする
  const [token, setToken] = useState('')
  const tokenSet = !!settings.secrets_set?.gas_token
  const [enabled, setEnabled] = useState(!!settings.gcal_enabled)
  const [status, setStatus] = useState(null)
  const [run, busy] = useAsyncAction(showToast)

  const refresh = useCallback(() => {
    api.getGoogleSyncStatus().then(setStatus).catch(() => { /* 未接続時は無視 */ })
  }, [])
  useEffect(() => { refresh() }, [refresh])

  const st = status?.status ?? {}
  // 入力欄が保存済みの値と違うか（違うまま「同期」「読み取り」を押すと、保存してから実行する）
  const dirty = url.trim() !== (settings.gas_url ?? '').trim()
    || token.trim() !== '' || enabled !== !!settings.gcal_enabled
  const saveInputs = async () => {
    onSettingsChange(await api.updateSettings({ gas_url: url.trim(), gas_token: token.trim(), gcal_enabled: enabled }))
    setToken('')
  }
  const saveIfDirty = async () => {
    if (!dirty) return
    await saveInputs()
    showToast('入力内容を保存してから実行します 💾')
  }
  const saveSetting = (changes) => run(async () => onSettingsChange(await api.updateSettings(changes)))
  // 合言葉を新しくする：本体が新しい値を作り、Apps Script の TOKEN_PC とアプリの両方を入れ替える（値は誰も見ない）
  const rotateToken = async () => {
    const yes = await confirmDialog(
      'PC の合言葉を新しくしますか？ 新しい値は本体が作り、Apps Script とアプリの両方を自動で入れ替えます（値は表示しません）。'
      + '制限中は変更できません。Apps Script は 2026-12-03 版以降が必要です。',
      { ok: '新しくする' })
    if (!yes) return
    await run(async () => {
      const r = await api.rotateGasToken()
      refresh()
      return r
    }, (r) => `🔑 合言葉を${r.message}`)
  }

  return (
    <details className="ios-widget u-mt14" open>
      <summary className="w-label u-pointer">
        ☁️ Google連携の設定{status?.configured ? '（設定済み）' : ''}
      </summary>
      <div className="caption u-my6">
        予定・授業・期限つき項目を <strong>Googleカレンダー（FocusCafeカレンダー）</strong>に反映し、
        スマホでも見られるようにします。iPhoneショートカットからの勉強記録の受け取りも同じ設定です。
        初回のセットアップ手順は <strong>docs/SETUP_GOOGLE_SYNC.md</strong>（約5分）を見てください。
      </div>
      <div className="edit-row">
        <input type="text" placeholder="Apps ScriptのウェブアプリURL（.../exec）" value={url} aria-label="Apps Script のウェブアプリ URL"
               className="u-flex1" onChange={(e) => setUrl(e.target.value)} autoComplete="off" />
        <input type="password" placeholder={tokenSet ? '設定済み（変えるときだけ入力）' : '合言葉（トークン）'} aria-label="合言葉（トークン）"
               value={token} autoComplete="new-password"
               style={{ width: 160 }} onChange={(e) => setToken(e.target.value)} />
        <label><input type="checkbox" checked={enabled}
                      onChange={(e) => setEnabled(e.target.checked)} /> 自動同期</label>
      </div>
      {tokenSet && <div className="caption">✅ 合言葉は保存済みです（変えるときだけ入力してください）</div>}
      {tokenSet && (
        <div className="edit-row">
          <button type="button" className="small" disabled={busy} onClick={rotateToken}>🔑 合言葉を新しくする</button>
          <span className="caption">
            {status?.token_pending ? '入れ替えの途中です（もう一度押すと続きを行います）'
              : status?.token_rotated ? `最後に新しくした日時：${status.token_rotated}` : ''}
          </span>
        </div>
      )}
      {/* 何をGoogleカレンダーへ送るか（保存後「今すぐ同期」で反映） */}
      <div className="caption u-mt10">📤 カレンダーに送るもの</div>
      <div className="edit-row u-wrap">
        <label>🎓 授業：
          <select value={settings.gcal_class_mode ?? 'summary'} onChange={(e) => saveSetting({ gcal_class_mode: e.target.value })}>
            <option value="summary">1日1件（例：🎓月曜日課・3コマ）</option>
            <option value="detail">コマごと（時間・教室つき）</option>
            <option value="none">送らない</option>
          </select>
        </label>
        {[['gcal_send_events', '📌 予定'],
          ['gcal_send_assignments', '📌 期限つき項目'],
          ['gcal_send_board', '📋 期限ボード'],
          ['gcal_send_jobs', '💼 就活']].map(([key, label]) => (
          <label key={key}>
            <input type="checkbox" checked={settings[key] ?? true}
                   onChange={(e) => saveSetting({ [key]: e.target.checked })} /> {label}
          </label>
        ))}
      </div>
      <div className="caption">
        📋 期限ボード＝期限のある未完了項目の進捗・期限・メモを「今日」の終日イベント1件にまとめたもの。
        スマホのGoogleカレンダーからいつでも状態を確認できます。
      </div>
      <div className="edit-row">
        <button type="button" className="small" disabled={busy}
                onClick={() => run(async () => { await saveInputs(); refresh() }, 'Google連携の設定を保存しました ✅')}>💾 保存</button>
        <button type="button" className="small" disabled={busy}
                onClick={() => run(async () => {
                  await saveIfDirty()
                  const r = await api.syncGoogleCalendar()
                  refresh()
                  return r
                }, (r) => `📤 ${r.pushed}件を同期しました（${r.range}）`)}>{busy ? '同期中…' : '📤 今すぐ同期'}</button>
        <button type="button" className="small" disabled={busy}
                onClick={() => run(async () => {
                  await saveIfDirty()
                  const r = await api.pullGoogleCalendar()
                  refresh()
                  onPulled?.()
                  return r
                }, (r) => `📥 Googleカレンダー「${r.calendar}」から${r.pulled}件を読み取りました`)}>📥 Googleの予定を今すぐ読み取る</button>
        <button type="button" className="small" disabled={busy}
                onClick={() => run(() => api.importPhoneRecords(),
                  (r) => (r.added > 0 ? `📱 スマホの記録を${r.added}件取り込みました` : '📱 新しいスマホ記録はありません'))}>📱 iPhone記録を取り込む</button>
      </div>
      {status && (
        <div className="caption">
          💾 保存済み：URL 末尾 <code>{status.url_tail || '（未設定）'}</code>／合言葉 {status.token_len} 文字
          {dirty && <strong className="warn-text">　⚠ 入力欄が保存済みと違います（保存を押すか、同期/読み取りで自動保存）</strong>}
        </div>
      )}
      {status?.configured && <GcalSheetPart gasVersion={st.gas_version} showToast={showToast} />}
      <div className="caption">
        📥 メインカレンダーの予定は<strong>読み取り専用</strong>で5分ごとに取り込み、カレンダー・今日・ホームに
        表示します（アプリから変更はしません。FocusCafeカレンダーは送信専用）。
      </div>
      {(st.last_sync || st.error || st.phone_imported || st.phone_refused || st.last_pull || st.pull_error || st.token_error || st.token_mismatch) && (
        <div className={(st.error || st.pull_error || st.token_error || st.token_mismatch) ? 'warn-box' : 'info-box'}>
          {/* 合言葉が断られ続けている（裏の呼び出しは30分ごとに休んでいる）。Apps Script の TOKEN_PC を入れ直すと消える */}
          {st.token_mismatch && <div>⚠️ {st.token_mismatch}</div>}
          {st.error && <div>⚠️ {st.error}</div>}
          {st.token_error && <div>⚠️ 合言葉の入れ替え：{st.token_error}</div>}
          {st.pull_error && <div>⚠️ 読み取り：{st.pull_error}</div>}
          {st.last_sync && <div className="caption">最終同期 {st.last_sync}（{st.pushed}件）・以後6時間ごとに自動同期</div>}
          {st.last_pull && <div className="caption">📥 Googleの予定の最終読み取り {st.last_pull}（{st.pulled}件）・5分ごとに自動</div>}
          {st.phone_imported && <div className="caption">📱 スマホ記録の最終取り込み {st.phone_imported}（{st.phone_added}件）</div>}
          {/* 習慣のタイマーはスマホから始められない（2026-11-09 依頼者の決定 B）。断った最後の1件 */}
          {st.phone_refused && (
            <div className="caption">
              📱 {st.phone_refused.at} スマホの「{st.phone_refused.task}」{st.phone_refused.minutes ? `（${st.phone_refused.minutes}分）` : ''}は記録していません：{st.phone_refused.reason}
            </div>
          )}
        </div>
      )}
    </details>
  )
}
