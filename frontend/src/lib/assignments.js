// ルーレット項目（/api/assignments）の見方（ホーム・その他で同じ条件を使う）

// ルーレットの2段階（本体 logic.get_pool と同じ決まり。2026-11-08 依頼者の決定）：
// 1段目「締め切り」＝期限切れ〜今日から days 日後（その日を含む）／それが無ければ2段目「長期」＝それより先・期限なし
export const rouletteStage = (a, days) => (a?.days_left != null && a.days_left <= days ? 1 : 2)
export function roulettePool(list, days) {
  const act = activeAssignments(list)
  const first = act.filter((a) => rouletteStage(a, days) === 1)
  return { stage: first.length ? 1 : 2, items: first.length ? first : act }
}

// 抽選に出るもの（未完了で「抽選に出す」）。重点（🔥）を先に並べる（同じ重点どうしは元の並び）
export function activeAssignments(list) {
  return (list ?? []).filter((a) => !a.done && a.enabled !== false)
    .sort((a, b) => (b.focus ? 1 : 0) - (a.focus ? 1 : 0))
}
