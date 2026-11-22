// ブラウザ通知（Web Notifications API・公式の標準的な使い方）
// タブが裏にあってもタイマー終了・習慣の開始に気づけるようにする。
// 通知に対応していない環境（Notification が無い）でも落ちないよう、必ずここを通して使う

const notifySupported = () => typeof window !== 'undefined' && 'Notification' in window

// いまの許可の状態（'granted' / 'denied' / 'default'。対応していなければ 'unsupported'）
export const notifyPermission = () => (notifySupported() ? Notification.permission : 'unsupported')

// 許可ダイアログは「ユーザー操作のタイミング」でしか出せないため、
// 集中モード開始ボタンなどのクリック時に呼ぶ。
export function ensureNotifyPermission() {
  try {
    if (notifySupported() && Notification.permission === 'default') {
      Notification.requestPermission().catch(() => {})
    }
  } catch {
    /* 通知非対応の環境では何もしない */
  }
}

// 許可を求めて、結果（'granted' など。対応していなければ 'unsupported'）を返す
export async function requestNotifyPermission() {
  if (!notifySupported()) return 'unsupported'
  if (Notification.permission !== 'default') return Notification.permission
  try { return await Notification.requestPermission() } catch { return 'denied' }
}

export function notify(title, body) {
  try {
    if (notifySupported() && Notification.permission === 'granted') {
      new Notification(title, { body, silent: false })
    }
  } catch {
    /* 通知非対応の環境では何もしない */
  }
}
