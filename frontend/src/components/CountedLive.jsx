// 計測中の「計測 ○分／数えた ○分」と、数えていないときの理由・次にすること（2026-12-01）
// ホームのいま・アプリの集中モード・習慣の全画面ロックで使う。数は lib/timerLive.js の liveCounts（本体の数える分）
// - 数えていない（席にいない・暗すぎる・カメラが使えない・カメラ停止の時間 など）：理由と「今は数えていません」をオレンジで
// - 自動のタイマー：答えるまで数えない
import { countedLine, uncountedText } from '../lib/timerLive.js'

// 止めたあとの「計測 205分のうち、数えたのは 6分（席にいた時間）／数えなかった内訳：カメラ停止 129分・席にいない 70分」
// c は本体の services/counting.summary（集中モードの pending_review.counted）。古い記録で無ければ出さない
export function CountedSummary({ c }) {
  if (!c || !(c.measured_min > 0)) return null
  const all = c.uncounted_min <= 0
  return (
    <div className={'cl-sum' + (all ? '' : ' warn')} role="status">
      <p>{all ? `計測 ${c.measured_min}分をすべて数えました`
        : `計測 ${c.measured_min}分のうち、数えたのは ${c.credited_min}分（席にいた時間）`}</p>
      {!all && c.uncounted?.length > 0 && <p className="cl-hint">数えなかった内訳：{uncountedText(c.uncounted)}</p>}
    </div>
  )
}

export default function CountedLive({ counts, className = '' }) {
  if (!counts) return null
  if (counts.auto) {
    return <p className={'cl-line ' + className}>計測 {counts.measured}分・何をしていたか答えるまで数えません</p>
  }
  return (
    <div className={'cl ' + className} role="status" aria-live="polite">
      <p className="cl-line">{countedLine(counts)}{!counts.gating && <span className="cl-note">（計測した分をそのまま数えます）</span>}</p>
      {!counts.counting && (
        <>
          <p className="cl-warn">{counts.message}</p>
          {counts.hint && <p className="cl-hint">{counts.hint}</p>}
        </>
      )}
    </div>
  )
}
