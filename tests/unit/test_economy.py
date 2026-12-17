from lol_agent.domain.economy import hoarding_windows, purchases, spending_review, unspent_series
from lol_agent.domain.review import Frame, Match


def build(unspent, opponent=None, *, gap_ms=60000):
    frames = []
    for index, value in enumerate(unspent, start=1):
        frames.append(Frame(minute=index, player_gold=value * 2, timestamp_ms=index * gap_ms,
                            current_gold=value,
                            opponent_current_gold=None if opponent is None else opponent[index - 1]))
    return Match(match_id="DEMO-UNSPENT", server="艾欧尼亚", patch="16.22", frames=frames)


def test_unspent_series_reports_both_sides():
    match = build([400, 1600, 1500, 300], opponent=[100, 200, 900, 950])
    series = unspent_series(match)
    assert [point["unspent"] for point in series] == [400, 1600, 1500, 300]
    assert [point["delta"] for point in series] == [300, 1400, 600, -650]
    assert series[1]["source"] == "DEMO-UNSPENT@2m-unspent"


def test_purchases_detect_gold_drops_only():
    match = build([400, 1600, 1500, 300])
    points = purchases(match)
    # 1600 → 1500 只降了 100，低于默认 300 的下限，不算购买。
    assert [(point["minute"], point["spent"]) for point in points] == [(4, 1200)]


def test_purchases_skip_discontinuous_frames():
    match = Match(match_id="DEMO-GAP", server="艾欧尼亚", patch="16.22", frames=[
        Frame(minute=1, player_gold=2000, timestamp_ms=60000, current_gold=1600),
        Frame(minute=3, player_gold=4000, timestamp_ms=180000, current_gold=200),
    ])
    assert purchases(match) == []


def test_hoarding_windows_need_two_consecutive_minutes():
    match = build([200, 1500, 1600, 400, 1400])
    windows = hoarding_windows(match, threshold=1300)
    assert windows == [{"start_minute": 2, "end_minute": 3, "minutes": 2, "peak": 1600,
                        "source": "DEMO-UNSPENT@3m-unspent",
                        "text": "2–3 分钟可用金币持续不低于 1300，最高 1600 金币"}]


def test_spending_review_text_carries_sources():
    match = build([400, 1600, 1500, 300])
    result = spending_review(match)
    assert result["purchases"] and result["hoarding"]
    assert "[DEMO-UNSPENT@4m-unspent]" in result["text"]
    assert result["sources"]["DEMO-UNSPENT@4m-unspent"] == "4 分钟可用金币 300"


def test_spending_review_without_unspent_data():
    match = Match(match_id="DEMO-NO-UNSPENT", server="艾欧尼亚", patch="16.22",
                  frames=[Frame(minute=1, player_gold=500, timestamp_ms=60000)])
    assert spending_review(match)["code"] == "unspent_missing"
    assert spending_review(None)["code"] == "match_missing"
