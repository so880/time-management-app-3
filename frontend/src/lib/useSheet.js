// シート（Google スプレッドシート）の読み込みと操作のフック（ホーム・その他 › やること）。2026-12-03 第2段階
// - 1 分ごとに本体の写し（GET /api/sheet/view。Apps Script は呼ばない）を読む
// - 開いたとき・タブに戻ったときは読み直しを頼む（POST /api/sheet/refresh。本体は前回から30秒以内なら読まずに写しを返す。
//   スマホのホームからは 403 なので、そのときは写しだけ）
// - 完了は確認のシート（SheetComplete.jsx）を開く。どの画面にも 1 つ（completing）
// - 完了を押したら（2026-12-04）：すぐ行を「済み・送っています」にしてシートを閉じる（withLocalDone）。本体は送信待ちに入れて
//   すぐ返し、シートへは裏で送る。返事を待ってから知らせ（runAction）、断られたら行を戻して完了のシートを開き直す（入れた値は残す）。
//   押す前に読み始めた表示（定期の読み込み）は使わない（gen）：古い表示で行が戻ってちらつかない。
//   押した行の重ね（localDone）を外すのは、返事が来たあとに読み始めた表示を実際に受け取れたときだけ（settled）
// - 送信待ちの完了（completes_pending）か押したばかりの完了（localDone）がある間は FAST_MS ごとに読む（見えている間だけ）。送れたら「送っています」が消え、
//   シートに断られた（complete_refused）ら知らせる。待ちが無くなったら速い読み直しをやめる
import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import * as api from '../api.js'
import { completeText, createViewGate, hasSheetWaiting, newlyRefused, withLocalDone } from './sheet.js'
import { usePolling } from './usePolling.js'
import { runAction } from './useAsyncAction.js'

const POLL_MS = 60000
const FAST_MS = 4000

export function useSheet(showToast) {
  const [raw, setView] = useState(null)
  const [localDone, setLocalDone] = useState(() => new Set())
  const [gate] = useState(createViewGate)   // 押した前後に届く表示の見分け（lib/sheet.js）
  const watching = useRef(new Set())       // 送信待ちに入れた完了（断られたら知らせる・送れたら見張りをやめる）
  const mark = gate.begin
  const accept = useCallback((m, v) => {
    const drop = gate.accept(m)
    if (drop === null) return false
    setView(v)
    if (drop.size) setLocalDone((prev) => new Set([...prev].filter((id) => !drop.has(id))))
    return true
  }, [gate])
  const read = useCallback((isAlive = () => true) => {
    const m = mark()
    return api.getSheetView().then((v) => { if (isAlive()) accept(m, v) })
  }, [mark, accept])
  usePolling((isAlive) => { read(isAlive).catch(() => {}) }, POLL_MS, [],
    { refreshOn: ['fc-sheet-changed', 'fc-todo-changed', 'fc-widget-changed'] })
  useEffect(() => {
    let alive = true
    const ask = () => {
      const m = mark()
      api.refreshSheet().then((v) => { if (alive) accept(m, v) }).catch(() => {})
    }
    const onVis = () => { if (document.visibilityState === 'visible') ask() }
    ask()
    document.addEventListener('visibilitychange', onVis)
    return () => { alive = false; document.removeEventListener('visibilitychange', onVis) }
  }, [mark, accept])

  // 送信待ちがある間だけ速く読む
  const waiting = hasSheetWaiting(raw) || localDone.size > 0
  useEffect(() => {
    if (!waiting) return undefined
    let alive = true
    const id = setInterval(() => {
      if (document.visibilityState === 'visible') read(() => alive).catch(() => {})
    }, FAST_MS)
    return () => { alive = false; clearInterval(id) }
  }, [waiting, read])
  // 断られた完了を知らせる（送れたもの・断られたものは見張りをやめる）
  useEffect(() => {
    if (!raw || watching.current.size === 0) return
    const { refused, finished } = newlyRefused(raw, watching.current)
    finished.forEach((id) => watching.current.delete(id))
    refused.forEach((t) => showToast?.(`⚠️ 「${t.name || t.id}」をシートで完了にできませんでした。その他 › やること の「答えが要るもの」で答えてください`))
  }, [raw, showToast])

  const reload = useCallback(() => runAction(showToast, async () => {
    const m = mark()
    accept(m, await api.refreshSheet())
  }, '', 'シートを読めませんでした'), [showToast, mark, accept])
  // 小窓のタイマーで始める（記録が届いたらこのやることに結び付ける）
  const start = useCallback((t) => runAction(showToast, () => api.startSheetTimer(t.name, t.id),
    `小窓で「${t.name}」を始めました ⏱ 数えた分はシートのやった時間に足します`), [showToast])
  const [completing, setCompleting] = useState(null)
  const [popped, setPopped] = useState(null)   // 本体が受け付けた完了 { id, key }（ホームの ✓ をそこで弾けさせる）
  const openComplete = useCallback((t) => setCompleting({ id: t.id, name: t.name }), [])
  const closeComplete = useCallback(() => setCompleting(null), [])
  // 完了にする（target：{id, name}。minutes が null ならシートのやった時間）
  const complete = useCallback(async (target, minutes, review) => {
    gate.pressed()
    setLocalDone((s) => new Set(s).add(target.id))
    setCompleting(null)
    const r = await runAction(showToast, () => api.completeSheetTask(target.id, minutes, review), completeText)
    if (r.ok && r.value?.queued) watching.current.add(target.id)
    if (r.ok) setPopped({ id: target.id, key: Date.now() })
    gate.answered(target.id)
    await read().catch(() => {})   // 読めなければ、重ねは次に受け取れた表示で外す
    if (!r.ok) setCompleting({ id: target.id, name: target.name, draft: { minutes, review } })
    return r
  }, [showToast, read, gate])
  const view = useMemo(() => withLocalDone(raw, localDone), [raw, localDone])
  return useMemo(() => ({ view, setView, reload, start, completing, openComplete, closeComplete, complete, popped }),
    [view, reload, start, completing, openComplete, closeComplete, complete, popped])
}
