// 計測中の経過時間（ヒーローの大きな時計）。秒ごとに描き直すのはこの部品だけ（ホーム全体は描き直さない）
// wst：小窓の状態（lib/widgetStatus.js の useWidgetStatus）
import { fmtClock } from '../../lib/format.js'
import { useLiveSeconds } from '../../lib/widgetStatus.js'
import RollingNumber from './RollingNumber.jsx'

export default function LiveClock({ wst, className = '' }) {
  const sec = useLiveSeconds(wst)
  return <RollingNumber value={fmtClock(sec)} className={className} />
}
