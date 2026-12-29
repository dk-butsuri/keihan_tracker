"""
手元の時刻表ファイル（JSON）から、バス停の発車予定を出す。通信はしない。
リアルタイムの位置・遅れは分からないので、BusArrival とは別の型（ScheduledBus）で返す。
"""

from dataclasses import dataclass
from pathlib import Path
from typing import Literal, Optional
import datetime
import re

from pydantic import BaseModel, ConfigDict, field_validator, model_validator

from ..train.state import JST

DayType = Literal["weekday", "saturday", "holiday"]


class BusTimetableError(ValueError):
    """時刻表の有効期間外、または時刻表にないのりばを指定した。"""


@dataclass(frozen=True, slots=True)
class ScheduledBus:
    """
    時刻表の1便。遅れや運休は反映されない。
    - scheduled: 定刻（JST の datetime）
    - stop_num: のりば番号
    """
    route: str
    destination: str
    via: str
    scheduled: datetime.datetime
    stop_num: int


def _minutes(hhmm: str) -> int:
    hour, minute = hhmm.split(":")
    return int(hour) * 60 + int(minute)


class SchoolTerm(BaseModel):
    """授業のある期間（両端を含む）。"""
    model_config = ConfigDict(extra="forbid")

    start: datetime.date
    end: datetime.date

    @model_validator(mode="after")
    def _check_order(self) -> "SchoolTerm":
        if self.end < self.start:
            raise ValueError("end が start より前です")
        return self


class BusTimetableRoute(BaseModel):
    """
    1系統・1行先の発車時刻。運行のない曜日も [] と明示する（書き忘れと区別するため）。
    school_term_only は「学休期運休」の便。BusTimetable.school_terms の期間だけ返す。
    """
    model_config = ConfigDict(extra="forbid")

    route: str
    destination: str
    via: str = ""
    weekday: list[str]
    saturday: list[str]
    holiday: list[str]  # 日曜・祝日
    school_term_only: bool = False

    @field_validator("weekday", "saturday", "holiday")
    @classmethod
    def _check_times(cls, times: list[str]) -> list[str]:
        for t in times:
            if re.fullmatch(r"[0-2]?[0-9]:[0-5][0-9]", t) is None:
                raise ValueError(f"時刻は HH:MM（0:00〜29:59）で書いてください: {t!r}")
        if len({_minutes(t) for t in times}) != len(times):
            raise ValueError("同じ時刻が重複しています")
        return times


class BusTimetable(BaseModel):
    """
    1つのバス停の時刻表。BusTimetable.load(path) で JSON から読む。
    - valid_from, valid_until: 有効期間（両端を含む）。期間外は古い時刻を返さず BusTimetableError にする
    - source: 時刻の出典
    - day_types: 曜日どおりでない日の種別。祝日は自動判定しないので、ここに書く
    - school_terms: 授業のある期間。school_term_only の便は、この期間の外では返さない
    - platforms: のりば番号 → 系統のリスト
    """
    model_config = ConfigDict(extra="forbid")

    stop_name: str
    source: str
    valid_from: datetime.date
    valid_until: datetime.date
    day_types: dict[datetime.date, DayType] = {}
    school_terms: list[SchoolTerm] = []
    platforms: dict[int, list[BusTimetableRoute]]

    @model_validator(mode="after")
    def _check_period(self) -> "BusTimetable":
        if self.valid_until < self.valid_from:
            raise ValueError("valid_until が valid_from より前です")
        return self

    @classmethod
    def load(cls, path: str | Path) -> "BusTimetable":
        """JSON（UTF-8）を読む。形式の誤りは pydantic.ValidationError（ValueError の一種）。"""
        return cls.model_validate_json(Path(path).read_text(encoding="utf-8-sig"))

    def day_type(self, date: datetime.date) -> DayType:
        """その日のダイヤ種別。day_types の指定を曜日より優先する。"""
        if date in self.day_types:
            return self.day_types[date]
        return "holiday" if date.weekday() == 6 else "saturday" if date.weekday() == 5 else "weekday"

    def departures(self, stop_num: int = 1, *, now: Optional[datetime.datetime] = None) -> list[ScheduledBus]:
        """
        now（省略時は現在時刻）の分以降に出る、その日の残りの便を時刻順に返す。
        24:10 のような時刻は前日のダイヤの便として、日付が変わった後も返す。
        now にはタイムゾーンつきの datetime を渡す。
        """
        if now is None:
            now = datetime.datetime.now(JST)
        elif now.tzinfo is None:
            raise ValueError("now にはタイムゾーンつきの datetime を渡してください")
        now = now.astimezone(JST).replace(second=0, microsecond=0)
        today = now.date()
        if not self.valid_from <= today <= self.valid_until:
            raise BusTimetableError(
                f"{self.stop_name} の時刻表は {self.valid_from}〜{self.valid_until} のものです（{today} は期間外）")
        if stop_num not in self.platforms:
            raise BusTimetableError(f"{self.stop_name} の時刻表に {stop_num} 番のりばがありません")

        buses = []
        for date in (today - datetime.timedelta(days=1), today):
            if not self.valid_from <= date <= self.valid_until:
                continue
            midnight = datetime.datetime.combine(date, datetime.time(), tzinfo=JST)
            day_type = self.day_type(date)
            in_term = any(term.start <= date <= term.end for term in self.school_terms)
            for route in self.platforms[stop_num]:
                if route.school_term_only and not in_term:
                    continue
                for t in getattr(route, day_type):
                    scheduled = midnight + datetime.timedelta(minutes=_minutes(t))
                    if scheduled >= now:
                        buses.append(ScheduledBus(route.route, route.destination, route.via, scheduled, stop_num))
        return sorted(buses, key=lambda b: b.scheduled)
