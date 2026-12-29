"""手元の時刻表から発車予定を出す（BusTimetable）。時刻はすべて架空。"""

import datetime
import json

import pytest

from keihan_tracker import BusTimetable, BusTimetableError
from keihan_tracker.train.state import JST


def _data(**changes) -> dict:
    data = {
        "stop_name": "例バス停", "source": "架空", "valid_from": "2027-01-04", "valid_until": "2027-03-31",
        "day_types": {"2027-01-11": "holiday"},
        "platforms": {"1": [
            {"route": "A", "destination": "甲行", "weekday": ["8:00", "24:10"], "saturday": ["9:00"], "holiday": ["10:00"]},
            {"route": "B", "destination": "乙行", "via": "丙", "weekday": ["7:30"], "saturday": [], "holiday": []},
        ]},
    }
    return data | changes


def at(month, day, hour, minute, second=0):
    return datetime.datetime(2027, month, day, hour, minute, second, tzinfo=JST)


def _times(table, now):
    return [b.scheduled for b in table.departures(1, now=now)]


@pytest.fixture
def table():
    return BusTimetable.model_validate(_data())


def test_load_and_sort_across_routes(tmp_path):
    path = tmp_path / "bus.json"
    path.write_text(json.dumps(_data(), ensure_ascii=False), encoding="utf-8")
    buses = BusTimetable.load(path).departures(1, now=at(1, 5, 7, 0))
    assert [(b.route, b.scheduled) for b in buses] == [("B", at(1, 5, 7, 30)), ("A", at(1, 5, 8, 0)), ("A", at(1, 6, 0, 10))]
    assert (buses[0].via, buses[0].stop_num) == ("丙", 1)


def test_departing_minute_is_kept_until_it_ends(table):
    assert at(1, 5, 8, 0) in _times(table, at(1, 5, 8, 0, 59))
    assert at(1, 5, 8, 0) not in _times(table, at(1, 5, 8, 1))


@pytest.mark.parametrize("day, hour", [(9, 9), (10, 10), (11, 10)])  # 土・日・day_types で指定した月曜
def test_day_types(table, day, hour):
    assert _times(table, at(1, day, 6, 0)) == [at(1, day, hour, 0)]


def test_after_midnight_uses_previous_service_day(table):
    # 1/9（土）0:05 には、1/8（金）の 24:10 の便が残っている
    assert _times(table, at(1, 9, 0, 5)) == [at(1, 9, 0, 10), at(1, 9, 9, 0)]
    # 有効期間の前日のダイヤは使わない
    assert _times(table, at(1, 4, 0, 5))[0] == at(1, 4, 7, 30)


def test_now_is_converted_to_jst(table):
    now = datetime.datetime(2027, 1, 4, 22, 45, tzinfo=datetime.timezone.utc)  # 1/5 7:45 JST
    assert _times(table, now)[0] == at(1, 5, 8, 0)
    with pytest.raises(ValueError, match="タイムゾーン"):
        table.departures(1, now=datetime.datetime(2027, 1, 5))


@pytest.mark.parametrize("now", [at(1, 3, 12, 0), at(4, 1, 0, 0)])
def test_out_of_period_is_an_error(table, now):
    with pytest.raises(BusTimetableError, match="期間外"):
        table.departures(1, now=now)


def test_unknown_platform_is_an_error(table):
    with pytest.raises(BusTimetableError, match="2 番のりば"):
        table.departures(2, now=at(1, 5, 7, 0))


def _route(**changes):
    return {"1": [{"route": "A", "destination": "甲行", "weekday": [], "saturday": [], "holiday": []} | changes]}


@pytest.mark.parametrize("terms, shown", [
    ([], False),
    ([{"start": "2027-01-05", "end": "2027-01-06"}], True),
    ([{"start": "2027-01-06", "end": "2027-01-07"}], False),
    ([{"start": "2027-01-04", "end": "2027-01-04"}, {"start": "2027-01-05", "end": "2027-01-05"}], True),
])
def test_school_term_only(terms, shown):
    data = _data(school_terms=terms, platforms=_route(weekday=["8:00"], school_term_only=True))
    assert bool(_times(BusTimetable.model_validate(data), at(1, 5, 7, 0))) is shown


@pytest.mark.parametrize("changes", [
    {"school_terms": [{"start": "2027-02-01", "end": "2027-01-01"}]},
    {"valid_until": "2027-01-01"},
    {"day_types": {"2027-01-11": "sunday"}},
    {"typo": 1},
    {"platforms": _route(weekday=["8:60"])},
    {"platforms": _route(weekday=["30:00"])},
    {"platforms": _route(weekday=["8:00", "08:00"])},
    {"platforms": {"1": [{"route": "A", "destination": "甲行", "weekday": []}]}},
])
def test_mistakes_in_the_file_are_errors(changes):
    with pytest.raises(ValueError):
        BusTimetable.model_validate(_data(**changes))
