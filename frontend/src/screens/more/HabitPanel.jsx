// 🔁 習慣パネル（その他 › 習慣。見せ方は HabitsSoft.jsx）
// - 習慣の登録：名前＋時間＋曜日（複数選択）→ 時間割（category=習慣）として自動登録
//   → タイムライン・カレンダー・ホームの「いまの予定」に自動で出る
// - 今日のチェックリスト＋7日/30日の達成率バー
// - 通知の設定：開始5分前と開始時刻にブラウザ通知（マナーモードで一時停止できる）。通知そのものは lib/useHabitNotifier.js
import { useCallback, useEffect, useMemo, useState } from 'react'
import * as api from '../../api.js'
import { requestNotifyPermission } from '../../lib/notify.js'
import { gameWindowText } from '../../lib/constants.js'
import { DAY_NAMES } from '../../lib/format.js'
import { errorText, runAction } from '../../lib/useAsyncAction.js'
import HabitsSoft from './HabitsSoft.jsx'
import { confirmDialog } from '../../lib/confirm.js'

// 入力欄の文字 → 空でない行の一覧（前後の空白は除く）
const lines = (s) => s.split('\n').map((x) => x.trim()).filter(Boolean)
// 週単位の入力「タイトル,日数」（1 行 1 つ）→ [{ title, every_days }]（日数が無い／不正なら 0＝不定期）
export const parsePeriodic = (s) => lines(s).map((line) => {
  const i = line.lastIndexOf(',')
  if (i < 0) return { title: line, every_days: 0 }
  const n = parseInt(line.slice(i + 1).trim(), 10)
  return { title: line.slice(0, i).trim(), every_days: Number.isNaN(n) ? 0 : Math.max(0, n) }
}).filter((p) => p.title)

// 🔒 解放ゲートの設定（制限キーワード・必須タスク・週単位タスク・今週の3つ）
function GateSettings({ showToast }) {
  const [gate, setGate] = useState(null)
  const [kw, setKw] = useState('')
  const [reqText, setReqText] = useState('')
  const [periodicText, setPeriodicText] = useState('')  // 1行1つ「タイトル,日数」
  const [kbText, setKbText] = useState('')

  const load = () => api.getGateStatus().then((g) => {
    setGate(g)
    setReqText(g.required.map((t) => t.title).join('\n'))
    setPeriodicText((g.periodic ?? []).map((p) => `${p.title},${p.everyDays}`).join('\n'))
    setKbText(g.keyboardWeekly ?? '')
  }).catch(() => {})
  useEffect(() => { load() }, [])

  if (!gate) return null

  return (
    <details className="ios-widget u-mt14" open>
      <summary className="w-label u-pointer">
        🔒 解放条件の設定{gate.enabled ? '' : '（サイト制限オフ）'}
      </summary>
      <div className="caption u-my6">
        {'「必須タスク」と「今日の習慣」がすべて完了するとサイト制限が解除されます。'
          + ` ゲームはこれに加えて勉強目標の達成と ${gameWindowText(gate)}（固定）が必要です。習慣と勉強目標には、`
          + 'タイマーで計測した時間のうちカメラで席にいた時間だけを数えます（在席判定がオンのとき。画角外の習慣はタイマーだけ）。'
          + '制限中は、制限を弱める変更（オフ・一覧からの削除）はできません。'}
      </div>
      <div className="edit-row">
        <label>
          <input type="checkbox" checked={gate.enabled}
                 onChange={async (e) => {
                   try { setGate(await api.setGateConfig({ enabled: e.target.checked })) }
                   catch (err) { showToast(errorText(err)) }
                 }} />
          サイト制限を使う
        </label>
      </div>

      <div className="caption u-mt8">🚫 制限キーワード（ウィンドウタイトルで判定・タップで削除）</div>
      <div className="job-chip-row">
        {gate.keywords.map((k) => (
          <button key={k} type="button" className="sort-chip"
                  onClick={async () => {
                    try { setGate(await api.setGateConfig({ keywords: gate.keywords.filter((x) => x !== k) })) }
                    catch (e) { showToast(errorText(e)) }
                  }}>{k} ✕</button>
        ))}
      </div>
      <div className="edit-row">
        <input type="text" value={kw} placeholder="追加するキーワード（例: YouTube）"
               onChange={(e) => setKw(e.target.value)} />
        <button type="button" className="small" onClick={async () => {
          if (!kw.trim()) return
          try {
            setGate(await api.setGateConfig({ keywords: [...gate.keywords, kw.trim()] }))
            setKw('')
          } catch (e) { showToast(errorText(e)) }
        }}>＋ 追加</button>
      </div>

      <div className="caption u-mt10">
        🔴 今日の必須（1行に1つ・先頭に記号なし。「今日の必須を差し替え」で当日分を丸ごと入れ替え。
        同じタイトルの完了記録は引き継がれます。翌日には繰り越しません）
      </div>
      <div className="edit-row">
        <textarea rows={5} value={reqText} onChange={(e) => setReqText(e.target.value)}
                  placeholder={'就活の返信・回答の未処理をゼロにする\n当日締切のES・申請の提出\n面接・面談の前日準備'} />
      </div>
      <div className="edit-row">
        <button type="button" className="small" onClick={async () => {
          try {
            await api.replaceMust(reqText)
            showToast('今日の必須を差し替えました 🔴')
            load()
          } catch (e) { showToast(errorText(e)) }
        }}>🔴 今日の必須を差し替え</button>
      </div>
      <div className="caption">📅 週単位・不定期タスク（1行に「タイトル,日数」。0=不定期。記録のみで解放条件には入らない）</div>
      <div className="edit-row">
        <textarea rows={3} value={periodicText} onChange={(e) => setPeriodicText(e.target.value)}
                  placeholder={'就活メールの棚卸し,3\n秋冬インターン締切チェック,7\nGitHub app-3更新,0'} />
      </div>
      <div className="caption">⌨️ キーボード操作「今週の3つ」（メモ。ホームのノルマに表示）</div>
      <div className="edit-row">
        <input type="text" value={kbText} placeholder="例：Ctrl+E / Alt+Tab / Win+V"
               onChange={(e) => setKbText(e.target.value)} className="u-flex1" />
      </div>
      <div className="edit-row">
        <button type="button" className="small" onClick={async () => {
          try {
            setGate(await api.setGateConfig({
              periodic: parsePeriodic(periodicText), keyboardWeekly: kbText,
            }))
            showToast('週単位タスク・今週の3つを保存しました 🔒')
          } catch (e) { showToast(errorText(e)) }
        }}>💾 週単位・今週の3つを保存</button>
      </div>
    </details>
  )
}

// 完了時刻のずれの表示（予定19:00に対して19:05なら「＋5分」）
function fmtDiff(diffMin) {
  if (diffMin == null) return ''
  if (diffMin === 0) return 'ぴったり'
  return diffMin > 0 ? `＋${diffMin}分` : `−${-diffMin}分`
}

// part: 'habits'=習慣の登録と達成率 / 'gate'=制限の設定（GateSettings）
function HabitPanel({ settings, onSettingsChange, showToast, part = 'habits' }) {
  const [habits, setHabits] = useState([])
  const [history, setHistory] = useState({})   // 習慣名 → 完了時刻の履歴（直近14日）
  const [form, setForm] = useState({ title: '', start: '19:00', end: '19:30', weekdays: [] })

  const notifyOn = settings.habit_notify ?? true
  const silent = !!settings.habit_silent   // マナーモード

  const reload = useCallback(() => {
    api.getHabits().then(setHabits).catch(() => {})
    api.getHabitHistory(14).then(setHistory).catch(() => {})
  }, [])
  useEffect(() => { if (part === 'habits') reload() }, [part, reload])

  // 設定の保存（本体の返事を待つ。失敗は「⚠️ 理由」）
  const saveSetting = useCallback((changes) => runAction(showToast, async () => onSettingsChange(await api.updateSettings(changes))),
    [showToast, onSettingsChange])

  const toggleNotify = useCallback(async (on) => {
    if (on) {
      const p = await requestNotifyPermission()
      if (p !== 'granted') {
        showToast(p === 'unsupported' ? 'このブラウザは通知に対応していません' : 'ブラウザの通知が許可されていません')
        return
      }
    }
    saveSetting({ habit_notify: on })
  }, [saveSetting, showToast])

  const toggleWd = useCallback((wd) => {
    setForm((f) => ({
      ...f,
      weekdays: f.weekdays.includes(wd)
        ? f.weekdays.filter((x) => x !== wd)
        : [...f.weekdays, wd],
    }))
  }, [])

  const add = useCallback(async (e) => {
    e.preventDefault()
    try {
      await api.addHabit(form)
      setForm({ title: '', start: form.start, end: form.end, weekdays: [] })
      reload()
      showToast('習慣を登録しました 🔁（時間割・カレンダーにも反映）')
    } catch (err) { showToast(errorText(err)) }
  }, [form, reload, showToast])

  const todays = useMemo(() => habits.filter((h) => h.dueToday), [habits])

  // 削除（確認つき。制限中は本体が 423 で断るので理由を見せる）・最小単位の保存
  const removeHabit = useCallback(async (h) => {
    if (!await confirmDialog(`習慣「${h.title}」を削除しますか？（時間割からも消えます）`)) return
    try {
      await api.deleteHabit(h.title)
      reload()
    } catch (e) { showToast(errorText(e)) }
  }, [reload, showToast])
  const saveMinAction = useCallback((h, value) => {
    if (value.trim() === (h.minAction || '')) return
    runAction(showToast, async () => { await api.setHabitMinAction(h.title, value); reload() }, '最小単位を保存しました')
  }, [reload, showToast])

  // 一覧は名前・時間・曜日だけ。細かい設定は行ごとに開く（ctx は中身が変わったときだけ新しくする）
  const ctx = useMemo(() => ({
    habits, history, todays, form, setForm, toggleWd, add, notifyOn, silent, toggleNotify, saveSetting,
    removeHabit, saveMinAction, fmtDiff, DAY_NAMES,
  }), [habits, history, todays, form, toggleWd, add, notifyOn, silent, toggleNotify, saveSetting, removeHabit, saveMinAction])
  if (part === 'gate') return <GateSettings showToast={showToast} />
  return <HabitsSoft ctx={ctx} />
}

export default HabitPanel
