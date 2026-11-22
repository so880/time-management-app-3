// 確認（「削除しますか？」など）をアプリのシートで聞く。window.confirm の代わり
// - confirmDialog(文, { ok, danger }) → Promise<boolean>（はい＝true、いいえ・閉じた＝false）
// - 表示するのは App.jsx に 1 つだけ置いた ConfirmHost（components/ConfirmHost.jsx）
// - 前の確認に答える前に次の確認が来たら、前のものは「いいえ」で終わらせる
import { useSyncExternalStore } from 'react'

let pending = null          // { message, ok, danger, origin, resolve }
const subs = new Set()
const emit = () => subs.forEach((f) => f())

export function confirmDialog(message, { ok = 'OK', danger = false } = {}) {
  return new Promise((resolve) => {
    if (pending) pending.resolve(false)
    const origin = typeof document !== 'undefined' ? document.activeElement : null
    pending = { message, ok, danger, origin, resolve }
    emit()
  })
}

// 今の確認に答える（ConfirmHost から）
export function answerConfirm(yes) {
  const p = pending
  pending = null
  emit()
  p?.resolve(!!yes)
}

function subscribe(fn) {
  subs.add(fn)
  return () => { subs.delete(fn) }
}
const getPending = () => pending

// 表示中の確認（無ければ null）
export function useConfirmRequest() {
  return useSyncExternalStore(subscribe, getPending, getPending)
}
