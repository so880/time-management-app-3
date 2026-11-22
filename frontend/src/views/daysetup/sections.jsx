// 「やることを決める」の中身（並べ方は Layout.jsx）。m は DaySetup.jsx の useDaySetup の戻り値
import { workState } from '../../lib/daySetup.js'
import { AddControls, DoneList, RowList, SetupRow, WorkRow } from './parts.jsx'

// 見出しと説明
export const TEXT = {
  agenda: { title: '今日の予定', desc: '時間割・Google・Notion の予定です。空いている時間を見て、今日の必須を決めます' },
  forced: { title: '締切が近いもの（自動で必須）', desc: '期限切れ・今日・明日が締切のものは、自動で今日の必須になります（外せません）' },
  work: { title: '今日やる予定のもの（Notion の作業予定）', desc: 'Notion の作業予定に今日が入っているものです。スイッチを入れると今日の必須になります' },
  must: { title: 'ほかに今日の必須にするもの', desc: '昨日までの残りと、自分で足すものです。スイッチを切ると必須から外れます' },
  rest: { title: '必須にしないもの', desc: '締切がまだ先のものです。ルーレット項目として残ります' },
  habit: { title: '習慣（タイマーで自動完了）', desc: '時間帯に PC のタイマーで計測すると完了になります' },
  periodic: { title: '週単位・不定期', desc: '「そろそろ」が付いたものは、今日やるとちょうどよいものです' },
}

const rowEl = (m, r) => (
  <SetupRow key={r.key} row={r} tags={m.tags} today={m.today} tomorrow={m.tomorrow}
            onChange={(next) => m.update(r.key, next)} onRemove={() => m.remove(r.key)}
            onDone={m.isCarried(r) ? () => m.markDone(r) : null} />
)

export function ForcedBody({ m }) {
  return (
    <RowList count={m.groups.forced.length} empty="締切が近いものはありません">
      {m.groups.forced.map((r) => rowEl(m, r))}
    </RowList>
  )
}

export function WorkBody({ m }) {
  return (
    <RowList count={m.work.length} empty="Notion の作業予定に今日が入っているものはありません">
      {m.work.map((w) => (
        <WorkRow key={w.asg_id} w={w} rows={m.rows} today={m.today} tomorrow={m.tomorrow} onToggle={m.setWork} />
      ))}
    </RowList>
  )
}

export function MustBody({ m }) {
  return (
    <>
      <RowList count={m.groups.must.length} empty="まだありません。下の「1件追加」で足せます">
        {m.groups.must.map((r) => rowEl(m, r))}
      </RowList>
      <AddControls onAdd={m.addRow} onPaste={m.addPasted} />
      <DoneList rows={m.doneRows} onUndo={m.undoDone} />
    </>
  )
}

export function RestBody({ m }) {
  return (
    <RowList count={m.groups.rest.length} empty="ありません">
      {m.groups.rest.map((r) => rowEl(m, r))}
    </RowList>
  )
}

// 作業予定のうち、必須に入っている件数
export const workOnCount = (m) => m.work.filter((w) => workState(m.rows, w, m.tomorrow).on).length
