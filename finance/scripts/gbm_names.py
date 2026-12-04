"""How GBM names an instrument, and how that name meets the ticker the user's journal holds.

GBM joins the issuer and the series with a space: `AMD *`, `NAFTRAC ISHRS`, `FMTY 14`. The journal uses the ticker the
research uses (`NAFTRAC`, `FMTY14`). This module only compares; it never decides a ticker for the user.
"""


def split_issue(issue: str) -> tuple[str, str]:
    """`AMD *` is symbol AMD, series `*`. `FMTY 14` is FMTY, 14. A name with no space has the series `*`."""
    symbol, _, series = issue.strip().partition(" ")
    return symbol, series.strip() or "*"


def ticker_keys(symbol: str, series: str) -> set[str]:
    """The tickers a journal might use for this instrument: `NAFTRAC`, and `FMTY14` for symbol FMTY and series 14."""
    keys: set[str] = {symbol.upper()}
    if series and series != "*":
        keys.add(f"{symbol}{series}".upper())
        keys.add(f"{symbol} {series}".upper())
    return keys


def same_instrument(ticker: str, symbol: str, series: str) -> bool:
    return ticker.strip().upper() in ticker_keys(symbol, series)
