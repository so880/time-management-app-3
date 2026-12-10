# -*- coding: utf-8 -*-
"""小窓（quick_widget.py）の部品。起動するのは quick_widget.py（プロセスの見分けにファイル名を使うため）。

Qt を使わない部分（テストから直接呼べる：backend/tests/test_quick_widget_logic.py・test_widget_session.py）
- clock.py    時間の数え方・表示の書き方
- tasks.py    タスクの一覧の作り方・板の行・記録の既定の名前（DEFAULT_TASK）
- state.py    計測中の状態ファイル（quick_widget_session.json：計測中の状態と送る前の記録の控え）・設定の直し方
- session.py  計測の流れ（TimerSession：始める・止める・何をやったか選ぶ・閉じる・引き継ぐ）と、記録の送り方・返事の読み方
- geometry.py 形・置き場所の大きさと位置・画面（モニター）の選び方の計算
- fatigue.py  「疲れた」ボタンの決まり（押す・取り消す・面に出す文。2026-12-03）

Qt を使う部分
- backend.py  本体との連絡（BackendClient：画面を止めない通信。設定・タスク・記録・ping・指示の受け取り）
- style.py    色・書体・描く道具・動きの道具
- shapes.py   面の中の配置・画面のふちの大きさ・動きの長さ
- face.py     面（パネル／細長いバー／四角・画面のふち・形の変わる途中）を描く部品
- buttons.py  面の上の押せる部品（丸いボタン・タスクのカプセル・「疲れた」のカプセル）
- picker.py   タスクを選ぶ板（開始前に選ぶ／終了時に何をやったか選ぶ）
- docking.py  置き場所・置いた画面・掴んで動かす間の行き先の候補（DockController）
- edge.py     ミニ表示（画面のふち）の大きさ・乗せると開く動き（EdgeController）
- app.py      小窓の本体（上の部品をつなぎ、操作に応える）
"""
