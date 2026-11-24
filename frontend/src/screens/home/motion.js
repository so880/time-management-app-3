// 動きの共通部品（ばねの曲線・Web Animations API の呼び出し・「動きを減らす」設定への対応）
// 依存パッケージは使わない。ばねは CSS の linear() で近似（減衰比 0.62＝少し弾む／0.8＝ほぼ弾まない）
// CSS 側でも同じ値を styles/tokens.css の --spring / --spring-smooth に書いている（値を変えるときは両方）

export const SPRING = 'linear(0, 0.047, 0.162, 0.312, 0.472, 0.625, 0.76, 0.87, 0.956, 1.016, 1.055, 1.076, 1.083, 1.081, 1.072, 1.06, 1.047, 1.034, 1.022, 1.012, 1.005, 0.999, 0.996, 0.994, 0.993, 0.993, 0.994, 0.995, 0.996, 0.997, 1)'
export const SPRING_SMOOTH = 'linear(0, 0.031, 0.107, 0.208, 0.32, 0.432, 0.538, 0.634, 0.718, 0.789, 0.847, 0.894, 0.931, 0.959, 0.979, 0.994, 1.004, 1.01, 1.013, 1.015, 1.015, 1.014, 1.013, 1.011, 1.01, 1.008, 1.006, 1.005, 1.004, 1.003, 1)'
export const EASE_OUT = 'cubic-bezier(0.32, 0.72, 0, 1)'   // iOS のシートと同じ減速

export const reducedMotion = () =>
  typeof window !== 'undefined' && !!window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches

// el.animate の薄い包み。動きを減らす設定のときは一瞬で最後の状態にする（opacity だけは短く残す）
export function play(el, keyframes, opts = {}) {
  if (!el || typeof el.animate !== 'function') return null
  if (reducedMotion()) {
    const last = Array.isArray(keyframes) ? keyframes[keyframes.length - 1] : keyframes
    const fadeOnly = Array.isArray(keyframes) && keyframes.every((k) => Object.keys(k).every((p) => p === 'opacity' || p === 'offset'))
    return el.animate(fadeOnly ? keyframes : [last, last], { ...opts, duration: fadeOnly ? 120 : 1, delay: 0, easing: 'linear' })
  }
  return el.animate(keyframes, { duration: 420, easing: SPRING, fill: 'both', ...opts })
}
