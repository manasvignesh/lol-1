"""NSE market hours, trading holidays, and IST timestamp utilities."""

from datetime import date, datetime, time, timedelta

from nse_assistant.models import IST, MarketSessionState

# Baseline NSE equity trading holidays for 2026 (can be augmented via Upstox Holidays API).
DEFAULT_NSE_HOLIDAYS_2026: set[date] = {
    date(2026, 1, 26),   # Republic Day
    date(2026, 3, 3),    # Holi
    date(2026, 3, 26),   # Shri Ram Navami
    date(2026, 3, 31),   # Shri Mahavir Jayanti
    date(2026, 4, 3),    # Good Friday
    date(2026, 4, 14),   # Dr. Baba Saheb Ambedkar Jayanti
    date(2026, 5, 1),    # Maharashtra Day
    date(2026, 5, 28),   # Bakri Id
    date(2026, 6, 26),   # Muharram
    date(2026, 9, 14),   # Ganesh Chaturthi
    date(2026, 10, 2),   # Mahatma Gandhi Jayanti
    date(2026, 10, 20),  # Dussehra
    date(2026, 11, 10),  # Diwali-Balipratipada
    date(2026, 11, 24),  # Prakash Gurpurb Sri Guru Nanak Dev
    date(2026, 12, 25),  # Christmas
}


def to_ist(dt: datetime) -> datetime:
    """Normalize any datetime (naive assumed UTC or aware) to Asia/Kolkata."""
    if dt.tzinfo is None:
        return dt.replace(tzinfo=IST)
    return dt.astimezone(IST)


class NSECalendar:
    """Determines NSE trading days, holidays, and intraday session phases in IST."""

    PRE_MARKET_START = time(9, 0)
    MARKET_OPEN = time(9, 15)
    MARKET_CLOSE = time(15, 30)
    POST_MARKET_END = time(16, 0)

    def __init__(self, holidays: set[date] | None = None) -> None:
        self.holidays: set[date] = set(holidays) if holidays is not None else set(DEFAULT_NSE_HOLIDAYS_2026)

    def add_holidays(self, dates: set[date]) -> None:
        """Merge additional holiday dates (e.g. from Upstox MarketHolidaysAndTimingsApi)."""
        self.holidays.update(dates)

    def is_trading_day(self, day: date) -> bool:
        """Return True if day is Monday-Friday and not an NSE holiday."""
        if day.weekday() >= 5:
            return False
        return day not in self.holidays

    def session_state(self, now: datetime | None = None) -> MarketSessionState:
        """Return the current NSE market session state in IST."""
        ts = to_ist(now) if now else datetime.now(IST)
        if ts.weekday() >= 5:
            return MarketSessionState.WEEKEND
        if ts.date() in self.holidays:
            return MarketSessionState.HOLIDAY
        t = ts.time()
        if self.PRE_MARKET_START <= t < self.MARKET_OPEN:
            return MarketSessionState.PRE_MARKET
        if self.MARKET_OPEN <= t < self.MARKET_CLOSE:
            return MarketSessionState.OPEN
        if self.MARKET_CLOSE <= t < self.POST_MARKET_END:
            return MarketSessionState.POST_MARKET
        return MarketSessionState.CLOSED

    def is_market_open(self, now: datetime | None = None) -> bool:
        """Return True only during continuous trading hours (09:15–15:30 IST)."""
        return self.session_state(now) == MarketSessionState.OPEN

    def previous_trading_day(self, day: date) -> date:
        """Return the most recent trading day strictly before `day`."""
        cursor = day - timedelta(days=1)
        while not self.is_trading_day(cursor):
            cursor -= timedelta(days=1)
        return cursor
