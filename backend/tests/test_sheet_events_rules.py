"""シートの写しが作った予定（印つき）の扱い（2026-12-03 依頼者の決定 3）：
- 面接などの特例（services/gate._calendar_exemptions）にしない：締切（T…）も予定タブの行（E…）も
- カメラ停止（services/camera_windows）：締切（T…）は使わない、予定（E…）は今までどおり使う
- 印の無い予定は今までどおり（ほかの判定は変えない）
"""
from app import gcal_sync, models
from app.services import camera_windows, gate

DAY = "2026-12-10"


def _ev(db, title, start="10:00", end="11:00", sheet_id="", event_id="ev"):
    db.add(models.GoogleEvent(event_id=event_id + title, title=title, allday=False, date=DAY, end_date=DAY,
                              start=start, end=end, location="", created="2026-12-01T09:00:00",
                              recurring=False, owned_by_me=True, sheet_id=sheet_id))
    db.commit()


def test_same_interview_without_tag_is_exempt_but_tagged_is_not(db):
    _ev(db, "A社 一次面接")
    assert [w["title"] for w in gate._calendar_exemptions(db, DAY)] == ["A社 一次面接"]
    db.query(models.GoogleEvent).delete()
    db.commit()
    _ev(db, "【面接関係】A社 一次面接", sheet_id="E005")
    assert gate._calendar_exemptions(db, DAY) == []
    _ev(db, "【就活・締切】A社 面接", start="13:00", end="14:00", sheet_id="T012", event_id="x")
    assert gate._calendar_exemptions(db, DAY) == []


def test_exemption_windows_only_lose_tagged_events(db):
    _ev(db, "B社 面接", start="09:00", end="10:00")
    _ev(db, "C社 面接", start="15:00", end="16:00", sheet_id="E010")
    titles = [w["title"] for w in gate.exemption_windows(db, DAY)]
    assert titles == ["B社 面接"]


def test_camera_off_uses_event_rows_but_not_deadlines(db):
    _ev(db, "【面接関係】D社 面接", start="10:00", end="11:00", sheet_id="E001")
    _ev(db, "【就活・締切】E社 面接の書類", start="13:00", end="14:00", sheet_id="T003", event_id="t")
    _ev(db, "F社 面接", start="17:00", end="18:00")
    wins = [(w["start"], w["end"]) for w in camera_windows.camera_off_windows(db, DAY) if w["source"] == "event"]
    assert wins == [("09:00", "12:00"), ("16:00", "19:00")]   # T003 の締切は入らない


def test_deadline_with_time_is_not_a_class_block(db):
    _ev(db, "【大学・締切】レポート", start="09:00", end="10:00", sheet_id="T001")
    _ev(db, "【大学】実験", start="13:00", end="14:30", sheet_id="E002", event_id="e")
    assert [b["title"] for b in camera_windows.class_blocks(db, DAY)] == ["【大学】実験"]


def test_pull_saves_sheet_tag(db, monkeypatch):
    db.add(models.Setting(key="gas_url", value='"https://example.invalid/exec"'))
    db.add(models.Setting(key="gas_token", value='"t"'))
    db.commit()
    events = [
        {"id": "a", "title": "【大学】実験", "date": DAY, "endDate": DAY, "start": "09:00", "end": "10:00",
         "allday": False, "sheetId": "e001"},
        {"id": "b", "title": "面接", "date": DAY, "endDate": DAY, "start": "11:00", "end": "12:00", "allday": False},
        {"id": "c", "title": "x", "date": DAY, "endDate": DAY, "allday": True, "sheetId": "<script>"},
    ]
    monkeypatch.setattr(gcal_sync, "_post_gas", lambda url, payload, timeout=60: {"ok": True, "events": events})
    gcal_sync.pull_google_events(db)
    rows = {r.event_id: r.sheet_id for r in db.query(models.GoogleEvent).all()}
    assert rows == {"a": "E001", "b": "", "c": gcal_sync.SHEET_TAG_ODD}


def test_odd_tags_are_still_sheet_events_and_never_exempt(db, monkeypatch):
    """点検 1：印の形が T/E＋数字でなくても、印があれば特例にしない（人が ID を書き換えた・桁が多い・全角・空白つき）。
    形の違う印は、カメラの「締切（T…）は止めない」には当たらない（今までどおり止める）"""
    db.add(models.Setting(key="gas_url", value='"https://example.invalid/exec"'))
    db.add(models.Setting(key="gas_token", value='"t"'))
    db.commit()
    tags = {"x1": "X1", "long": "E123456789", "word": "面接1", "zen": "Ｔ０１２", "sp": " e7 ", "blank": "  ",
            "lower": "t5x", "none": None}
    events = [{"id": k, "title": f"{k} 一次面接", "date": DAY, "endDate": DAY, "start": "10:00", "end": "11:00",
               "allday": False, "created": "2026-12-01T09:00:00", "recurring": False, "ownedByMe": True,
               **({} if v is None else {"sheetId": v})} for k, v in tags.items()]
    events.append({"id": "plain", "title": "plain 一次面接", "date": DAY, "endDate": DAY, "start": "15:00",
                   "end": "16:00", "allday": False, "created": "2026-12-01T09:00:00", "recurring": False,
                   "ownedByMe": True})
    monkeypatch.setattr(gcal_sync, "_post_gas", lambda url, payload, timeout=60: {"ok": True, "events": events})
    gcal_sync.pull_google_events(db)
    rows = {r.event_id: r.sheet_id for r in db.query(models.GoogleEvent).all()}
    odd = gcal_sync.SHEET_TAG_ODD
    assert rows == {"x1": odd, "long": odd, "word": odd, "zen": "T012", "sp": "E7", "blank": odd, "lower": odd,
                    "none": "", "plain": ""}
    # 特例になるのは印の無い予定だけ
    assert sorted(w["title"] for w in gate._calendar_exemptions(db, DAY)) == ["none 一次面接", "plain 一次面接"]
    # カメラ：形の正しい T…（zen）だけ止めない。形の違う印は今までどおり止める
    kept = sorted(g["id"] for g in camera_windows.google_timed_events(db, DAY))
    assert kept == sorted(k for k in rows if k != "zen")
    assert gcal_sync.clean_sheet_tag("") == "" and gcal_sync.clean_sheet_tag(None) == ""
