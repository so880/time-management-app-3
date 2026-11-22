// 💰 マネータブのデータと操作（旧 ikaseru の全機能を移植。見せ方は ios/soft/MoneySoft.jsx）
// 今月の予算（仕送り）・通常支出の内訳・見直しポイント（＋AIレビュー）・集計と推移・記録の一覧と操作。
// 見せる部品へは MoneyContext（ios/soft/money/MoneyContext.js）で渡す。値は useMemo でまとめ、中身が変わったときだけ新しくする
import { useCallback, useEffect, useMemo, useState } from 'react'
import * as api from '../api.js'
import { confirmDialog } from '../lib/confirm.js'
import { ym } from '../lib/format.js'
import { runAction, useAsyncAction } from '../lib/useAsyncAction.js'
import {
  breakdown, buildInsights, monthlyUsageSeries, spends, statsThisMonth, subStats,
} from './logic.js'
import MoneySoft from '../ios/soft/MoneySoft.jsx'
import { MoneyContext } from '../ios/soft/money/MoneyContext.js'

// 「…」の道具の id（並び順は設定 money_order_input に保存される）
const TOOL_IDS = ['sort', 'amazon', 'csv', 'mail', 'cats', 'ai', 'backup']
// 保存された並び順から知らない id を除き、新しい道具は末尾に足す
function normOrder(saved, ids) {
  const s = Array.isArray(saved) ? saved.filter((x) => ids.includes(x)) : []
  return [...s, ...ids.filter((x) => !s.includes(x))]
}
const PAGE_SIZE = 10

/* ---------- マネータブ本体 ---------- */
function MoneyIos({ settings, onSettingsChange, showToast, resetTick }) {
  const [entries, setEntries] = useState([])
  const [open, setOpen] = useState({})
  const [period, setPeriod] = useState('month')
  const [allowanceIn, setAllowanceIn] = useState(settings.money_allowance ?? '')
  const [aiReviewText, setAiReviewText] = useState(null)
  const [runAi, aiBusy] = useAsyncAction(showToast)
  // 記録一覧の表示方法：'paged'=10件ずつページ表示 / 'all'=全部一気に（設定に保存して次回も同じ表示）
  const [listMode, setListMode] = useState(settings.money_list_mode ?? 'paged')
  const [listPage, setListPage] = useState(1)

  const cats = useMemo(() => settings.money_categories ?? ['その他'], [settings.money_categories])
  const shopMap = useMemo(() => settings.money_shopmap ?? {}, [settings.money_shopmap])
  const allowance = settings.money_allowance
  const aiKeySet = !!settings.secrets_set?.money_api_key
  const aiOn = !!settings.money_ai_enabled && aiKeySet   // 保存済みの「AI判定を使う」とキー

  // 記録を読み直す（裏の読み込み。失敗しても前の一覧のまま）
  const reload = useCallback(() => {
    api.getMoneyEntries().then(setEntries).catch(() => {})
  }, [])
  useEffect(() => { reload() }, [reload])

  // 設定の保存：本体の返事を待ってから知らせる（success が空なら成功は知らせない）。戻り値は runAction と同じ
  const saveSettings = useCallback((changes, success) =>
    runAction(showToast, async () => onSettingsChange(await api.updateSettings(changes)), success), [showToast, onSettingsChange])

  // タブバーの「マネー」を押すたびに初期状態（一覧の 1 ページ目・行を閉じた状態）へ戻す
  useEffect(() => {
    if (!resetTick) return
    setListPage(1)
    setOpen({})
  }, [resetTick])

  // ---- 「…」の道具の並び順（設定に保存。並び替えのシートで変える）----
  const toolOrder = useMemo(() => normOrder(settings.money_order_input, TOOL_IDS), [settings.money_order_input])
  const moveTool = useCallback((id, dir) => {
    const cur = [...toolOrder]
    const i = cur.indexOf(id)
    const j = i + dir
    if (i < 0 || j < 0 || j >= cur.length) return
    ;[cur[i], cur[j]] = [cur[j], cur[i]]
    saveSettings({ money_order_input: cur })
  }, [toolOrder, saveSettings])

  const stats = useMemo(() => ({
    st: statsThisMonth(entries),
    ss: subStats(entries),
    insights: buildInsights(entries, allowance),
    usage: monthlyUsageSeries(entries, allowance),
  }), [entries, allowance])
  const bd = useMemo(() => breakdown(entries, period), [entries, period])
  const curYM = ym()

  const toggle = useCallback((id) => setOpen((o) => ({ ...o, [id]: !o[id] })), [])
  // 記録の一部を書き換える（カテゴリを変えたときは設定（店名の学習）も読み直す）
  const patchEntry = useCallback((id, body, alsoSettings = false) => runAction(showToast, async () => {
    await api.patchMoneyEntry(id, body)
    reload()
    if (alsoSettings) onSettingsChange(await api.getSettings())
  }), [showToast, reload, onSettingsChange])
  const saveAllowance = useCallback(() => {
    const v = allowanceIn === '' ? null : Math.max(0, Number(allowanceIn))
    return saveSettings({ money_allowance: v }, '仕送りを保存しました ✅')
  }, [allowanceIn, saveSettings])

  const del = useCallback(async (e) => {
    if (!(await confirmDialog('この記録を削除しますか？（元に戻せません）', { ok: '削除', danger: true }))) return
    runAction(showToast, async () => { await api.deleteMoneyEntry(e.id); reload() })
  }, [showToast, reload])
  const buy = useCallback(async (e) => {
    if (!(await confirmDialog(`「${e.detail || 'この欲しい物'}」を、今日買ったものとして通常の支出に記録しますか？`))) return
    const r = await runAction(showToast, async () => { const x = await api.buyMoneyWish(e.id); reload(); return x })
    // AI判定は裏で差し替えるだけ（失敗しても簡易判定が残るので知らせない）
    if (r.ok && aiOn) api.judgeMoneyEntry(r.value.id).then(reload).catch(() => {})
  }, [showToast, reload, aiOn])

  // AI の月次レビュー（実行中は 2 回目を受け付けない。失敗の理由はレビューの欄に出す）
  const runAiReview = useCallback(() => runAi(async () => {
    try {
      const r = await api.requestMoneyAiReview()
      setAiReviewText(r.text || 'レビューを取得できませんでした。')
    } catch (e) {
      setAiReviewText('AIレビューに失敗しました：' + e.message)
    }
  }), [runAi])

  // 記録一覧：10件ずつの「ページ表示」と「全部表示」の2種類
  const spendSorted = useMemo(() => spends(entries)
    .sort((a, b) => (a.date !== b.date ? (a.date < b.date ? 1 : -1) : (b.createdAt || 0) - (a.createdAt || 0))), [entries])
  const pageMax = Math.max(1, Math.ceil(spendSorted.length / PAGE_SIZE))
  const pageCur = Math.min(listPage, pageMax)
  const pageNums = useMemo(() => {
    const start = Math.max(1, Math.min(pageCur - 3, pageMax - 6))
    const out = []
    for (let p = start; p <= Math.min(pageMax, start + 6); p++) out.push(p)
    return out
  }, [pageCur, pageMax])
  const changeListMode = useCallback((m) => {
    setListMode(m)
    setListPage(1) // 切り替えたら1ページ目から
    saveSettings({ money_list_mode: m }) // 次回も同じ表示に
  }, [saveSettings])

  const ctx = useMemo(() => ({
    entries, settings, onSettingsChange, cats, shopMap, allowance, allowanceIn, setAllowanceIn, saveAllowance,
    ...stats, bd, bdMax: bd[0]?.amount || 1, ym: curYM, period, setPeriod,
    aiBusy, aiReviewText, aiKeySet, aiOn, runAiReview,
    toolOrder, moveTool, open, toggle, del, buy, patchEntry,
    listMode, changeListMode, setListPage, saveSettings, spendSorted, pageCur, pageMax, pageNums, pageSize: PAGE_SIZE,
    reload, showToast,
  }), [entries, settings, onSettingsChange, cats, shopMap, allowance, allowanceIn, saveAllowance, stats, bd, curYM, period,
    aiBusy, aiReviewText, aiKeySet, aiOn, runAiReview, toolOrder, moveTool, open, toggle, del, buy, patchEntry,
    listMode, changeListMode, saveSettings, spendSorted, pageCur, pageMax, pageNums, reload, showToast])

  return (
    <MoneyContext.Provider value={ctx}>
      <MoneySoft />
    </MoneyContext.Provider>
  )
}

export default MoneyIos
