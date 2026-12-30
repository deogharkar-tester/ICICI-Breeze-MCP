"""Option chain alignment and ATM selection."""
from math import isfinite

from . import api, contracts, greeks, iv_analysis, max_pain, oi_buildup, pcr, quotes, trading_calendar, volatility
from .iv_statistics import IVStatistics
from .symbol_mapper import tables
from .expiry import resolve_index
from .pricing import _number as positive_price
from .exceptions import (InvalidContractError, InvalidExpiryError, InvalidResponseError,
                         MarketDataUnavailableError)


def _detail(row, args, side):
    try:
        strike = float(row["strike_price"])
        if isinstance(row["strike_price"], bool) or not isfinite(strike) or strike <= 0:
            raise ValueError
        identity = dict(args, product="options", strike=strike, side=side)
        if (row["exchange_code"] != "NFO" or row["stock_code"] != args["symbol"]
                or row["product_type"].lower() != "options"
                or not contracts.matches_quote(row, identity)):
            raise ValueError
    except (AttributeError, KeyError, TypeError, ValueError, OverflowError):
        raise InvalidResponseError("Invalid or mismatched option chain contract.") from None
    book = quotes.top_of_book(row)
    try:
        raw = row.get("chnge_oi")
        change = float(raw)
        if isinstance(raw, bool) or not isfinite(change):
            change = None
    except (ValueError, TypeError, OverflowError):
        change = None
    return {
        "strike_price": strike, "LTP": quotes._number(row.get("ltp")),
        "Previous Close": quotes._number(row.get("previous_close")),
        "OI": quotes._number(row.get("open_interest"), quantity=True),
        "Volume": quotes._number(row.get("total_quantity_traded"), quantity=True),
        "Change in OI": change, "Bid": book["bid"], "Ask": book["ask"],
        "Bid Qty": book["bid_quantity"], "Ask Qty": book["ask_quantity"],
        "Spread": book["spread"], "LTT": quotes._timestamp(row.get("ltt")),
    }


class OptionsMixin(IVStatistics):
    @staticmethod
    def custom_strategy(symbol, **settings):
        """Build a custom PAPER option plan without a fixed leg limit."""
        from .option_strategy import OptionStrategyEngine
        return OptionStrategyEngine().custom_strategy(symbol, **settings)

    @staticmethod
    def synthetic_futures(symbol, **settings):
        """Build a PAPER synthetic long or short using matched options."""
        from .option_strategy import OptionStrategyEngine
        return OptionStrategyEngine().synthetic_futures(symbol, **settings)

    @staticmethod
    def covered_call(symbol, **settings):
        """Plan a covered call on an existing NSE stock position."""
        from .option_strategy import OptionStrategyEngine
        return OptionStrategyEngine().covered_call(symbol, **settings)

    @staticmethod
    def protective_put(symbol, **settings):
        """Plan a protective put on an existing NSE stock position."""
        from .option_strategy import OptionStrategyEngine
        return OptionStrategyEngine().protective_put(symbol, **settings)

    @staticmethod
    def ratio_spread(symbol, **settings):
        """Build a PAPER call or put ratio spread or backspread."""
        from .option_strategy import OptionStrategyEngine
        return OptionStrategyEngine().ratio_spread(symbol, **settings)

    @staticmethod
    def calendar_spread(symbol, **settings):
        """Build a PAPER calendar or diagonal spread without fetching prices."""
        from .option_strategy import OptionStrategyEngine
        return OptionStrategyEngine().calendar_spread(symbol, **settings)

    @staticmethod
    def credit_spread(symbol, **settings):
        """Build a PAPER bull put or bear call spread without fetching prices."""
        from .option_strategy import OptionStrategyEngine
        return OptionStrategyEngine().credit_spread(symbol, **settings)

    @staticmethod
    def vertical_spread(symbol, **settings):
        """Build a PAPER bull call or bear put spread without fetching prices."""
        from .option_strategy import OptionStrategyEngine
        return OptionStrategyEngine().vertical_spread(symbol, **settings)

    @staticmethod
    def iron_butterfly(symbol, **settings):
        """Build an offline PAPER iron butterfly with the standard options defaults."""
        from .option_strategy import OptionStrategyEngine
        return OptionStrategyEngine().iron_butterfly(symbol, **settings)

    @staticmethod
    def iron_condor(symbol, **settings):
        """Build an offline PAPER iron condor with the standard options defaults."""
        from .option_strategy import OptionStrategyEngine
        return OptionStrategyEngine().iron_condor(symbol, **settings)

    @staticmethod
    def strangle(symbol, *, direction="LONG", steps=1, call_strike=None, put_strike=None,
                 name=None, **settings):
        """Build a PAPER strangle draft without accessing the client session."""
        from .option_strategy import OptionStrategyEngine
        return OptionStrategyEngine(**settings).strangle(
            symbol, direction=direction, steps=steps, call_strike=call_strike, put_strike=put_strike, name=name)

    @staticmethod
    def straddle(symbol, *, direction="LONG", strike="ATM", name=None, **settings):
        """Build a PAPER straddle draft without reading or changing the client session."""
        from .option_strategy import OptionStrategyEngine
        return OptionStrategyEngine(**settings).straddle(symbol, direction=direction, strike=strike, name=name)

    @staticmethod
    def calculate_greeks(spot_price, strike, option_type, expiry, *, risk_free_rate,
                         iv=None, option_price=None, dividend_yield=0.0, as_of=None, is_index=True):
        """Use annual decimal IV or infer it from one premium."""
        return greeks.single(spot_price, strike, option_type, expiry, iv, option_price,
                             risk_free_rate, dividend_yield, as_of, is_index)

    def calculate_greeks_chain(self, chain, *, risk_free_rate, dividend_yield=0.0,
                               as_of=None, is_index=None):
        """Calculate both legs using the existing snapshot without broker reads."""
        frame = self.calculate_iv_chain(chain, risk_free_rate=risk_free_rate,
                                        dividend_yield=dividend_yield, as_of=as_of, is_index=is_index)
        return greeks.add_columns(frame)

    def get_greeks_chain(self, Underlying, exchange="INDEX", expiry=0, num_strikes=None, *,
                         risk_free_rate, dividend_yield=0.0):
        """Fetch one IV chain and add all five Greeks for both sides."""
        frame = self.get_iv_chain(Underlying, exchange, expiry, num_strikes,
                                  risk_free_rate=risk_free_rate, dividend_yield=dividend_yield)
        return greeks.add_columns(frame)

    @staticmethod
    def select_by_delta(chain, option_type, target_delta, *, tolerance=None):
        """Find the closest signed delta among supplied strikes, preferring lower strikes on ties."""
        return greeks.select(chain, option_type, target_delta, tolerance)


    @staticmethod
    def calculate_iv(spot_price, strike, option_price, option_type, expiry, *,
                     risk_free_rate, dividend_yield=0.0, as_of=None, is_index=True):
        """Annual decimal IV for one European option. Dates and naive times use IST."""
        return volatility.single(spot_price, strike, option_price, option_type, expiry,
                                 risk_free_rate, dividend_yield, as_of, is_index)

    @staticmethod
    def calculate_iv_chain(chain, *, risk_free_rate, dividend_yield=0.0, as_of=None, is_index=None):
        """Price an existing snapshot without new requests. Returns a copy with IV columns."""
        if is_index is None:
            is_index = getattr(chain, "attrs", {}).get("is_index")
        return volatility.chain_iv(chain, risk_free_rate, dividend_yield, as_of, is_index)

    def get_iv_skew(self, Underlying, exchange="INDEX", expiry=0, num_strikes=None, *,
                    risk_free_rate, dividend_yield=0.0, target_delta=.25, tolerance=.05):
        """Fetch one IV chain and compare its OTM wings."""
        iv_analysis.validate_skew(target_delta, tolerance)
        chain = self.get_iv_chain(Underlying, exchange, expiry, num_strikes,
                                  risk_free_rate=risk_free_rate, dividend_yield=dividend_yield)
        return self.calculate_iv_skew(chain, target_delta=target_delta, tolerance=tolerance)

    def get_iv_term_structure(self, Underlying, exchange="INDEX", expiries=(0, 1), *,
                              risk_free_rate, dividend_yield=0.0, max_snapshot_seconds=60):
        """Fetch one ATM snapshot per expiry and compare their implied volatilities."""
        iv_analysis.validate_span(max_snapshot_seconds)
        dates = iv_analysis.expiry_list(expiries)
        chains = [self.get_iv_chain(Underlying, exchange, expiry, 0, risk_free_rate=risk_free_rate,
                                    dividend_yield=dividend_yield) for expiry in dates]
        return self.calculate_iv_term_structure(chains, max_snapshot_seconds=max_snapshot_seconds)

    def get_iv_chain(self, Underlying, exchange="INDEX", expiry=0, num_strikes=None, *,
                     risk_free_rate, dividend_yield=0.0):
        """Get an advanced chain with annual decimal IVs and ATM summary in attrs."""
        volatility.rates(risk_free_rate, dividend_yield)
        _, chain = self.get_advanced_option_chain(Underlying, exchange, expiry, num_strikes)
        return self.calculate_iv_chain(chain, risk_free_rate=risk_free_rate, dividend_yield=dividend_yield)


    def get_max_pain(self, Underlying, exchange="INDEX", expiry=0, *, allow_partial=False):
        """Fetch one expiry and minimize combined call and put intrinsic payout."""
        if type(allow_partial) is not bool:
            from .exceptions import ValidationError
            raise ValidationError("allow_partial must be boolean.")
        _, chain = self.get_advanced_option_chain(Underlying, exchange, expiry)
        return self.calculate_max_pain(chain, allow_partial=allow_partial)

    @staticmethod
    def calculate_max_pain(chain, *, allow_partial=False):
        """Calculate from one advanced option chain without further requests."""
        return max_pain.calculate(chain, allow_partial)


    def get_oi_buildup(self, Underlying, exchange="INDEX", expiry=0, num_strikes=None, *, previous_chain=None):
        """Classify premium and OI changes for calls and puts on one expiry."""
        pcr.validate_window(num_strikes)
        _, chain = self.get_advanced_option_chain(Underlying, exchange, expiry)
        return self.calculate_oi_buildup(chain, num_strikes, previous_chain=previous_chain)

    @staticmethod
    def calculate_oi_buildup(chain, num_strikes=None, *, previous_chain=None):
        """Analyse a saved advanced option chain without making broker requests."""
        return oi_buildup.calculate(chain, num_strikes, previous_chain)

    def get_pcr(self, Underlying, exchange="INDEX", expiry=0, num_strikes=None):
        """Return OI and volume PCR totals and strike-wise ratios for one expiry."""
        pcr.validate_window(num_strikes)
        _, chain = self.get_advanced_option_chain(Underlying, exchange, expiry)
        return self.calculate_pcr(chain, num_strikes)

    @staticmethod
    def calculate_pcr(chain, num_strikes=None):
        """Reuse an advanced option chain without additional broker requests."""
        return pcr.calculate(chain, num_strikes)


    def ATM_Strike_Selection(self, Underlying, Expiry=0, *, spot_price=None):
        """Return (call symbol, put symbol, nearest paired strike)."""
        call, put, strike, _ = self._select_pair(Underlying, Expiry, "ATM", 0, spot_price)
        return call, put, strike

    def ITM_Strike_Selection(self, Underlying, Expiry=0, ITM_count=1, *, spot_price=None):
        """Return (call symbol, put symbol, call strike, put strike) inside the money."""
        return self._select_pair(Underlying, Expiry, "ITM", ITM_count, spot_price)

    def OTM_Strike_Selection(self, Underlying, Expiry=0, OTM_count=1, *, spot_price=None):
        """Return (call symbol, put symbol, call strike, put strike) outside the money."""
        return self._select_pair(Underlying, Expiry, "OTM", OTM_count, spot_price)

    def _select_pair(self, name, expiry, mode, count, spot_price):
        if mode != "ATM" and (type(count) is not int or count < 1):
            raise InvalidContractError("Use a positive integer strike count.")
        _, book = contracts._book(self, name, True)
        day = contracts._expiry(book, expiry)
        if day not in contracts.active_dates(book):
            raise InvalidExpiryError("This option expiry has closed.")
        calls = {k for side, k in book[day] if side == "call"}
        puts = {k for side, k in book[day] if side == "put"}
        paired = calls & puts
        if not paired:
            raise MarketDataUnavailableError("No strike has both a call and a put for this expiry.")
        spot = positive_price(self.get_ltp_data(name)[name] if spot_price is None else spot_price)
        atm = min(paired, key=lambda k: (abs(k - spot), k))

        def select(strikes, higher):
            # Count actual listings for this leg, excluding ATM and strikes on
            # the wrong side of spot when the two ladders are asymmetric.
            if higher:
                choices = sorted(k for k in strikes if k > max(atm, spot))
            else:
                choices = sorted((k for k in strikes if k < min(atm, spot)), reverse=True)
            if len(choices) < count:
                raise InvalidContractError(f"Insufficient listed strikes for {mode} level {count}.")
            return choices[count - 1]

        ce = pe = atm
        if mode != "ATM":
            ce = select(calls, mode == "OTM")
            pe = select(puts, mode == "ITM")
        return (self.get_option_symbol(name, day, ce, "CE"),
                self.get_option_symbol(name, day, pe, "PE"), float(ce), float(pe))


    def get_option_chain(self, Underlying, exchange, expiry=0, num_strikes=10):
        return self._chain(Underlying, exchange, expiry, num_strikes, advanced=False)

    def get_advanced_option_chain(self, Underlying, exchange="INDEX", expiry=0, num_strikes=None):
        """Return ATM and a verified strike table. None includes all returned strikes."""
        return self._chain(Underlying, exchange, expiry, num_strikes, advanced=True)

    def _chain(self, Underlying, exchange, expiry, num_strikes, *, advanced):
        import pandas as pd
        unlimited = advanced and num_strikes is None
        if (not isinstance(exchange, str) or exchange.upper() not in ("INDEX", "NSE", "NFO")
                or (not unlimited and (type(num_strikes) is not int or num_strikes < 0))):
            raise InvalidContractError("Invalid exchange or strike count")
        if type(expiry) is int:
            expiry = resolve_index(self, Underlying, expiry, option=True)
        args = self._contract(Underlying, expiry)
        if not args["expiry"]:
            raise InvalidExpiryError("Expiry required")
        frames = []
        for side, prefix in (("call", "CE "), ("put", "PE ")):
            rows = self._call(api.option_chain, args["symbol"], args["expiry"], side)["data"]
            if not isinstance(rows, list) or not all(isinstance(row, dict) for row in rows):
                raise InvalidResponseError("Invalid option records.")
            if not rows:
                raise MarketDataUnavailableError(f"No {side} contracts for this expiry")
            if advanced:
                frame = pd.DataFrame([_detail(row, args, side) for row in rows]).set_index("strike_price")
                if not frame.index.is_unique:
                    raise InvalidResponseError("Duplicate option strike.")
                frames.append(frame.add_prefix(prefix))
                continue
            fields = {"ltp": "LTP", "open_interest": "OI", "total_quantity_traded": "Volume",
                      "chnge_oi": "Change in OI"}
            try:
                frame = pd.DataFrame(rows).set_index("strike_price")
                frame.index = pd.to_numeric(frame.index)
                if not frame.index.is_unique or not all(0 < n < float("inf") for n in frame.index):
                    raise ValueError
            except (KeyError, ValueError, TypeError, OverflowError):
                raise InvalidResponseError("Expected unique positive option strikes.") from None
            frames.append(frame.reindex(columns=list(fields)).rename(columns=fields)
                          .apply(pd.to_numeric, errors="coerce").add_prefix(prefix))
        chain = frames[0].join(frames[1], how="outer", validate="one_to_one").sort_index()
        spot = self.get_ltp_data(Underlying)[Underlying]
        if not 0 < spot < float("inf"):
            raise MarketDataUnavailableError("No usable spot price.")
        i = abs(chain.index - spot).argmin()
        atm = float(chain.index[i])
        if advanced:
            chain["Status"] = ["paired" if k in frames[0].index and k in frames[1].index
                               else "call_only" if k in frames[0].index else "put_only"
                               for k in chain.index]
        size = len(chain)
        if not unlimited:
            chain = chain.iloc[max(0, i-num_strikes):i+num_strikes+1]
        result = chain.rename_axis("Strike Price").reset_index()
        if advanced:
            indices = tables(self._instrument_dir)[2]
            code = args["symbol"]
            result.attrs["is_index"] = code == "NIFTY" or any(code in codes for codes in indices.values())
            result.attrs.update(stock_code=args["symbol"], expiry=args["expiry"].isoformat(),
                                spot=spot, atm=atm, checked_at=trading_calendar._now(),
                                returned_strikes=size, call_count=len(frames[0]), put_count=len(frames[1]))
        return atm, result
