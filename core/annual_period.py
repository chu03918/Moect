"""UTC+8 annual boundaries shared by session selection, reports and exports."""
from calendar import monthrange
from dataclasses import dataclass
from datetime import datetime, timedelta

from wx4 import WECHAT_TIME_ZONE


def _now():
    return datetime.now(WECHAT_TIME_ZONE).replace(microsecond=0)


@dataclass(frozen=True)
class AnnualPeriod:
    """Capture one clock reading per operation. The final second is inclusive."""

    year: int  # 0 is reserved for the explicitly selected trailing year
    first: datetime
    last: datetime

    @classmethod
    def calendar(cls, year):
        first = datetime(year, 1, 1, tzinfo=WECHAT_TIME_ZONE)
        return cls(year, first, first.replace(year=year + 1) - timedelta(seconds=1))

    @classmethod
    def rolling(cls):
        last = _now()
        day = min(last.day, monthrange(last.year - 1, last.month)[1])
        return cls(0, last.replace(year=last.year - 1, day=day), last)

    @property
    def info(self):
        return {'start': self.first.date().isoformat(), 'end': self.last.date().isoformat(),
                'from': int(self.first.timestamp()), 'to': int(self.last.timestamp())}

    @property
    def bounds(self):
        # Same inclusive, subsecond-aware filter used for conversation exports.
        from math import inf, nextafter
        return dict(start=int(self.first.timestamp()), end=nextafter(self.last.timestamp() + 1, -inf))
