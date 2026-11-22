// 「マネー」タブの見せ方。データと操作は money/MoneyIos.jsx が MoneyContext で渡す（useMoney）
// - 残りが主役：左は今月の予算（仕送り）を 1 つの大きなドーナツで（固定費・通常支出・残り）。月ごとの使用率は「推移」のシートへ
// - 右に通常支出の内訳（小さなドーナツ）と見直し
// - 記録の一覧・入力・推移のグラフ・取り込みは、ふだんはしまっておき、押したときだけシートで開く。1720×640 でスクロールなし
// 部品：money/MoneyCharts.jsx（図）・money/MoneyRecords.jsx（記録の一覧）・money/MoneySheets.jsx（シートと道具）
import { useRef, useState } from 'react'
import { LargeTitle, Group, Menu, Note, Pill, Row, Section, SoftPage, SoftSheet, useMedia, WIDE } from './parts.jsx'
import { IconArrowUp, IconChart, IconList, IconPlus, IconSparkles, IconYen } from './icons.jsx'
import { useMoney } from './money/MoneyContext.js'
import { BudgetDonut, Donut, Trend, UsageBars } from './money/MoneyCharts.jsx'
import MoneyRecords from './money/MoneyRecords.jsx'
import { TITLE, useMoneySheets } from './money/MoneySheets.jsx'

const INSIGHT_TONE = { warn: 'orange', good: 'green' }

export default function MoneySoft() {
  const { insights, aiBusy, runAiReview, aiReviewText, aiKeySet } = useMoney()
  const s = useMoneySheets()
  const wide = useMedia(WIDE)
  const recRef = useRef(null)
  const trendRef = useRef(null)
  const [rec, setRec] = useState(false)
  const [trend, setTrend] = useState(false)
  const head = (
    <LargeTitle title="マネー" sub={`${new Date().getMonth() + 1}月`}
                actions={<>
                  <Pill btnRef={recRef} icon={<IconList />} onClick={() => setRec(true)}>記録を見る</Pill>
                  <Pill btnRef={trendRef} icon={<IconChart />} onClick={() => setTrend(true)}>推移</Pill>
                  <Pill btnRef={s.addRef} tone="solid" icon={<IconPlus />} onClick={s.openAdd}>記録</Pill>
                  <Menu btnRef={s.menuRef} items={[
                    ...s.toolItems, { divider: true },
                    { id: 'allow', label: '仕送りを変更', icon: <IconYen />, onClick: s.openAllow },
                    { id: 'order', label: '道具の並び替え', icon: <IconArrowUp />, onClick: s.openOrder },
                  ]} />
                </>} />
  )
  const overlay = (
    <>
      {s.sheets}
      <SoftSheet open={rec} onClose={() => setRec(false)} originRef={recRef} title="記録" wide>
        <MoneyRecords />
      </SoftSheet>
      <SoftSheet open={trend} onClose={() => setTrend(false)} originRef={trendRef} title="集計と推移" wide>
        <Trend />
        <Section title={TITLE.usage} aside="仕送りに対して・右端が今月"><UsageBars /></Section>
      </SoftSheet>
    </>
  )
  return (
    <SoftPage className="msf msf-b" head={head} overlay={overlay} bodyClassName={wide ? 'msf-fill' : ''}>
      <div className="msf-cols">
        <div className="msf-main">
          <BudgetDonut allowRef={s.allowRef} onAllow={s.openAllow} />
        </div>
        <div className="msf-rest">
          <Section title="通常支出の内訳"><Donut small /></Section>
          <Section title={TITLE.insights} aside={
            <button type="button" className="msf-ai-link" onClick={runAiReview} disabled={aiBusy}>
              <IconSparkles />{aiBusy ? 'AI が作成中…' : 'AI にレビューを頼む'}
            </button>
          }>
            <Group>
              {insights.map((it) => (
                <Row key={it.type + ':' + it.text} lead={<span className={'msf-dot ' + (INSIGHT_TONE[it.type] ?? 'tint')} />} title={it.text} />
              ))}
            </Group>
            {!aiKeySet && <Note className="msf-ai-note">API キーを設定すると AI の月次レビューが使えます（「…」› AI 判定の設定）。</Note>}
            {aiReviewText && <p className="msf-ai-out">{aiReviewText}</p>}
          </Section>
        </div>
      </div>
    </SoftPage>
  )
}
