// 起動時の「やることを決める」画面：その日に初めて開いたとき全画面で出す。
// - 昨日までの未完了（必須＋期限つきルーレット項目）を1件ずつ行にして並べる
// - 締切が今日・明日・期限切れ → 必須に自動格上げ（固定）。締切がその先 → ルーレット項目
// - Notion の作業予定に今日が入っているやること（setup.work_today）は、スイッチで必須に入れられる
// - 「今日を始める」で確定（空でも可）。settings.day_setup_date に今日が入り、同じ日は二度と出ない
// 画面の形は 2列（左＝決めるもの、右＝今日の予定。2026-11-09 依頼者が選んだ形。daysetup/Layout.jsx）
// 決まりはこのファイルの useDaySetup と lib/daySetup.js
import { useMemo, useState } from 'react'
import * as api from '../api.js'
import { useAsyncAction } from '../lib/useAsyncAction.js'
import { countMust, countRoulette, groupRows, toggleWork, workState } from '../lib/daySetup.js'
import Layout from './daysetup/Layout.jsx'

let seq = 0
const newKey = () => `n${Date.now()}-${seq++}`
const blankRow = (title = '') => ({
  key: newKey(), source: 'new', title, tag: '', due: '', must: true, forced: false, asg_id: null,
})
const isCarried = (r) => r.source === 'past_must' || r.source === 'asg'

function useDaySetup(setup, showToast, onDone) {
  // 初期値だけ setup から取る（30秒ごとの再取得で入力中の内容が消えないように）
  const [rows, setRows] = useState(() => (setup.rows ?? []).map((r) => ({ ...r })))
  const [tags, setTags] = useState(setup.tags ?? [])
  const [doneRows, setDoneRows] = useState([])
  const [run, busy] = useAsyncAction(showToast)   // 確定の実行中は 2 回目を受け付けない
  const today = setup.date
  const tomorrow = setup.tomorrow
  const allWork = useMemo(() => setup.work_today ?? [], [setup.work_today])
  const workIds = useMemo(() => new Set(allWork.map((w) => w.asg_id)), [allWork])
  const groups = useMemo(() => groupRows(rows, tomorrow, workIds), [rows, tomorrow, workIds])
  // 作業予定のうち締切が近いもの（自動で必須）は「締切が近いもの」に出るので、ここでは重ねて出さない
  const work = useMemo(() => allWork.filter((w) => !workState(rows, w, tomorrow).forced), [allWork, rows, tomorrow])
  const nMust = countMust(rows, tomorrow)
  const nRoulette = countRoulette(rows)

  const update = (key, next) => {
    setRows((rs) => rs.map((r) => (r.key === key ? next : r)))
    // 記入した新しいタグは、他の行の選択肢にもすぐ出す
    if (next.tag && !tags.some((t) => t.name === next.tag)) {
      setTags((ts) => [...ts, { name: next.tag, icon: '' }])
    }
  }
  const remove = (key) => setRows((rs) => rs.filter((r) => r.key !== key))
  // 繰り越し行を「もう終わった」にする。確定時に完了として記録
  const markDone = (r) => {
    setRows((rs) => rs.filter((x) => x.key !== r.key))
    setDoneRows((ds) => [...ds, r])
  }
  const undoDone = (r) => {
    setDoneRows((ds) => ds.filter((x) => x.key !== r.key))
    setRows((rs) => [r, ...rs])
  }
  const addRow = () => setRows((rs) => [...rs, blankRow()])
  const addPasted = (lines) => setRows((rs) => [...rs, ...lines.map((t) => blankRow(t))])
  const setWork = (w, on) => setRows((rs) => toggleWork(rs, w, on, tomorrow))

  const submit = () => run(async () => {
    const body = rows
      .filter((r) => r.title.trim())
      .map((r) => ({ title: r.title.trim(), tag: r.tag || '', due: r.due || '',
                     must: !!r.must, asg_id: r.asg_id ?? null }))
    const r = await api.confirmDaySetup(body, doneRows.map((d) => d.key))
    onDone(r)
    return r
  }, (r) => `今日を開始：必須 ${r.result?.must ?? nMust} 件・ルーレット項目 ${r.result?.roulette ?? nRoulette} 件`
    + (doneRows.length ? `・完了にした ${r.result?.done ?? doneRows.length} 件` : ''), '確定できませんでした')

  return {
    setup, today, tomorrow, rows, tags, work, groups, doneRows, nMust, nRoulette, busy,
    update, remove, markDone, undoDone, isCarried, addRow, addPasted, setWork, submit,
  }
}

function DaySetup({ setup, onDone, showToast }) {
  const m = useDaySetup(setup, showToast, onDone)
  return <Layout m={m} />
}

export default DaySetup
