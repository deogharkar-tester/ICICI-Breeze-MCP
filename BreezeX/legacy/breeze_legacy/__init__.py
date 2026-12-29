"""Read-only ICICI Breeze client. Pandas is loaded only for strategy use."""
from . import api, config


class LegacyBreezeClient:
    """Uses the local Breeze credentials shared by this Python process."""

    def __init__(self, symbols=None, expiries=None):
        config.load()
        self.symbols = {"ICICIBANK": "ICIBAN", "ICIBANK": "ICIBAN",
                        "NIFTY 50": "NIFTY", **(symbols or {})}
        self.expiries = expiries or {}

    def _code(self, name):
        name = name.strip().upper()
        return self.symbols.get(name, name)

    def _contract(self, name, expiry=None, side=None, strike=None):
        from datetime import date
        if isinstance(expiry, int):
            try:
                if expiry < 0:
                    raise IndexError
                expiry = self.expiries[name][expiry]
            except (KeyError, IndexError):
                raise ValueError("Supply YYYY-MM-DD or configure expiries for this symbol") from None
        if isinstance(expiry, str):
            expiry = date.fromisoformat(expiry)
        if side is not None:
            side = {"ce": "call", "pe": "put"}.get(side.lower(), side.lower())
            if side not in ("call", "put"):
                raise ValueError("Use CE or PE")
        product = "options" if side else ("futures" if expiry else "cash")
        return dict(symbol=self._code(name), product=product, expiry=expiry, side=side, strike=strike)

    def get_quote(self, tradingsymbol, **contract):
        args = self._contract(tradingsymbol, **contract)
        rows = api.quote(**args)["data"]
        for row in rows:
            if row["exchange_code"] == ("NSE" if args["product"] == "cash" else "NFO") and row["stock_code"] == args["symbol"]:
                return row
        raise LookupError(f"No matching quote for {tradingsymbol}")

    def get_ltp_data(self, names, **contract):
        if isinstance(names, str):
            names = [names]
        return {name: float(self.get_quote(name, **contract)["ltp"]) for name in dict.fromkeys(names)}

    def get_historical_data(self, tradingsymbol, exchange, timeframe, **contract):
        import pandas as pd
        today = pd.Timestamp.now(tz="Asia/Kolkata").date()
        days = 365 if str(timeframe).upper() in ("DAY", "1DAY", "D") else 7
        return self.get_long_term_historical_data(tradingsymbol, exchange, timeframe,
                                                  today - pd.Timedelta(days=days), today, **contract)

    def get_long_term_historical_data(self, tradingsymbol, exchange, timeframe, from_date, to_date, **contract):
        """Inclusive dates, regular NSE session. Timestamps are naive IST candle opens."""
        import pandas as pd
        args = self._contract(tradingsymbol, **contract)
        if exchange.upper() not in (("NSE", "INDEX") if args["product"] == "cash" else ("NFO",)):
            raise ValueError("Use NSE/INDEX for cash or NFO with an expiry for derivatives")
        tf = str(timeframe).upper()
        daily = tf in ("DAY", "D", "1DAY")
        minutes = 1440 if daily else int(tf.removesuffix("MINUTE"))
        if not daily and not 1 <= minutes <= 375:
            raise ValueError("Use 1–375 minutes or DAY")
        base = 1440 if daily else next(n for n in (30, 5, 1) if minutes % n == 0)
        interval = "1day" if daily else f"{base}minute"
        start, end = [pd.Timestamp(d).normalize().tz_localize("Asia/Kolkata") for d in (from_date, to_date)]
        if start > end:
            raise ValueError("Reversed date range")
        rows = []
        while start <= end:
            # Bound even a continuous 24-hour response to fewer than 1000 bars.
            last = min(end, start + pd.Timedelta(days=max(1, 990 * base // 1440) - 1))
            first_time = start if daily else start + pd.Timedelta(hours=9, minutes=15)
            last_time = last + pd.Timedelta(hours=23 if daily else 15, minutes=59 if daily else 29, seconds=59)
            if start.weekday() < 5 or last > start:
                batch = api.history(interval=interval, start=first_time, end=last_time, **args)["data"]
                if len(batch) >= 1000:
                    raise RuntimeError("Possible truncated Breeze history")
                rows.extend(batch)
            start = last + pd.Timedelta(days=1)
        agg = dict(open="first", high="max", low="min", close="last", volume="sum")
        if not rows:
            return pd.DataFrame(columns=["timestamp", *agg])
        df = pd.DataFrame(rows).rename(columns={"datetime": "timestamp"})
        df["timestamp"] = pd.to_datetime(df.timestamp)
        df = df.drop_duplicates("timestamp", keep="last").set_index("timestamp").sort_index()
        if "open_interest" in df:
            agg["open_interest"] = "last"
        df = df[list(agg)].apply(pd.to_numeric)
        if not daily:
            df = df.between_time("09:15", "15:30", inclusive="left")
        if base != minutes:
            origin = df.index.normalize() + pd.Timedelta(minutes=555)
            step = pd.Timedelta(minutes=minutes)
            df = df.groupby(origin + ((df.index - origin) // step) * step).agg(agg)
        return df.rename_axis("timestamp").reset_index()

    def get_option_chain(self, Underlying, exchange, expiry, num_strikes=10):
        import pandas as pd
        if exchange.upper() not in ("INDEX", "NSE", "NFO") or num_strikes < 0:
            raise ValueError("Invalid exchange or strike count")
        args = self._contract(Underlying, expiry)
        if not args["expiry"]:
            raise ValueError("Expiry required")
        frames = []
        for side, prefix in (("call", "CE "), ("put", "PE ")):
            rows = api.option_chain(args["symbol"], args["expiry"], side)["data"]
            if not rows:
                raise LookupError(f"No {side} contracts for this expiry")
            fields = {"ltp": "LTP", "open_interest": "OI", "total_quantity_traded": "Volume",
                      "chnge_oi": "Change in OI"}
            frame = pd.DataFrame(rows).set_index("strike_price")
            frame.index = pd.to_numeric(frame.index)
            frames.append(frame.reindex(columns=list(fields)).rename(columns=fields)
                          .apply(pd.to_numeric, errors="coerce").add_prefix(prefix))
        chain = frames[0].join(frames[1], how="outer", validate="one_to_one").sort_index()
        spot = self.get_ltp_data(Underlying)[Underlying]
        if not 0 < spot < float("inf"):
            raise ValueError("Invalid spot price")
        i = abs(chain.index - spot).argmin()
        return float(chain.index[i]), chain.iloc[max(0, i-num_strikes):i+num_strikes+1].rename_axis("Strike Price").reset_index()

    def get_positions(self):
        import pandas as pd
        return pd.DataFrame(api.positions()["data"])

    def get_holdings(self):
        import pandas as pd
        return pd.DataFrame(api.holdings()["data"])

    def get_funds(self):
        return api.funds()["data"]

    def get_margins(self, exchange="NFO"):
        return api.margins(exchange)["data"]

    def get_orderbook(self, exchange="NSE", start=None, end=None):
        import pandas as pd
        end = pd.Timestamp.now(tz="Asia/Kolkata") if end is None else pd.Timestamp(end)
        start = end.normalize() if start is None else pd.Timestamp(start)
        return pd.DataFrame(api.orders(exchange, start, end)["data"])
