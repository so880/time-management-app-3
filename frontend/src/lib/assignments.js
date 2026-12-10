// ルーレット項目（/api/assignments）の見方（ホーム・その他で同じ条件を使う）

// 抽選に出るもの（未完了で「抽選に出す」）。重点（🔥）を先に並べる（同じ重点どうしは元の並び）
export function activeAssignments(list) {
  return (list ?? []).filter((a) => !a.done && a.enabled !== false)
    .sort((a, b) => (b.focus ? 1 : 0) - (a.focus ? 1 : 0))
}
