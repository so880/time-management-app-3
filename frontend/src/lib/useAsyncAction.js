// 保存などの操作の結果の知らせ方をそろえる
// - 本体の返事を「待ってから」成功を知らせる（以前は待たずに「保存しました」を出す画面があり、
//   制限中の 423（本体が断った）でも成功に見えていた）
// - 失敗は必ず「⚠️ 理由」の形で知らせる（errorText）
// - 定期読み込み（裏で動くもの）には使わない。知らせるのは本人が押した操作だけ
import { useCallback, useEffect, useRef, useState } from 'react'

// 失敗の知らせの形：「⚠️ 理由」／前置きつき「⚠️ 前置き：理由」
export function errorText(e, prefix = '') {
  const msg = e?.message ?? String(e ?? '')
  return '⚠️ ' + (prefix ? `${prefix}：${msg}` : msg)
}

// fn を待ってから知らせる。success は文字列か (結果) => 文字列（空なら成功は知らせない）
// 戻り値：成功なら { ok: true, value }、失敗なら { ok: false, error }
export async function runAction(showToast, fn, success, errorPrefix) {
  try {
    const value = await fn()
    const text = typeof success === 'function' ? success(value) : success
    if (text) showToast?.(text)
    return { ok: true, value }
  } catch (error) {
    showToast?.(errorText(error, errorPrefix))
    return { ok: false, error }
  }
}

// 画面の部品用：[run, busy]。run(fn, success, errorPrefix) は runAction と同じ。
// 実行中（busy）にもう一度押されても 2 回目は実行しない（{ ok: false, skipped: true } を返す）
export function useAsyncAction(showToast) {
  const [busy, setBusy] = useState(false)
  const busyRef = useRef(false)
  const alive = useRef(true)
  useEffect(() => {
    alive.current = true
    return () => { alive.current = false }
  }, [])
  const run = useCallback(async (fn, success, errorPrefix) => {
    if (busyRef.current) return { ok: false, skipped: true }
    busyRef.current = true
    setBusy(true)
    try {
      return await runAction(showToast, fn, success, errorPrefix)
    } finally {
      busyRef.current = false
      if (alive.current) setBusy(false)
    }
  }, [showToast])
  return [run, busy]
}
