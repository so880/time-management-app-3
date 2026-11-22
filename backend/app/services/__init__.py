"""サービス層：複数の API から使う「判定・規則」の処理（ルートを持たない）。

API のモジュール（*_api.py・gcal_sync・notion_sync など）はここを読み、API どうしで読み合わない。
下から順に（上は下だけを読む）:
- google_events … 保存済みの Google の予定を読む（google_events テーブル）
- habit_options … 習慣ごとの設定（画角外・記録だけ・在席率）。settings の habit_options / presence_*
- quota         … やること（必須・習慣・週単位）とその日のノルマの判定。完了記録を作る唯一の場所
- exemptions    … 面接などの特例の申請と Claude の決定（決定ファイル）
- gate          … 解放判定（gate_today）。上の4つを使う
- presence      … 在席の確かめ（タイマーの分のうち、カメラで席にいた分）
- activity      … 勉強ではない状態（スマホ・深くもたれた姿勢）の判定。presence を使う
- autotimer     … 自動のタイマー（カメラと PC の様子から始める・止める・保留への答え）。上のすべてを使う
"""
