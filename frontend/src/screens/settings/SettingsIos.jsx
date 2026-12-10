// その他 › 設定（iOS「設定」アプリ風。環境音・背景・テーマ・Notion 連携・履歴・リセット）
// 環境音を止めないよう、IosShell が常にマウントしておく（表示だけ切り替え）
// 保存は本体の返事を待ってから知らせ、失敗は「⚠️ 理由」
import { useRef, useState } from 'react'
import * as api from '../../api.js'
import BgmPlayer from '../../components/BgmPlayer.jsx'
import { downloadBlob } from '../../lib/download.js'
import { errorText, runAction } from '../../lib/useAsyncAction.js'
import RemoteSection from './RemoteSection.jsx'
import AutoTimerSection from './AutoTimerSection.jsx'
import UxLogSection from './UxLogSection.jsx'
import { confirmDialog } from '../../lib/confirm.js'

const LOG_COLUMNS = ['日付', 'カテゴリ', '内容', 'BGM', '経過時間(分)',
  'やったこと', '進捗度合い', '集中度', '満足度', 'メモ']

// 記録の一覧 → CSV の文字（, " 改行を含む値は "…" で囲む）
export function toCsv(logs) {
  const esc = (v) => {
    const s = String(v ?? '')
    return /[",\n]/.test(s) ? '"' + s.replaceAll('"', '""') + '"' : s
  }
  const lines = [LOG_COLUMNS.join(',')]
  for (const log of logs) lines.push(LOG_COLUMNS.map((c) => esc(log[c])).join(','))
  return lines.join('\n')
}

// iOS設定アプリの1行（アイコン角丸タイル＋ラベル＋開閉シェブロン）。タイルの下地は CSS（.sft-sub .r-icon）
function Row({ icon, label, children, right, ux }) {
  return (
    <details className="ios-row-details">
      <summary className="ios-row" data-ux={ux}>
        <span className="r-icon">{icon}</span>
        <span className="r-label">{label}</span>
        {right != null && <span className="r-right">{right}</span>}
        <span className="r-chevron">›</span>
      </summary>
      <div className="ios-row-body">{children}</div>
    </details>
  )
}

function SettingsIos({ settings, logs, onSettingsChange, onStateChange, onLogsChanged, showToast }) {
  const [cafe, setCafe] = useState(settings.snd_cafe_url ?? '')
  const [chat, setChat] = useState(settings.snd_chat_url ?? '')
  const [relax, setRelax] = useState(settings.snd_relax_url ?? '')
  const fileRef = useRef(null)

  // 設定の保存（success が空なら成功は知らせない）
  const save = (changes, success) =>
    runAction(showToast, async () => onSettingsChange(await api.updateSettings(changes)), success)

  const downloadCsv = () => {
    const blob = new Blob(['﻿' + toCsv(logs)], { type: 'text/csv;charset=utf-8' })
    downloadBlob(blob, 'activity_log.csv')
  }

  const resetAll = async () => {
    if (!await confirmDialog('全データリセットを実行しますか？（履歴と今日の状態が消えます）')) return
    runAction(showToast, async () => { onStateChange(await api.resetAll()); onLogsChanged() }, '全データをリセットしました')
  }

  const upload = async (e) => {
    const file = e.target.files?.[0]
    if (!file) return
    try {
      await api.uploadBackground(file)
      onSettingsChange(await api.getSettings())
      showToast('背景画像をアップロードしました ✅')
    } catch (err) {
      showToast(errorText(err, 'アップロードに失敗しました'))
    } finally {
      if (fileRef.current) fileRef.current.value = ''
    }
  }

  const bgMode = settings.bg_mode ?? 'カフェ画像'
  const hist = settings.bg_history ?? []

  return (
    <div>

      <div className="ios-list">
        <Row ux="settings.sound" icon="🎧" label="環境音（YouTube）">
          <BgmPlayer cafeId={settings.snd_cafe_url} chatId={settings.snd_chat_url}
                     relaxId={settings.snd_relax_url} />
          <div className="caption" style={{ margin: '8px 0 4px' }}>ボタンのURL/IDを変更：</div>
          {[['☕ カフェ', cafe, setCafe], ['🗣️ 雑踏', chat, setChat], ['🐋 波と鯨', relax, setRelax]]
            .map(([lbl, val, set]) => (
              <div className="edit-row" key={lbl}>
                <span className="u-nowrap">{lbl}</span>
                <input type="text" value={val} aria-label={`${lbl} の URL / ID`} onChange={(e) => set(e.target.value)} />
              </div>
            ))}
          <button type="button" className="small" onClick={() => save({
            snd_cafe_url: cafe.trim() || settings.snd_cafe_url,
            snd_chat_url: chat.trim() || settings.snd_chat_url,
            snd_relax_url: relax.trim() || settings.snd_relax_url,
          }, '環境音のURLを保存しました ✅')}>💾 保存</button>
        </Row>

        <Row ux="settings.bg" icon="🖼️" label="背景" right={bgMode}>
          {['カフェ画像', '黒画面', 'アップロード画像'].map((mode) => (
            <label key={mode} className={'option-label' + (bgMode === mode ? ' selected' : '')}
                   style={{ padding: '12px 14px', fontSize: '1rem' }}>
              <input type="radio" name="ios_bg" checked={bgMode === mode}
                     onChange={() => save({ bg_mode: mode })} />
              {mode}
            </label>
          ))}
          {bgMode === 'アップロード画像' && (
            <div>
              <input ref={fileRef} type="file" accept=".png,.jpg,.jpeg" aria-label="背景画像をアップロード"
                     onChange={upload} className="u-w100" />
              {hist.length > 0 && (
                <div className="u-mt6">
                  <select className="u-w100" value={settings.bg_current_file ?? ''} aria-label="使う背景画像"
                          onChange={(e) => save({ bg_current_file: e.target.value })}>
                    {hist.map((f) => <option key={f} value={f}>{f}</option>)}
                  </select>
                  <button type="button" className="small u-mt6" onClick={() => {
                    const cur = settings.bg_current_file
                    if (!cur) return
                    runAction(showToast, async () => {
                      await api.deleteBackground(cur)
                      onSettingsChange(await api.getSettings())
                    }, '履歴から削除しました')
                  }}>🗑 この画像を削除</button>
                </div>
              )}
            </div>
          )}
        </Row>

        {/* 黒／白のテーマ */}
        <div className="ios-row ios-row-static">
          <span className="r-icon">◐</span>
          <span className="r-label">テーマ
            <span className="r-sub">黒（既定）／白。ホーム・各タブ・その他の画面に効く（集中モード・起動画面・習慣ロックは黒のまま）</span></span>
          <select value={settings.ui_theme ?? 'dark'} style={{ maxWidth: 180 }} aria-label="テーマ"
                  onChange={(e) => save({ ui_theme: e.target.value }, 'テーマを変えました')}>
            <option value="dark">黒</option>
            <option value="light">白</option>
          </select>
        </div>

        {/* Notion 連携の設定は出さない（取り込みは 2026-12-03 に止めた。保存済みの値とデータは残す。NotionSection.jsx） */}
        <Row ux="settings.autotimer" icon="⏱" label="自動のタイマー" right={settings.autotimer_enabled === false ? 'オフ' : 'オン'}>
          <AutoTimerSection showToast={showToast} />
        </Row>

        <Row ux="settings.remote" icon="📱" label="スマホから使う（Tailscale）" right={settings.remote_enabled ? 'オン' : 'オフ'}>
          <RemoteSection showToast={showToast} />
        </Row>

        <Row ux="settings.uxlog" icon="👆" label="操作の記録（UX ログ）" right={settings.uxlog_enabled === true ? 'オン' : 'オフ'}>
          <UxLogSection showToast={showToast} onSettingsChange={onSettingsChange} />
        </Row>

        <Row ux="settings.history" icon="📁" label="履歴" right={`${logs.length}件`}>
          <div className="caption u-mb6">
            ふりかえり・中断などの全記録（{logs.length}件）をCSVで保存できます。
          </div>
          <button type="button" className="small" onClick={downloadCsv} disabled={logs.length === 0}>
            ⬇️ 履歴をダウンロード
          </button>
        </Row>
      </div>

      <div className="ios-list u-mt16">
        <button type="button" className="ios-row ios-row-danger" onClick={resetAll}>
          <span className="r-icon">🗑</span>
          <span className="r-label">全データリセット</span>
        </button>
      </div>
      <div className="caption" style={{ margin: '8px 4px' }}>
        履歴と今日の状態を消去します（リスト等の設定は残ります）。
      </div>
    </div>
  )
}

export default SettingsIos
