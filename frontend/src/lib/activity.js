// 📷 勉強ではない状態の判定（2026-11-11）の画面用の小さな計算（PresenceActivity が使う。テストあり）
// 決まりそのもの（4つの条件・1分の割合・続いた分数・しきい値の案）は本体（backend/app/policy.py・services/activity.py）

export const STAGES = [
  { key: 'eval', name: '評価', text: 'ラベルを選んでいる間の数値を記録するだけ（判定しません）' },
  { key: 'record', name: '記録だけ', text: 'タイマーの間に判定して記録し、小窓で「合っていましたか」を聞くだけ（数え方は変わりません）' },
  { key: 'on', name: '本番', text: '判定したらタイマーを止め、その時間を勉強時間・習慣に数えません' },
]

export const KIND_NAME = { phone: 'スマホ', recline: 'リクライニング' }
export const VERDICT_COLS = [
  { key: 'study', name: '勉強として数える' },
  { key: 'phone', name: 'スマホ' },
  { key: 'recline', name: 'リクライニング' },
]

// 段階ごとに押せる操作（本番から戻すのは制限中は本体が 423・翌日から）
export function stageActions(stage, hasBaseline) {
  if (stage === 'eval') return [{ to: 'record', label: '記録だけにする', disabled: !hasBaseline }]
  if (stage === 'record') {
    return [
      { to: 'on', label: '本番にする', confirm: '本番にしますか？判定したらタイマーを止め、その時間は勉強時間・習慣に数えません。本番から戻すのは制限中はできず、翌日からになります。' },
      { to: 'eval', label: '評価に戻す' },
    ]
  }
  if (stage === 'on') {
    return [{ to: 'record', label: '記録だけに戻す', confirm: '明日から「記録だけ」に戻しますか？（制限中はできません）' }]
  }
  return []
}

// 混同行列（本体の report.matrix）→ 表の行 [{key, name, study, cells: [{key, n, bad}], total}]。
// bad＝勉強のラベルを「勉強ではない」とした（誤検知）マス
export function matrixRows(report) {
  const labels = report?.labels ?? []
  return labels.map((l) => {
    const row = report?.matrix?.[l.key] ?? {}
    const cells = VERDICT_COLS.map((c) => ({
      key: c.key,
      n: Number(row[c.key] ?? 0),
      bad: l.study && c.key !== 'study' && Number(row[c.key] ?? 0) > 0,
      hit: !l.study && c.key === l.key,
    }))
    return { key: l.key, name: l.name, study: l.study, cells, total: cells.reduce((a, c) => a + c.n, 0) }
  })
}

// 「勉強を勉強ではないとした割合」の1行（本体の summary）
export function falseText(summary) {
  if (!summary || !summary.study_minutes) return '勉強のラベルの記録がまだありません'
  const pct = Math.round((summary.study_false_rate ?? 0) * 1000) / 10
  return `勉強のラベル ${summary.study_minutes}分のうち「勉強ではない」とした分：${summary.study_false}分（${pct}%）`
}

// 見つけた割合の1行
export function foundText(summary) {
  if (!summary) return ''
  return ['phone', 'recline'].map((k) => {
    const n = summary[`${k}_minutes`] ?? 0
    if (!n) return `${KIND_NAME[k]}：記録なし`
    return `${KIND_NAME[k]}：${n}分のうち ${summary[`${k}_found`]}分を判定`
  }).join('・')
}

// 当たった割合（記録だけの段階の答え）
export function accuracyText(acc) {
  const a = acc?.record
  if (!a || !a.events) return 'まだ判定がありません'
  const rate = a.rate == null ? '-' : `${Math.round(a.rate * 100)}%`
  return `判定 ${a.events}回：はい ${a.yes}・いいえ ${a.no}・未回答 ${a.unanswered}（当たった割合 ${rate}）`
}

// しきい値の短い説明（null＝その条件を使わない／その判定をしない）
export function thresholdText(th) {
  if (!th) return '-'
  const f = (v, d = 2) => (v == null ? null : Number(v).toFixed(d))
  const phone = th.phone_score == null || th.pitch_down == null
    ? 'スマホ：判定しない'
    : `スマホ：確からしさ ${f(th.phone_score)} 以上・下向き ${f(th.pitch_down)} 以上・操作なし`
  const extra = [
    th.pitch_up != null ? `上向き ${f(th.pitch_up)} 以上` : '',
    th.drop_delta != null ? `顔と肩の縦の差 ${f(th.drop_delta)} 以上` : '',
  ].filter(Boolean)
  const rec = th.face_ratio == null || th.shoulder_ratio == null
    ? 'リクライニング：判定しない'
    : `リクライニング：顔の大きさ ${Math.round(th.face_ratio * 100)}% 以下・肩幅 ${Math.round(th.shoulder_ratio * 100)}% 以下${extra.length ? '・' + extra.join('・') : ''}`
  return `${phone}／${rec}`
}

// 経過秒 → 「3分12秒」
export function elapsedText(sec) {
  const s = Math.max(0, Math.floor(Number(sec) || 0))
  const m = Math.floor(s / 60)
  return m ? `${m}分${s % 60}秒` : `${s}秒`
}

// 判定の出来事の1行
export function eventText(e) {
  const ans = e.answer === 'yes' ? 'はい' : e.answer === 'no' ? 'いいえ' : '未回答'
  const stage = e.stage === 'on' ? '本番' : '記録だけ'
  const span = e.start === e.end ? e.start : `${e.start}〜${e.end}`
  return `${e.date?.slice(5) ?? ''} ${span} ${KIND_NAME[e.kind] ?? e.kind}（${e.minutes}分・${stage}・${ans}）`
}
