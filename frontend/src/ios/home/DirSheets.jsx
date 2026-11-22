// ホームのシート：自分で選ぶ／ほかの情報（抽選結果はリールの下にその場で出す：RouletteStage.jsx）
// 中身は PickBody（下）と MoreContent.jsx。ここは「どこから開いたか」と動きだけを持つ
import Sheet from './Sheet.jsx'
import MoreContent from './MoreContent.jsx'

// 「何をやる？」：今日の必須・習慣・ルーレット項目から選ぶか、自由に入力して、すぐ集中モードを始める
function PickBody({ pick }) {
  const { lists, free, setFree, startPicked } = pick
  return (
    <>
      <p className="hm-sheet-note">押すとすぐ集中モードが始まります（習慣は規定時間で自動完了）</p>
      {!lists && <p className="hm-sheet-note">読み込み中…</p>}
      {lists && [['今日の必須', lists.must], ['今日の習慣', lists.habits], ['ルーレット項目', lists.roulette]]
        .map(([label, items]) => items.length > 0 && (
          <section key={label} className="hm-gw" aria-label={label}>
            <h4 className="hm-gh">{label}</h4>
            <div className="hm-group">
              {items.map((t) => (
                <button key={t} type="button" className="hm-row hm-row-btn hm-pick" onClick={() => startPicked(t)}>
                  <span className="hm-row-body"><span className="hm-row-title">{t}</span></span>
                </button>
              ))}
            </div>
          </section>
        ))}
      {lists && lists.must.length + lists.habits.length + lists.roulette.length === 0 && (
        <p className="hm-sheet-note">候補がありません。下に入力して始められます。</p>
      )}
      <section className="hm-gw" aria-label="自由入力">
        <h4 className="hm-gh">自由入力</h4>
        <div className="hm-group">
          <div className="hm-row hm-free">
            <input type="text" className="hm-field" value={free} placeholder="例：レポートの下書き" aria-label="自由入力"
                   onChange={(e) => setFree(e.target.value)}
                   onKeyDown={(e) => { if (e.key === 'Enter') startPicked(free) }} />
            <button type="button" className="hm-text hm-strong" onClick={() => startPicked(free)} disabled={!free.trim()}>開始</button>
          </div>
        </div>
      </section>
    </>
  )
}

export default function DirSheets({ home, origins, moreOpen, setMoreOpen }) {
  const { pick } = home.roulette
  return (
    <>
      <Sheet open={pick.open} onClose={pick.close} originRef={origins.pick} title="何をやる？"><PickBody pick={pick} /></Sheet>
      <Sheet open={moreOpen} onClose={() => setMoreOpen(false)} originRef={origins.more} title="ほかの情報" wide>
        <MoreContent home={home} onClose={() => setMoreOpen(false)} />
      </Sheet>
    </>
  )
}
