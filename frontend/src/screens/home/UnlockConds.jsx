// 解除の条件：「どの条件がまだか」を時間つきで見せる
// - CondStrip：開かなくても見える短い列（見出しの右）。必須・習慣・勉強・ゲームの時間帯を、済み／まだ で
// - CondList：状態カプセル（Island）を広げたときのチェックリスト。まだの習慣はその時間帯と「いま時間外」などを添える
// データは HomeIos の home（gate＝/api/gate/status、study.todayMin・study.target）だけを使う（読むだけ）。数え方は unlockConds.js
import { IconCheck } from './icons.jsx'
import { hmToMin } from '../../lib/format.js'
import { habitState } from './unlockConds.js'
import { habitStartedText, isHabitStarted } from '../../lib/habitLevel.js'

export function CondStrip({ m, todayMin, target }) {
  if (!m) return null
  const item = (key, ok, label, value, extra) => (
    <span key={key} className={'hdc-chip' + (ok ? ' ok' : '')}>
      {ok ? <IconCheck className="hdc-ic" /> : <span className="hdc-dot" aria-hidden="true" />}
      <span className="hdc-l">{label}</span><b className="hd-num">{value}</b>{extra && <span className="hdc-x">{extra}</span>}
    </span>
  )
  return (
    <div className="hdc-strip" aria-label="解除の条件">
      {m.req.length > 0 && item('req', m.reqDone >= m.req.length, '必須', `${m.reqDone}/${m.req.length}`)}
      {/* ✓ は解除の条件として満たしたか（本体の done＝完了だけ）。着手は「着手◯」と添えるだけ */}
      {item('habit', m.hGateOk >= m.habits.length, '習慣', `${m.hDone}/${m.habits.length}`, m.hStarted > 0 ? `着手${m.hStarted}` : null)}
      {item('study', m.studyOk, '勉強', `${todayMin}/${target}分`, m.studyOk ? null : `あと${m.studyLeft}分`)}
      {item('win', m.inWindow, 'ゲーム', `${m.gw.start}–${m.gw.end}`, m.inWindow ? null : 'いま時間外')}
    </div>
  )
}

export function CondList({ m, todayMin, target, nowMin, targetLocked }) {
  if (!m) return null
  const open = m.habits.filter((h) => !h.done)
  const reqOpen = m.req.filter((r) => !(r.checked || r.done))
  return (
    <div className="hdc-list">
      <p className="hdc-h">サイトの解除（必須と今日の習慣）</p>
      <ul>
        {m.req.length > 0 && (
          <li className={reqOpen.length ? '' : 'ok'}>
            <span className="hdc-mark" aria-hidden="true">{reqOpen.length ? '' : <IconCheck />}</span>
            <span className="hdc-t">必須 <b className="hd-num">{m.reqDone}/{m.req.length}</b>{reqOpen.length > 0 && <em>{reqOpen.slice(0, 2).map((r) => r.title).join('・')}{reqOpen.length > 2 ? ` ほか${reqOpen.length - 2}件` : ''}</em>}</span>
          </li>
        )}
        {open.map((h) => {
          const st = habitState(h, nowMin)
          return (
            <li key={h.id ?? h.title} className={st.tone}>
              <span className="hdc-mark" aria-hidden="true" />
              <span className="hdc-t">{h.title}<em className="hd-num">{st.win}・{st.note}{isHabitStarted(h) ? `・${habitStartedText(h)}` : ''}</em></span>
            </li>
          )
        })}
        {m.habits.length > 0 && open.length === 0 && m.hDone >= m.habits.length && (
          <li className="ok"><span className="hdc-mark" aria-hidden="true"><IconCheck /></span><span className="hdc-t">今日の習慣 {m.hDone}/{m.habits.length} すべて完了</span></li>
        )}
      </ul>
      <p className="hdc-h">ゲームの解除（上に加えて）</p>
      <ul>
        <li className={m.studyOk ? 'ok' : ''}>
          <span className="hdc-mark" aria-hidden="true">{m.studyOk ? <IconCheck /> : ''}</span>
          <span className="hdc-t">勉強 <b className="hd-num">{todayMin}/{target}分</b>{!targetLocked && '（仮）'}<em>{m.studyOk ? '目標を達成' : `あと${m.studyLeft}分（席にいた時間）`}</em></span>
        </li>
        <li className={m.inWindow ? 'ok' : ''}>
          <span className="hdc-mark" aria-hidden="true">{m.inWindow ? <IconCheck /> : ''}</span>
          <span className="hdc-t">時間帯 <b className="hd-num">{m.gw.start}–{m.gw.end}</b><em>{m.inWindow ? 'いま時間内' : nowMin < (hmToMin(m.gw.start) ?? 0) ? `いま時間外・${m.gw.start}から` : 'いま時間外・今日は終了'}</em></span>
        </li>
      </ul>
      {(m.unlockWindow || m.exempt) && (
        <p className="hdc-special">
          {m.exempt && <>特例：「{m.exempt.title}」{m.exempt.start}–{m.exempt.end}（すべての制限を外しています）</>}
          {m.unlockWindow && <>承認された解除：{m.unlockWindow.start}–{m.unlockWindow.end}</>}
        </p>
      )}
    </div>
  )
}
