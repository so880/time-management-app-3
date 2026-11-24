// ホーム（ほかの情報）の部品：消化率の横棒。色の境目は lib/rate.js（習慣の達成率と同じ）
import { RATE_COLOR, rateTone } from '../../lib/rate.js'

function HBar({ label, done, total, pct }) {
  const p = pct ?? (total > 0 ? Math.round((done / total) * 100) : null)
  return (
    <div className="habit-rate">
      <span className="habit-rate-label">{label}</span>
      <div className="habit-rate-track">
        <div className="habit-rate-fill"
             style={{ width: `${p ?? 0}%`, background: RATE_COLOR[rateTone(p ?? 0)] }} />
      </div>
      <span className="habit-rate-val">{p == null ? '—' : total != null ? `${done}/${total}` : `${p}%`}</span>
    </div>
  )
}

export default HBar
