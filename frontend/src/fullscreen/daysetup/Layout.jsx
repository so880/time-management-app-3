// 2列：左＝決めるもの（締切・シートの今日やる分（読むだけ）・ほかの必須）、右＝見るもの（今日の予定・習慣・週単位）。
// 習慣は今日の予定にも時間帯で出るので、右下では件数だけ（開くと一覧）
// 「今日を始める」は下に固定。列の中身が多いときは列の中だけが動く（画面全体は動かない）
import { Agenda, Card, Disclosure, HabitList, PeriodicList, SetupHead, StartBar, useTodayAgenda } from './parts.jsx'
import { ForcedBody, MustBody, RestBody, SheetBody, TEXT } from './sections.jsx'

export default function Layout({ m }) {
  const agenda = useTodayAgenda(m.today)
  const habits = m.setup.habits ?? []
  const periodic = m.setup.periodic ?? []
  return (
    <div className="dsx sft">
      <SetupHead today={m.today} />
      <main className="dsx-body">
        <div className="dsx-grid">
          <div className="dsx-col" aria-label="今日の必須を決める">
            <Card id="forced" tone="orange" {...TEXT.forced} count={m.groups.forced.length}>
              <ForcedBody m={m} />
            </Card>
            {m.sheet && !['off', 'not_set'].includes(m.sheet.state) && (
              <Card id="sheet" tone="sheet" {...TEXT.sheet}
                    count={(m.sheet.today_tasks ?? []).filter((t) => t.name && !t.done).length}>
                <SheetBody m={m} />
              </Card>
            )}
            <Card id="must" {...TEXT.must} count={m.groups.must.length}>
              <MustBody m={m} />
              {m.groups.rest.length > 0 && (
                <div className="dsx-in-card">
                  <Disclosure id="rest" title={TEXT.rest.title} summary={`${m.groups.rest.length} 件・${TEXT.rest.desc}`}>
                    <RestBody m={m} />
                  </Disclosure>
                </div>
              )}
            </Card>
          </div>
          <aside className="dsx-col dsx-col-side" aria-label="今日の予定と習慣">
            <Card id="agenda" {...TEXT.agenda}>
              <Agenda agenda={agenda} />
            </Card>
            <div className="dsx-card dsx-card-flat">
              <Disclosure id="habit" title={TEXT.habit.title} summary={`${habits.length} 件・${TEXT.habit.desc}`}>
                <HabitList habits={habits} />
              </Disclosure>
              <Disclosure id="periodic" title={TEXT.periodic.title}
                          summary={`${periodic.length} 件` + (periodic.some((p) => p.due) ? `・そろそろ ${periodic.filter((p) => p.due).length} 件` : '')}>
                <PeriodicList periodic={periodic} />
              </Disclosure>
            </div>
          </aside>
        </div>
      </main>
      <StartBar nMust={m.nMust} nRoulette={m.nRoulette} nDone={m.doneRows.length} busy={m.busy} onSubmit={m.submit} />
    </div>
  )
}
