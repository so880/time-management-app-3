// 達成率・消化率の色分け（ホームの消化率の棒と習慣の達成率で同じ境目を使う）
// 70% 以上＝よい（緑）、40% 以上＝まあまあ（オレンジ）、それ未満＝低い（赤）。色は tokens.css の --rate-*
const RATE_OK = 70
const RATE_MID = 40

// 'ok' / 'mid' / 'low'（率が無ければ ''）
export function rateTone(p) {
  if (p == null) return ''
  return p >= RATE_OK ? 'ok' : p >= RATE_MID ? 'mid' : 'low'
}

export const RATE_COLOR = { ok: 'var(--rate-ok)', mid: 'var(--rate-mid)', low: 'var(--rate-low)', '': 'var(--rate-low)' }
