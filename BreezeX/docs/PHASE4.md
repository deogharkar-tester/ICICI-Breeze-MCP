# Phase 4 • Option chains and derivatives analytics

1. Advanced option chain and contract validation — implemented in 0.4.1
2. ATM, ITM and OTM contract selection — implemented in 0.4.2
3. Put-call ratios for volume and open interest — implemented in 0.4.3
4. Max pain and strike-level payout calculations — implemented in 0.4.4
5. Implied volatility — implemented in 0.4.5
6. Option Greeks and target-Delta selection — implemented in 0.4.6
7. Final validation and release — [0.5.0 validation report](VALIDATION_PHASE4.md)

## Advanced option chain

```python
from breezex import BreezeX

client = BreezeX()
atm, chain = client.get_advanced_option_chain("NIFTY", expiry=0, num_strikes=5)
print(chain.attrs["expiry"], chain.attrs["spot"], atm)
print(chain[["CE OI", "CE LTP", "Strike Price", "PE LTP", "PE OI", "Status"]])
```

Run `python checks/check_option_chain.py` to check the nearest NIFTY expiry.
The existing get_option_chain method keeps its original schema and defaults.

- Use a zero-based expiry slot or an explicit date. Pass exchange="NSE" for a stock.
- Omit num_strikes for the union of every returned strike. Breeze can limit coverage.
  A nonnegative count selects up to that many strikes on each side of the nearest
  returned strike to spot. Ties select the lower strike. Zero selects ATM alone.
- Status is paired, call_only or put_only. It describes the presence of contracts.
  A missing leg or unusable price remains null. A reported zero OI is preserved.
  Duplicate strikes, mismatched identities and empty sides raise errors.
- CE and PE columns include LTP, OI, Volume, Change in OI, Bid, Ask, Bid Qty,
  Ask Qty, Spread and LTT. Change in OI comes directly from Breeze.
- DataFrame attrs include stock_code, expiry, spot, atm, checked_at and
  pre-window counts returned_strikes, call_count and put_count.
  Calls, puts and spot are three sequential requests. checked_at records local
  completion time in IST. LTT records the last trade per contract. After-hours
  values can be old even when the broker request succeeds.

## Automatic strike selection

```python
from breezex import BreezeX

tsl = BreezeX()
name = "NIFTY"
day = tsl.get_expiry_date(name)[0]
spot = tsl.get_advanced_quote(name)["ltp"]
ce, pe, atm = tsl.ATM_Strike_Selection(Underlying=name, Expiry=day, spot_price=spot)
itm_ce, itm_pe, itm_ce_k, itm_pe_k = tsl.ITM_Strike_Selection(name, day, ITM_count=1, spot_price=spot)
otm_ce, otm_pe, otm_ce_k, otm_pe_k = tsl.OTM_Strike_Selection(name, day, OTM_count=2, spot_price=spot)
print(ce, pe, atm)
print(itm_ce, itm_pe, itm_ce_k, itm_pe_k)
print(otm_ce, otm_pe, otm_ce_k, otm_pe_k)
```

Omit spot_price to make one underlying LTP request per selection. LTP may be
from a prior session. For live-only selection use
`spot = tsl.get_advanced_quote(name, require_fresh=True)["ltp"]` and handle
StaleQuoteError. Supplying spot_price skips the quote request. Reusing a date
and price keeps multiple selections on the same expiry and reference spot.

- Expiry defaults to 0, the nearest active listed option expiry. Use 1 for the
  next expiry or pass a listed date. The selectors use the local NFO master.
- ATM uses the nearest strike with both legs listed, preferring the lower strike
  on ties. This can differ from the nearest broker-returned chain row.
- ITM selects lower calls and higher puts. OTM selects higher calls and lower
  puts. Counts start at 1 and follow each leg's actual listings beyond ATM
  and on the correct side of spot. The two distances in rupees can differ.
- A missing paired anchor raises MarketDataUnavailableError. Invalid or
  unavailable distances raise InvalidContractError. An inactive expiry raises
  InvalidExpiryError. Selection verifies listings only. Use get_ltp_data with
  the returned symbols to request premiums.

Run `python checks/check_strike_selection.py` to check NIFTY, BANKNIFTY and RELIANCE.

## Put-call ratios

```python
from breezex import BreezeX

client = BreezeX()
report = client.get_pcr("NIFTY", expiry=0, num_strikes=5)
print(report["oi_pcr"], report["volume_pcr"])
print(report["strikes"][["Strike Price", "OI PCR", "Volume PCR"]])

# Compare several windows on the same snapshot without new requests.
atm, chain = client.get_advanced_option_chain("NIFTY")
for radius in (None, 5, 0):
    result = client.calculate_pcr(chain, num_strikes=radius)
    print(result["strike_count"], result["oi_strikes"], result["oi_pcr"])
```

Each ratio divides the sum of put quantities by the sum of call quantities
for that metric. OI uses open interest and volume uses total traded quantity.
The strike table includes the original quantities, pairing status and both
ratios. Values are unrounded. A zero call denominator yields None in the
summary and NaN in the table. A zero put numerator with positive calls yields
zero. A valid zero call quantity still contributes its paired put to totals.

Only paired rows with both quantities available for a metric enter its sums.
Compare oi_strikes and volume_strikes with strike_count to check coverage.
Totals are call_oi, put_oi, call_volume and put_volume. No eligible pairs
means missing totals and ratio. The report includes stock_code, expiry, atm,
spot and checked_at. This timestamp is the local snapshot completion time.

None selects every supplied strike, 0 selects ATM, and a positive count
selects up to that many rows on either side before filtering missing data.
Coverage is limited by the broker response and any earlier chain slicing.
Run `python checks/check_pcr.py` for a read-only comparison on a NIFTY snapshot.

## Max Pain

```python
from breezex import BreezeX

client = BreezeX()
report = client.get_max_pain("NIFTY", expiry=0)
print(report["expiry"], report["max_pain"], report["tied_strikes"])
print(report["payouts"].nsmallest(5, "Total Payout"))

# Compare two metrics without fetching another chain.
atm, chain = client.get_advanced_option_chain("NIFTY", expiry=1)
pain = client.calculate_max_pain(chain)
pcr = client.calculate_pcr(chain)
```

Use one expiry, selected by zero-based slot or explicit date. For each candidate
settlement S, calls contribute max(S − K, 0) × CE OI and puts contribute
max(K − S, 0) × PE OI for each strike K. The smallest combined payout determines
max_pain. Ties return the lowest minimizing strike and all tied_strikes.
The table reports intrinsic payout in strike points times reported OI, with no
extra lot multiplier, premiums or fees. This calculation describes the supplied
snapshot and does not predict settlement. See [Zerodha Varsity](https://zerodha.com/varsity/chapter/max-pain-pcr-ratio/).

Both methods reject known slices, missing legs or unavailable OI by default.
With allow_partial=True, only paired strikes with both OI values are included
as contracts and candidate settlements. Check partial, strike_count and
returned_strikes. Broker coverage can itself be limited, even when partial is
false. At least two usable strikes and some positive OI are required.
Run `python checks/check_max_pain.py` for an independent payout calculation.

## Implied volatility

```python
from breezex import BreezeX

client = BreezeX()
rate = 0.06  # Illustrative annual continuously compounded rate
df = client.get_iv_chain("NIFTY", expiry=0, num_strikes=5, risk_free_rate=rate)
print(df[["Strike Price", "CE IV", "PE IV", "CE IV Status", "PE IV Status"]])
print(df.attrs["atm_ce_iv"], df.attrs["atm_pe_iv"], df.attrs["atm_iv"])

# Use an existing advanced chain without a new request.
atm, chain = client.get_advanced_option_chain("NIFTY")
result = client.calculate_iv_chain(chain, risk_free_rate=rate, dividend_yield=0.01)

# A fixed example with 0.25 years to expiry.
iv = client.calculate_iv(100, 95, 10, "CE", "2026-12-29",
                         as_of="2026-09-29T09:30", risk_free_rate=0.075)
print(f"{iv:.2%}")  # 31.30%
```

The European Black-Scholes-Merton solver uses annual decimals throughout.
Supply risk_free_rate explicitly. Continuous dividend_yield defaults to zero.
The scalar method accepts CE, CALL, PE or PUT and assumes an index by default.
Set is_index=False for a stock. Automatic chain classification uses the local
index mapping. For older saved chains without is_index, supply it explicitly.

Time uses calendar seconds to the scheduled NFO expiry close divided by
365 days. Naive timestamps use IST. Scalar valuation defaults to now. A chain
uses checked_at unless as_of is supplied. The time inputs appear in attrs as
as_of, expiry_time and time_to_expiry_years. At or after expiry the methods
raise InvalidExpiryError. The IV uses spot and LTP from sequential requests.
Review each leg's LTT before using estimates. Old or asynchronous trades can
produce misleading results, especially after hours. Changing as_of does not
retrieve historical premiums.

The IV columns hold annual decimals. The ATM mean requires both legs.
Status values are ok, missing_premium, outside_bounds, lower_bound (zero IV
at a positive discounted intrinsic bound), and above_limit (solver cap 10,
or 1,000%). Unsolved legs have null IV. The scalar method requires a positive
premium and raises MarketDataUnavailableError for an unsolvable price.

Run `python checks/check_iv.py` to reprice a broker snapshot. The offline tests
include the [MathWorks blsimpv reference case](https://www.mathworks.com/help/finance/blsimpv.html).

## Option Greeks

```python
from breezex import BreezeX

client = BreezeX()
# Annual rates and volatility are illustrative decimals.
g = client.calculate_greeks(50, 50, "CE", "2026-12-29", iv=0.30,
                            risk_free_rate=0.10, as_of="2026-09-29T09:30")
print(g["delta"], g["gamma"], g["theta"], g["vega"], g["rho"])

df = client.get_greeks_chain("NIFTY", expiry=0, risk_free_rate=0.06)
print(df[["Strike Price", "CE Delta", "PE Delta", "CE IV", "PE IV"]])
pick = client.select_by_delta(df, "PE", 0.30, tolerance=0.05)
print(pick)
print(client.get_option_symbol("NIFTY", pick["expiry"], pick["strike"], pick["option_type"]))

# An existing advanced snapshot can also be reused locally.
atm, chain = client.get_advanced_option_chain("NIFTY")
local = client.calculate_greeks_chain(chain, risk_free_rate=0.06, dividend_yield=0.01)
```

For a single European option supply exactly one of iv or option_price. With
option_price the method infers IV first. Pass is_index=False for stock options.
The timing and rate conventions are the same as for IV. The chain methods
infer IV from each leg's LTP, preserve the IV status columns and leave Greeks
null for missing, zero or unsolved IV. A stale premium can still produce
numbers. Review trade times before using them.

Sensitivities describe one long option unit, before multiplying by lots or
position size. Delta is the premium change per unit of spot and Gamma is
the change in Delta per unit of spot. Theta uses one calendar day of elapsed
time (annual derivative divided by 365). Vega and Rho use one percentage
point of annual volatility and rate respectively. These are local derivatives.

select_by_delta searches only rows supplied, ignores missing values and favors
the lower strike on equal distances. Supply a magnitude strictly between 0 and
1. Signed negative put targets are also accepted. The distance is absolute
Delta error. Without tolerance the nearest available match can be far away.
A requested tolerance with no match raises MarketDataUnavailableError.

Run `python checks/check_greeks.py` to compare model sensitivities with independent
price differences. The offline suite checks the [MathWorks Delta example](https://www.mathworks.com/help/finance/blsdelta.html).
