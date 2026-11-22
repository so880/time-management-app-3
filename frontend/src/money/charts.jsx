// 💰 マネータブのグラフ（集計と推移の折れ線）。MoneyIos.jsx から分けた
// 色は tokens.css の --chart-*（黒テーマの値は前と同じ。白テーマでも読める濃さ）
import { yen, yenShort } from './logic.js'

/* ---------- 折れ線グラフ（旧 chartSVG） ---------- */
export function LineChart({ series }) {
  const { values: vals, labels } = series
  const w = 640; const h = 210; const pl = 56; const pr = 14; const pt = 16; const pb = 30
  const iw = w - pl - pr; const ih = h - pt - pb
  let max = 1
  vals.forEach((v) => { if (v > max) max = v })
  const x = (i) => (vals.length <= 1 ? pl + iw / 2 : pl + (iw * i) / (vals.length - 1))
  const y = (v) => pt + ih - (v / max) * ih
  const pts = vals.map((v, i) => `${x(i)},${y(v)}`).join(' ')
  const idxs = vals.length > 2 ? [0, Math.floor((vals.length - 1) / 2), vals.length - 1]
    : vals.map((_, i) => i)
  return (
    <svg viewBox={`0 0 ${w} ${h}`} className="m-chart" role="img"
         aria-label={`通常支出の推移（${labels[0] ?? ''}〜${labels[labels.length - 1] ?? ''}・最大 ${yen(max)}）`}>
      {[0, 0.5, 1].map((f) => {
        const gy = pt + ih - f * ih
        return (
          <g key={f}>
            <line x1={pl} y1={gy} x2={w - pr} y2={gy} stroke="var(--chart-grid)" />
            <text x={pl - 6} y={gy + 4} textAnchor="end" fontSize="11" fill="var(--chart-axis)">
              {yenShort(max * f)}
            </text>
          </g>
        )
      })}
      <polyline points={pts} fill="none" stroke="var(--chart-green)" strokeWidth="2" />
      {vals.map((v, i) => (v > 0
        ? <circle key={i} cx={x(i)} cy={y(v)} r="3" fill="var(--chart-green)"><title>{labels[i]} {yen(v)}</title></circle>
        : null))}
      {[...new Set(idxs)].map((i) => (
        <text key={i} x={x(i)} y={h - 8} textAnchor="middle" fontSize="11" fill="var(--chart-axis)">
          {labels[i]}
        </text>
      ))}
    </svg>
  )
}
