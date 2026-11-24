// 💰 マネーの「…」から開く道具のうち、カテゴリの編集・AI 判定の設定・バックアップ
// 見せ方はシート（MoneySheets.jsx）の中。保存は本体の返事を待ってから知らせ、失敗は「⚠️ 理由」
import { useState } from 'react'
import * as api from '../../api.js'
import { downloadBlob } from '../../lib/download.js'
import { errorText, runAction } from '../../lib/useAsyncAction.js'
import { ymd } from '../../lib/format.js'
import { confirmDialog } from '../../lib/confirm.js'
import { ToolPanel } from './parts.jsx'

const DEFAULT_AI_MODEL = 'gemini-3.5-flash-lite'
// 保存されているモデル名が古い（Claude・Gemini 1.x / 2.0）ときは既定のモデルにする
const initialModel = (m) => (m && !m.startsWith('claude') && !m.startsWith('gemini-2.0') && !m.startsWith('gemini-1.') ? m : DEFAULT_AI_MODEL)

// 🏷 カテゴリの編集（改名は過去の記録にも反映。外しても過去の記録は消えない）
export function CategoryEditor({ cats, saveSettings, onSettingsChange, onChanged, showToast }) {
  const [newCat, setNewCat] = useState('')
  const rename = (c) => {
    const nv = window.prompt('新しいカテゴリ名を入力してください。', c)
    if (!nv || nv.trim() === c) return
    runAction(showToast, async () => {
      await api.renameMoneyCategory(c, nv.trim())
      onSettingsChange(await api.getSettings())
      onChanged()
    })
  }
  const remove = async (c) => {
    if (!await confirmDialog(`カテゴリ「${c}」を選択肢から外しますか？（過去の記録は消えません）`)) return
    const next = cats.filter((x) => x !== c)
    saveSettings({ money_categories: next.length ? next : ['その他'] })
  }
  const add = async () => {
    const v = newCat.trim()
    if (!v) return
    if (cats.includes(v)) { showToast('同じ名前のカテゴリがすでにあります'); return }
    const r = await saveSettings({ money_categories: [...cats, v] })
    if (r.ok) setNewCat('')
  }
  return (
    <ToolPanel label="カテゴリの編集">
      <div className="caption u-my6">
        名前を押すと改名、×で選択肢から外せます（過去の記録は消えません。改名は過去の記録にも反映）。
      </div>
      <div style={{ display: 'flex', flexWrap: 'wrap', gap: 6 }}>
        {cats.map((c) => (
          <span key={c} className="life-chip m-cat-chip">
            <button type="button" className="m-chip-btn" onClick={() => rename(c)} aria-label={`カテゴリ「${c}」の名前を変える`}>{c}</button>
            {' '}
            <button type="button" className="m-chip-btn m-chip-x" onClick={() => remove(c)} aria-label={`カテゴリ「${c}」を外す`}>×</button>
          </span>
        ))}
      </div>
      <div className="edit-row u-mt8">
        <input type="text" placeholder="新しいカテゴリ名" aria-label="新しいカテゴリ名" value={newCat}
               onChange={(e) => setNewCat(e.target.value)} />
        <button type="button" className="small" onClick={add}>追加</button>
      </div>
    </ToolPanel>
  )
}

// 🤖 AI 判定の設定（Gemini の API キーは本体の SQLite にだけ保存。画面には返らない）
export function AiSettings({ settings, saveSettings }) {
  // API キーは本体から中身が返らない（secrets_set で設定済みかだけ分かる）。入力したときだけ上書きする
  const [aiKey, setAiKey] = useState('')
  const aiKeySet = !!settings.secrets_set?.money_api_key
  const [aiModel, setAiModel] = useState(initialModel(settings.money_ai_model))
  const [aiOn, setAiOn] = useState(!!settings.money_ai_enabled)
  const [aiStatus, setAiStatus] = useState('')
  const save = async () => {
    const r = await saveSettings({
      money_api_key: aiKey.trim(),
      money_ai_model: aiModel.trim() || DEFAULT_AI_MODEL,
      money_ai_enabled: aiOn,
    })
    if (!r.ok) { setAiStatus('保存に失敗しました：' + (r.error?.message ?? '')); return }
    const hasKey = aiKeySet || aiKey.trim() !== ''
    setAiKey('')
    setAiStatus(aiOn && hasKey ? '保存しました。以後の記録はAI判定になります（過去の記録は変わりません）。'
      : '保存しました。現在は簡易判定で動作します。')
  }
  const test = async () => {
    setAiStatus('接続を確認しています…')
    try {
      await api.testMoneyAi()
      setAiStatus('接続に成功しました。AI判定が使えます。')
    } catch (e) {
      setAiStatus('接続に失敗しました：' + e.message + '（キーやチャージ残高をご確認ください）')
    }
  }
  return (
    <ToolPanel label="AI判定の設定">
      <div className="caption u-my6">
        Google の <strong>Gemini APIキー</strong>（Google AI Studio で無料発行）を設定すると、
        妥当性判定・欲しい物の評価・月次レビュー・ホームの「今日のプランをAIに作らせる」が使えます。
        キーが無くても簡易判定で全機能が使えます。キーはこのPCのデータベースにのみ保存され、
        AI実行時にバックエンドから Google の API へ送られる以外、外部には送信されません。
      </div>
      <div className="edit-row">
        <input type="password" value={aiKey} className="u-flex1" aria-label="Gemini の API キー"
               placeholder={aiKeySet ? '設定済み（変えるときだけ入力）' : 'AQ.… または AIza…（AI Studio で発行したキー）'}
               onChange={(e) => setAiKey(e.target.value)} autoComplete="new-password" />
        <input type="text" placeholder={`${DEFAULT_AI_MODEL}（空で既定）`} value={aiModel} aria-label="モデル名"
               style={{ width: 220 }} onChange={(e) => setAiModel(e.target.value)} />
        <label><input type="checkbox" checked={aiOn} onChange={(e) => setAiOn(e.target.checked)} /> AI判定を使う</label>
      </div>
      {aiKeySet && <div className="caption">✅ APIキーは保存済みです（変えるときだけ入力してください）</div>}
      <div className="edit-row">
        <button type="button" className="small" onClick={save}>保存</button>
        <button type="button" className="small" onClick={test}>接続テスト</button>
      </div>
      {aiStatus && <div className="caption">{aiStatus}</div>}
    </ToolPanel>
  )
}

// 💾 バックアップ（旧アプリ ikaseru の JSON と互換）
export function BackupSection({ onSettingsChange, onChanged, showToast }) {
  const onBackupFile = async (ev) => {
    const input = ev.target
    const f = input.files?.[0]
    if (!f) return
    try {
      const obj = JSON.parse(await f.text())
      if (obj.app !== 'ikaseru' || !Array.isArray(obj.entries)) {
        showToast('⚠️ ikaseru のバックアップではありません')
        return
      }
      if (!await confirmDialog(`現在のデータをバックアップの内容（記録${obj.entries.length}件）で置き換えます。よろしいですか？`)) return
      const r = await api.importMoneyBackup(obj)
      onSettingsChange(await api.getSettings())
      onChanged()
      showToast(`バックアップを読み込みました（${r.imported}件）✅`)
    } catch (e) {
      showToast(errorText(e, '読み込みに失敗しました'))
    } finally {
      input.value = ''
    }
  }
  const exportBackup = () => runAction(showToast, async () => {
    const obj = await api.exportMoneyBackup()
    const blob = new Blob([JSON.stringify(obj, null, 2)], { type: 'application/json' })
    downloadBlob(blob, `ikaseru-backup-${ymd()}.json`)
  })
  return (
    <ToolPanel label="バックアップ">
      <div className="caption u-mb8">
        旧アプリ（ikaseru）の「バックアップを書き出す」で作ったJSONをここで読み込むと、
        記録・カテゴリ・店名学習・仕送り設定をすべて引き継げます（旧形式と互換）。
      </div>
      <div className="edit-row">
        <button type="button" className="small" onClick={exportBackup}>⬇️ バックアップを書き出す</button>
        <label className="small u-pointer">
          <span className="caption">📂 バックアップを読み込む：</span>
          <input type="file" accept=".json,application/json" onChange={onBackupFile} />
        </label>
      </div>
    </ToolPanel>
  )
}
