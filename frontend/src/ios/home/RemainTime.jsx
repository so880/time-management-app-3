// 今日まだ勉強できる時間（settings.daily_routine の時間帯の残り）。秒ごとに描き直すのはこの部品だけ
import { useNow } from '../../components/useNow.js'
import { fmtClock } from '../../lib/format.js'
import { todayIntervalsMs } from '../../lib/schedule.js'

// いま（ms）から、今日の勉強できる時間帯の残りの合計（秒）
export function remainStudySec(settings, now) {
  let totalMs = 0
  for (const [s, e] of todayIntervalsMs(settings, new Date(now))) if (now < e) totalMs += e - Math.max(now, s)
  return Math.floor(totalMs / 1000)
}

export default function RemainTime({ settings }) {
  const now = useNow(1000)
  const r = remainStudySec(settings, now)
  return <>{r <= 0 ? '本日は終了' : fmtClock(r)}</>
}
