// 📷 在席の確かめ（2026-11-10）の画面用の小さな計算（PresenceIos・PresencePreview・HabitLock が使う。テストあり）
// 決まりそのもの（1分の判定・数える分）は本体（backend/app/policy.py・services/presence.py）。ここは見せ方だけ

// 1分の判定の名前（本体の P/A/D/N と、写真の疑いの L、勉強ではない（本番の判定）の X）
export const MINUTE_LABEL = {
  P: '席にいた',
  A: 'いなかった',
  D: '暗すぎる',
  N: 'カメラが使えない',
  L: '写真の疑い',
  X: '勉強ではない',
}

// 画面の1行の色（意味の色だけ：ok＝緑、warn＝オレンジ、bad＝赤、''＝補足の色）
export function statusTone(code) {
  if (code === 'ok') return 'ok'
  if (code === 'dark' || code === 'unavailable') return 'bad'
  if (code === 'no_face' || code === 'paused') return 'warn'
  return ''
}

// 映り方の確認の画像の上に描く顔の枠（画像に対する割合 0〜1 → 百分率）。
// mirror＝鏡のように左右を反転して見せる（自分が動いた向きと画面の動きがそろう）。確からしさが基準以上かも付ける
export function faceBoxes(faces, threshold, mirror = true) {
  return (faces ?? []).map((f) => {
    const x = Number(f.x) || 0
    const w = Number(f.w) || 0
    const left = mirror ? 1 - x - w : x
    return {
      left: pct(left),
      top: pct(Number(f.y) || 0),
      width: pct(w),
      height: pct(Number(f.h) || 0),
      score: Number(f.score) || 0,
      ok: (Number(f.score) || 0) >= (Number(threshold) || 0),
      cutTop: (Number(f.y) || 0) <= 0.02,
    }
  })
}

// 点線の「理想の顔の範囲」（本体の PREVIEW_GUIDE。鏡にしても中央にあるので左右はそのまま反転する）
export function guideBox(guide, mirror = true) {
  if (!guide) return null
  const left = mirror ? 1 - guide.x - guide.w : guide.x
  return { left: pct(left), top: pct(guide.y), width: pct(guide.w), height: pct(guide.h) }
}

// 割合（0〜1 に収める）→ 百分率（小数2桁）
function pct(v) {
  return Math.round(Math.max(0, Math.min(1, v)) * 10000) / 100
}

// 今日の分ごとの判定の数 {P, A, D, N, L} → 「席にいた 20分・いなかった 3分 …」（0 の種類は省く）
export function countsText(counts) {
  const order = ['P', 'A', 'D', 'N', 'L', 'X']
  const parts = order.filter((k) => (counts?.[k] ?? 0) > 0).map((k) => `${MINUTE_LABEL[k]} ${counts[k]}分`)
  return parts.length ? parts.join('・') : 'まだ記録がありません'
}

// 習慣の「あと何分」（席にいた時間で数える）。need が無ければ null
export function minutesLeft(need, counted) {
  if (need == null) return null
  return Math.max(0, Number(need) - (Number(counted) || 0))
}

// 習慣の行の説明（その他 › 在席判定の「今日の在席」）
export function habitCountText(h) {
  if (h.record_only) return '記録だけ（解放条件に入りません）'
  const need = h.need_minutes
  if (h.timer_only) {
    return `タイマーだけで数える：${h.measured_minutes ?? 0}／${need ?? '-'}分`
  }
  const left = minutesLeft(need, h.counted_minutes)
  const base = `席にいた時間 ${h.counted_minutes ?? 0}／${need ?? '-'}分（計測 ${h.measured_minutes ?? 0}分）`
  return left ? `${base}・今日あと${left}分（席にいた時間）` : base
}


// 調整の「次にやること」の文（phases：本体の段階の一覧、index：いまの段階の番号、names：段階の短い名前）
// 最後の段階のあとは「終わり（カバーを開けて席に戻る）」
export function calibNextText(phases, index, names = {}) {
  const list = Array.isArray(phases) ? phases : []
  const next = list[index + 1]
  if (!next) return '次：終わり（カバーを開けて、席に戻る）'
  return `次：${names[next.name] ?? next.name}（${next.guide}）`
}
